"""Build a scene from a renderq job.json and render it. Runs inside Blender's bundled Python.

    blender -b --factory-startup --python-exit-code 1 -P blender/render_job.py -- <job.json>

Imports only bpy and the standard library (docs/plan.md, Component C). The orchestrator writes
job.json in its scene stage (render-queue/src/renderq/scene.py), with materials already resolved.
Progress lines start with RENDERQ_MARK so the orchestrator can apply a timeout per view.

Views and turntable frames whose PNG already exists are skipped, so a rerun resumes. The
orchestrator clears the render folder when the job's settings change.

Two optional job keys exist for spike S9 (spikes/s9/); the queue's scene stage doesn't write them:
"joinPerPart": true joins each part's per-face meshes into one object, and
"sustain": {"seconds": N} renders the first view again and again for N seconds, recording each
render's time, to measure thermal slowdown.
"""

from __future__ import annotations

import json
import math
import os
import re
import sys
import time
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from collections.abc import Callable

try:  # Unix only; used for the peak-memory figure in blender_info.json.
    import resource
except ImportError:  # pragma: no cover - Windows
    resource = None  # type: ignore[assignment]

try:  # Lets pytest import the pure math below without Blender.
    import bpy
except ImportError:  # pragma: no cover - only outside Blender
    bpy = None

MARK = "RENDERQ_MARK"
SENSOR_MM = 36.0


def mark(*parts: object) -> None:
    print(MARK, *parts, flush=True)


# ---------------------------------------------------------------------------------------------
# Pure math (shared/presets/PRESETS.md). Tested without Blender in tests/test_render_job_math.py.
# ---------------------------------------------------------------------------------------------


def camera_direction(az_deg: float, el_deg: float) -> tuple[float, float, float]:
    """Unit vector from the model toward the camera."""
    az, el = math.radians(az_deg), math.radians(el_deg)
    return (math.sin(az) * math.cos(el), -math.cos(az) * math.cos(el), math.sin(el))


def fov_short(focal_mm: float, width: int, height: int) -> float:
    fov_long = 2.0 * math.atan((SENSOR_MM / 2.0) / focal_mm)
    short, long_ = min(width, height), max(width, height)
    return 2.0 * math.atan(math.tan(fov_long / 2.0) * short / long_)


def camera_distance(radius: float, focal_mm: float, width: int, height: int, margin: float) -> float:
    return radius / math.sin(fov_short(focal_mm, width, height) / 2.0) * (1.0 + margin)


def camera_euler(az_deg: float, el_deg: float) -> tuple[float, float, float]:
    """XYZ Euler for a Blender camera (looks down -Z, up +Y) aimed back along camera_direction.

    At elevation 90 the camera's up vector is +Y rotated by azimuth, so Top reads like Onshape's.
    """
    return (math.radians(90.0 - el_deg), 0.0, math.radians(az_deg))


def camera_position(
    center: tuple[float, float, float], radius: float, view: dict[str, Any], width: int, height: int
) -> tuple[float, float, float]:
    d = camera_direction(view["azimuthDeg"], view["elevationDeg"])
    dist = camera_distance(radius, view["focalLengthMm"], width, height, view["margin"])
    return (center[0] + dist * d[0], center[1] + dist * d[1], center[2] + dist * d[2])


def focus_distance(
    cam_pos: tuple[float, float, float] | list[float],
    target: tuple[float, float, float] | list[float],
    point: tuple[float, float, float] | list[float],
) -> float:
    """Depth of the focus point along the camera's view axis (camera toward target), in meters.

    Cycles' thin-lens camera focuses on a plane perpendicular to the view axis, so this (not the
    straight-line distance) puts `point` in focus. Blender computes the same depth itself for
    `dof.focus_object`. Points at or behind the camera clamp to 0.1 mm.
    """
    axis = [target[i] - cam_pos[i] for i in range(3)]
    length = math.sqrt(sum(a * a for a in axis))
    if length == 0.0:
        return max(math.dist(cam_pos, point), 1e-4)
    depth = sum((point[i] - cam_pos[i]) * axis[i] for i in range(3)) / length
    return max(depth, 1e-4)


def view_focus_distances(
    center: tuple[float, float, float] | list[float],
    radius: float,
    views: list[dict[str, Any]],
    width: int,
    height: int,
    point: tuple[float, float, float] | list[float] | None,
) -> dict[str, float]:
    """Per view id: the focus distance that keeps one presets-frame point (or the model center,
    the framing target, when None) in focus. Every camera looks at `center`."""
    c = (center[0], center[1], center[2])
    p = c if point is None else (point[0], point[1], point[2])
    return {v["id"]: focus_distance(camera_position(c, radius, v, width, height), c, p) for v in views}


def srgb8_to_linear(c: int) -> float:
    s = c / 255.0
    return s / 12.92 if s <= 0.04045 else ((s + 0.055) / 1.055) ** 2.4


def linear_to_srgb8(value: float) -> int:
    lin = min(1.0, max(0.0, value))
    s = 12.92 * lin if lin <= 0.0031308 else 1.055 * math.pow(lin, 1.0 / 2.4) - 0.055
    return min(255, max(0, math.floor(s * 255.0 + 0.5)))


def color_key(rgba: tuple[float, float, float, float]) -> str:
    """Same key as renderq.shading.color_key."""
    r, g, b = (linear_to_srgb8(x) for x in rgba[:3])
    a8 = min(255, max(0, math.floor(rgba[3] * 255.0 + 0.5)))
    return f"{r:02x}{g:02x}{b:02x}{a8:02x}"


def nearest_key(key: str, keys: list[str], tolerance: int = 2) -> str | None:
    """Float32 rounding in Blender can move a channel by one step; accept a near neighbor."""

    def parse(k: str) -> list[int]:
        return [int(k[i : i + 2], 16) for i in (0, 2, 4, 6)]

    want = parse(key)
    best, best_d = None, tolerance + 1
    for k in keys:
        d = max(abs(a - b) for a, b in zip(want, parse(k), strict=True))
        if d < best_d:
            best, best_d = k, d
    return best


def turntable_angles(frames: int) -> list[float]:
    """One full turn that stops one step short of 360 degrees, so the loop doesn't stutter."""
    return [360.0 * i / frames for i in range(frames)]


def part_groups(parents: dict[str, str | None], skip: set[str]) -> dict[str, list[str]]:
    """Group mesh objects into parts by their parent: {parent: [mesh, ...]} for parents holding
    two or more meshes. Meshes whose parent is None or in `skip` (the normalizer's root) stay alone.

    Provisional join rule for spike S9: a part is a non-mesh node whose children are its per-face
    meshes. TODO(S1): replace with the rule shared/glb/GLB.md sets for Onshape GLBs.
    """
    groups: dict[str, list[str]] = {}
    for name, parent in parents.items():
        if parent is None or parent in skip:
            continue
        groups.setdefault(parent, []).append(name)
    return {p: sorted(ms) for p, ms in groups.items() if len(ms) >= 2}


def sweep_profile(radius: float, segments: int = 16) -> list[tuple[float, float]]:
    """(y, z) points of the backdrop sweep: floor toward the camera, a curve, then the wall.

    Sized from the model's bounding radius. Local +Y is away from the camera at azimuth 0.
    """
    floor_front, bend_start, bend_r, wall_top = -30.0 * radius, 1.5 * radius, 3.0 * radius, 30.0 * radius
    pts = [(floor_front, 0.0), (bend_start, 0.0)]
    for i in range(1, segments):
        t = (math.pi / 2.0) * i / segments
        pts.append((bend_start + bend_r * math.sin(t), bend_r * (1.0 - math.cos(t))))
    pts.append((bend_start + bend_r, bend_r))
    pts.append((bend_start + bend_r, wall_top))
    return pts


# ---------------------------------------------------------------------------------------------
# GLB normalizer math (provisional until spike S1). Pure, tested against shared/glb/vectors/ in
# tests/test_normalize_vectors.py; the booth's src/glb/normalize.ts passes the same vectors.
# Matrices are anything indexable as m[row][col] with 3 rows of 4 (a Blender Matrix works).
# ---------------------------------------------------------------------------------------------

Box = tuple[list[float], list[float]]


def empty_box() -> Box:
    return [math.inf] * 3, [-math.inf] * 3


def union_box(a: Box, b: Box) -> Box:
    return [min(a[0][i], b[0][i]) for i in range(3)], [max(a[1][i], b[1][i]) for i in range(3)]


def axis_aligned(m: Any, rel_eps: float = 1e-9) -> bool:
    """True when the 3x3 part only scales and permutes axes (no real rotation), so a box moved
    through `m` is still the box of the moved points."""
    scale = max(abs(m[i][j]) for i in range(3) for j in range(3))
    if scale == 0.0:
        return True
    return all(sum(1 for j in range(3) if abs(m[i][j]) > rel_eps * scale) <= 1 for i in range(3))


def transform_box(m: Any, lo: list[float] | Vec3, hi: list[float] | Vec3) -> Box:
    """Box of a local box's 8 corners moved through `m`. Exact only when axis_aligned(m)."""
    out = empty_box()
    for i in range(3):
        a, b, c, d = m[i][0], m[i][1], m[i][2], m[i][3]
        # Each output axis is a sum of independent terms: take each term's min and max.
        terms = [(a * lo[0], a * hi[0]), (b * lo[1], b * hi[1]), (c * lo[2], c * hi[2])]
        out[0][i] = d + sum(min(t) for t in terms)
        out[1][i] = d + sum(max(t) for t in terms)
    return out


def transform_points_box(m: Any, coords: Any) -> Box:
    """Box of flat xyz `coords` (x0, y0, z0, x1, ...) moved through `m`: the world-space vertex
    box, like three's Box3.setFromObject(obj, true)."""
    lo, hi = empty_box()
    for i in range(3):
        a, b, c, d = m[i][0], m[i][1], m[i][2], m[i][3]
        vals = [a * x + b * y + c * z for x, y, z in zip(coords[0::3], coords[1::3], coords[2::3], strict=True)]
        if vals:
            lo[i], hi[i] = min(vals) + d, max(vals) + d
    return lo, hi


def mesh_world_box(m: Any, local_box: Box, coords: Callable[[], Any]) -> Box:
    """World box of one mesh's vertices. `local_box` is the box of its local vertices and
    `coords()` returns them as flat xyz. A mesh that is only scaled or axis-permuted takes the fast
    path through its local box; a rotated one moves every vertex, because its local box's corners
    would give a larger box (shared/glb/vectors/rotated.json)."""
    if axis_aligned(m):
        return transform_box(m, *local_box)
    return transform_points_box(m, coords())


# The student's up-axis override (shared/glb/vectors/up_axis.json): which GLB axis points up.
# Blender's glTF importer turns glTF +Y into +Z, (x, y, z) -> (x, -z, y). Each matrix turns that
# imported scene so the chosen GLB axis points up. "auto" picks +Z or +Y from the model's box
# (auto_up_axis, ADR 0008); its row here is the +Z fallback. Onshape writes its own Z-up
# coordinates into the GLB when "Export models oriented Y axis up" is off (S1, the Skadis board;
# ADR 0004). All are proper rotations. The booth's src/glb/up-axis.ts has the same table.
UP_MATRICES: dict[str, tuple[Vec3, Vec3, Vec3]] = {
    "auto": ((1, 0, 0), (0, 0, 1), (0, -1, 0)),
    "+Y": ((1, 0, 0), (0, 1, 0), (0, 0, 1)),
    "+Z": ((1, 0, 0), (0, 0, 1), (0, -1, 0)),
    "-Y": ((1, 0, 0), (0, -1, 0), (0, 0, -1)),
    "-Z": ((1, 0, 0), (0, 0, -1), (0, 1, 0)),
    "+X": ((0, 1, 0), (0, 0, 1), (1, 0, 0)),
    "-X": ((0, -1, 0), (0, 0, 1), (-1, 0, 0)),
}


def up_matrix(up: str) -> tuple[Vec3, Vec3, Vec3]:
    """The 3x3 turn (rows) applied to the imported scene for job.json's "upAxis"."""
    if up not in UP_MATRICES:
        raise RuntimeError(f"unknown upAxis {up!r}; expected one of {', '.join(UP_MATRICES)}")
    return UP_MATRICES[up]


def auto_up_axis(lo: Vec3 | list[float], hi: Vec3 | list[float]) -> str:
    """What "auto" means for a model whose world box, in glTF's own frame, is lo..hi: "+Y" for a
    file exported with Onshape's "Y axis up" on, else "+Z" (ADR 0008).

    That option writes Onshape (x, y, z) as glTF (x, z, -y). A part built from the origin into
    Onshape's +Y (the usual way a sketch gets drawn) then lies entirely at glTF z <= 0 with its
    back face on z = 0, and mostly above glTF y = 0 (Onshape's Top plane). A Z-up export only does
    that for a model built entirely below the Top plane. Both tests allow 1% of the largest extent.
    The booth's src/glb/up-axis.ts autoUpAxis is the same rule."""
    ext = max(hi[i] - lo[i] for i in range(3))
    if not ext > 0:
        return "+Z"
    eps = 0.01 * ext
    behind_z0 = abs(hi[2]) <= eps and lo[2] < -eps
    above_y0 = hi[1] > eps and hi[1] >= -lo[1]
    return "+Y" if behind_z0 and above_y0 else "+Z"


def gltf_box_from_imported(lo: list[float], hi: list[float]) -> tuple[list[float], list[float]]:
    """A box measured in Blender's imported frame, (x, -z, y) of glTF's, back in glTF's frame."""
    return [lo[0], lo[2], -hi[1]], [hi[0], hi[2], -lo[1]]


def resolve_up_axis(up: str, imported_box: tuple[list[float], list[float]] | None) -> str:
    """The override to apply: `up` itself, or for "auto" the axis auto_up_axis picks from the
    scene's box as the importer left it (None: nothing measured, so the +Z fallback)."""
    up_matrix(up)  # validates
    if up != "auto":
        return up
    if imported_box is None:
        return "+Z"
    return auto_up_axis(*gltf_box_from_imported(*imported_box))


def normalize_frame(lo: list[float], hi: list[float]) -> dict[str, Any]:
    """The provisional normalize, in the presets frame (Z up, meters): center the box on x and y
    and put its floor at z = 0. Returns the translation that does it and the framing that
    follows (center and radius, as the booth's boundingSphere computes them)."""
    if not all(math.isfinite(v) for v in (*lo, *hi)):
        raise RuntimeError("the GLB has no vertices")
    t = [-(lo[0] + hi[0]) / 2.0, -(lo[1] + hi[1]) / 2.0, -lo[2]]
    bmin = [lo[i] + t[i] for i in range(3)]
    bmax = [hi[i] + t[i] for i in range(3)]
    size = [hi[i] - lo[i] for i in range(3)]
    return {
        "translation": t,
        "bboxMin": bmin,
        "bboxMax": bmax,
        "center": [(bmin[i] + bmax[i]) / 2.0 for i in range(3)],
        "radius": 0.5 * math.sqrt(sum(s * s for s in size)),
    }


# ---------------------------------------------------------------------------------------------
# Wood UVs and color math (shared/materials/WOOD.md). Pure, tested against
# shared/materials/wood_vectors/ in tests/test_wood.py. The booth's src/uv/wood-uv.ts matches.
# ---------------------------------------------------------------------------------------------

DEFAULT_REPEAT_M = 0.6
OFFSET_SPAN_M = 2.0
WOOD_UV_NAME = "RK_WoodUV"
_TIE = 1e-6

Vec3 = tuple[float, float, float]


def fnv1a32(text: str) -> int:
    h = 0x811C9DC5
    for byte in text.encode("utf-8"):
        h ^= byte
        h = (h * 0x01000193) & 0xFFFFFFFF
    return h


def wood_offset(part_key: str) -> tuple[float, float]:
    h = fnv1a32(part_key)
    return ((h & 0xFFFF) / 65536.0, (h >> 16) / 65536.0)


def wood_repeat_m(physical_size_cm: float | None) -> float:
    return DEFAULT_REPEAT_M if physical_size_cm is None else physical_size_cm / 100.0


def dominant_axis(values: Vec3 | list[float]) -> int:
    """Index of the largest value; a later axis wins only by more than 1e-6 of the largest."""
    eps = _TIE * max(values)
    best = 0
    for a in (1, 2):
        if values[a] > values[best] + eps:
            best = a
    return best


def bbox(positions: list[Vec3]) -> tuple[list[float], list[float]]:
    lo = [math.inf] * 3
    hi = [-math.inf] * 3
    for p in positions:
        for i in range(3):
            if p[i] < lo[i]:
                lo[i] = p[i]
            if p[i] > hi[i]:
                hi[i] = p[i]
    return lo, hi


def face_normal(corners: list[Vec3]) -> Vec3:
    """Newell's normal; for a triangle this is (b - a) x (c - a)."""
    if len(corners) == 3:
        a, b, c = corners
        u = (b[0] - a[0], b[1] - a[1], b[2] - a[2])
        v = (c[0] - a[0], c[1] - a[1], c[2] - a[2])
        return (u[1] * v[2] - u[2] * v[1], u[2] * v[0] - u[0] * v[2], u[0] * v[1] - u[1] * v[0])
    nx = ny = nz = 0.0
    for i, p in enumerate(corners):
        q = corners[(i + 1) % len(corners)]
        nx += (p[1] - q[1]) * (p[2] + q[2])
        ny += (p[2] - q[2]) * (p[0] + q[0])
        nz += (p[0] - q[0]) * (p[1] + q[1])
    return (nx, ny, nz)


def wood_axes(normal_axis: int, long_axis: int) -> tuple[int, int]:
    """(grain axis G, cross axis C) for a face whose dominant normal axis is `normal_axis`."""
    if normal_axis != long_axis:
        return long_axis, 3 - normal_axis - long_axis
    return (long_axis + 1) % 3, (long_axis + 2) % 3


class WoodMapping:
    """The per-part constants of WOOD.md: bounding box, long axis, repeat, and offset."""

    def __init__(self, positions: list[Vec3], grain_axis: str | None, physical_size_cm: float | None, part_key: str):
        self.lo, self.hi = bbox(positions)
        self.size = [self.hi[i] - self.lo[i] for i in range(3)]
        self.long_axis = dominant_axis(self.size)
        self.repeat = wood_repeat_m(physical_size_cm)
        self.offset = wood_offset(part_key)
        self.grain_v = grain_axis == "v"

    def normal_axis(self, corners: list[Vec3]) -> int:
        n = face_normal(corners)
        return dominant_axis((abs(n[0]), abs(n[1]), abs(n[2])))

    def wood_coords(self, p: Vec3, normal_axis: int) -> tuple[float, float]:
        """(a, b) in meters: along the grain and across it, offset per part (WOOD.md step 7)."""
        g_ax, c_ax = wood_axes(normal_axis, self.long_axis)
        ou, ov = self.offset
        return (p[g_ax] - self.lo[g_ax] + OFFSET_SPAN_M * ou, p[c_ax] - self.lo[c_ax] + OFFSET_SPAN_M * ov)

    def uv(self, p: Vec3, normal_axis: int) -> tuple[float, float]:
        a, b = self.wood_coords(p, normal_axis)
        r = self.repeat
        return (b / r, a / r) if self.grain_v else (a / r, b / r)

    def face_uvs(self, corners: list[Vec3]) -> list[tuple[float, float]]:
        n_ax = self.normal_axis(corners)
        return [self.uv(p, n_ax) for p in corners]


def wood_uvs(
    positions: list[Vec3],
    faces: list[list[int]],
    grain_axis: str | None,
    physical_size_cm: float | None,
    part_key: str,
) -> list[list[tuple[float, float]]]:
    """Corner UVs for every face of one part. `positions` are Z-up meters (world space)."""
    m = WoodMapping(positions, grain_axis, physical_size_cm, part_key)
    return [m.face_uvs([positions[i] for i in f]) for f in faces]


SRGB_LUT = [srgb8_to_linear(i) for i in range(256)]


def mean_linear_rgb(counts: list[dict[int, int]]) -> tuple[float, float, float]:
    """Mean of lin(byte) per channel, from per-channel histograms {byte: pixel count}."""
    out = []
    for hist in counts:
        total = sum(hist.values())
        out.append(sum(SRGB_LUT[b] * n for b, n in hist.items()) / total if total else 0.0)
    return (out[0], out[1], out[2])


def tint_factor(mean_linear: tuple[float, float, float], tint_srgb8: list[int]) -> tuple[float, float, float]:
    r, g, b = (srgb8_to_linear(t) / max(m, 1e-4) for t, m in zip(tint_srgb8, mean_linear, strict=True))
    return (r, g, b)


def roughness_factor(mean_raw: float, roughness: float) -> float:
    return roughness / max(mean_raw, 1e-4)


# ---------------------------------------------------------------------------------------------
# Blender side
# ---------------------------------------------------------------------------------------------

PRINCIPLED_INPUTS = {
    "metalness": "Metallic",
    "roughness": "Roughness",
    "ior": "IOR",
    "clearcoat": "Coat Weight",
    "clearcoatRoughness": "Coat Roughness",
    "anisotropy": "Anisotropic",
    "transmission": "Transmission Weight",
    "sheen": "Sheen Weight",
    "sheenRoughness": "Sheen Roughness",
}


def set_input(node: Any, name: str, value: Any) -> None:
    sock = node.inputs.get(name)
    if sock is not None:
        sock.default_value = value


def new_node_material(name: str) -> tuple[Any, Any]:
    mat = bpy.data.materials.new(name)
    if bpy.app.version < (5, 0, 0):
        mat.use_nodes = True  # Always on (and deprecated) from Blender 5.
    nt = mat.node_tree
    nt.nodes.clear()
    out = nt.nodes.new("ShaderNodeOutputMaterial")
    bsdf = nt.nodes.new("ShaderNodeBsdfPrincipled")
    nt.links.new(bsdf.outputs["BSDF"], out.inputs["Surface"])
    return mat, bsdf


def build_material(
    spec: dict[str, Any], rgb_override: tuple[float, float, float] | None = None, wood: WoodSet | None = None
) -> Any:
    mat, bsdf = new_node_material("RK_" + str(spec.get("label", spec["key"])))
    lin = rgb_override or tuple(srgb8_to_linear(c) for c in spec["rgb"])
    set_input(bsdf, "Base Color", (*lin, 1.0))
    for key, input_name in PRINCIPLED_INPUTS.items():
        if key in spec["pbr"]:
            set_input(bsdf, input_name, float(spec["pbr"][key]))
    alpha = float(spec.get("alpha", 1.0))
    if alpha < 1.0 and float(spec["pbr"].get("transmission", 0.0)) == 0.0:
        set_input(bsdf, "Alpha", alpha)
    if float(spec.get("emission", 0.0)) > 0.0:
        set_input(bsdf, "Emission Color", (*lin, 1.0))
        set_input(bsdf, "Emission Strength", float(spec["emission"]))
    if wood is not None:
        wood_nodes(mat, bsdf, wood, spec)
    return mat


# ---------------------------------------------------------------------------------------------
# Wood (shared/materials/WOOD.md): maps from the 2K zip, box-projected UVs, tint and roughness.
# ---------------------------------------------------------------------------------------------


class WoodSet:
    """One texture asset's extracted maps plus the stats WOOD.md's color math needs."""

    def __init__(self, asset_id: str, meta: dict[str, Any], paths: dict[str, str]):
        self.asset_id = asset_id
        self.grain_axis: str | None = meta.get("grainAxis")
        self.physical_size_cm: float | None = meta.get("physicalSizeCm")
        self.tint_mode = str(meta.get("tint") or "none")
        self.paths = paths
        self._images: dict[str, Any] = {}
        self._mean_rgb: tuple[float, float, float] | None = None
        self._mean_rough: float | None = None

    def image(self, role: str) -> Any:
        if role not in self._images:
            img = bpy.data.images.load(self.paths[role], check_existing=True)
            img.colorspace_settings.name = "sRGB" if role == "color" else "Non-Color"
            self._images[role] = img
        return self._images[role]

    def _raw_channels(self, role: str) -> tuple[Any, int]:
        """Raw byte/255 values (no color management) as a flat RGBA array.array."""
        import array

        img = bpy.data.images.load(self.paths[role], check_existing=False)
        try:
            img.colorspace_settings.name = "Non-Color"
            n = img.size[0] * img.size[1]
            buf = array.array("f", bytes(4 * 4 * n))
            img.pixels.foreach_get(buf)
            return buf, n
        finally:
            bpy.data.images.remove(img)

    def mean_linear_rgb(self) -> tuple[float, float, float]:
        if self._mean_rgb is None:
            from collections import Counter

            buf, _n = self._raw_channels("color")
            merged = []
            for k in range(3):
                # Byte images read back as exact multiples of 1/255; round to the byte anyway.
                h: dict[int, int] = {}
                for v, c in Counter(buf[k::4]).items():
                    b = min(255, max(0, round(v * 255.0)))
                    h[b] = h.get(b, 0) + c
                merged.append(h)
            self._mean_rgb = mean_linear_rgb(merged)
        return self._mean_rgb

    def mean_roughness(self) -> float:
        if self._mean_rough is None:
            buf, n = self._raw_channels("roughness")
            self._mean_rough = sum(buf[1::4]) / n if n else 0.0
        return self._mean_rough


def prepare_wood(textures: dict[str, Any], texture_dir: str) -> tuple[dict[str, WoodSet], dict[str, str]]:
    """Extract the color, roughness, and normal JPGs of each texture zip into texture_dir.

    Only the three maps named in the manifest are read from the zip. The bundled .blend (which
    can carry Python) and the other files are never extracted or opened. Returns the usable
    sets and a note per texture that falls back to the flat tint.
    """
    import zipfile

    sets: dict[str, WoodSet] = {}
    notes: dict[str, str] = {}
    for asset_id, meta in textures.items():
        zip_path = meta.get("zip")
        if not zip_path or not os.path.exists(zip_path):
            notes[asset_id] = "zip not fetched; flat tint"
            continue
        dest = os.path.join(texture_dir, asset_id)
        os.makedirs(dest, exist_ok=True)
        paths: dict[str, str] = {}
        try:
            with zipfile.ZipFile(zip_path) as zf:
                names = zf.namelist()
                for role in ("color", "roughness", "normal"):
                    suffix = "_" + str(meta["maps"][role]) + ".jpg"
                    member = next((n for n in names if n.endswith(suffix) and "/" not in n), None)
                    if member is None:
                        raise KeyError(f"no *{suffix} in {os.path.basename(zip_path)}")
                    out = os.path.join(dest, role + ".jpg")  # our own name: no path from the zip
                    info = zf.getinfo(member)
                    if not os.path.exists(out) or os.path.getsize(out) != info.file_size:
                        with zf.open(member) as src, open(out + ".part", "wb") as dst:
                            while chunk := src.read(1 << 20):
                                dst.write(chunk)
                        os.replace(out + ".part", out)
                    paths[role] = out
        except (OSError, KeyError, zipfile.BadZipFile) as e:
            notes[asset_id] = f"could not extract ({e}); flat tint"
            continue
        sets[asset_id] = WoodSet(asset_id, meta, paths)
    return sets, notes


def wood_nodes(mat: Any, bsdf: Any, wood: WoodSet, spec: dict[str, Any]) -> None:
    nt = mat.node_tree
    uv = nt.nodes.new("ShaderNodeUVMap")
    uv.uv_map = WOOD_UV_NAME

    def tex(role: str) -> Any:
        node = nt.nodes.new("ShaderNodeTexImage")
        node.image = wood.image(role)
        node.extension = "REPEAT"
        node.interpolation = "Linear"
        nt.links.new(uv.outputs["UV"], node.inputs["Vector"])
        return node

    color = tex("color")
    if wood.tint_mode == "family":
        # Normalize the map's linear mean to white, then multiply by the family tint.
        factor = tint_factor(wood.mean_linear_rgb(), list(spec["rgb"]))
        mul = nt.nodes.new("ShaderNodeVectorMath")
        mul.operation = "MULTIPLY"
        nt.links.new(color.outputs["Color"], mul.inputs[0])
        mul.inputs[1].default_value = factor
        nt.links.new(mul.outputs["Vector"], bsdf.inputs["Base Color"])
    else:
        nt.links.new(color.outputs["Color"], bsdf.inputs["Base Color"])

    rough = tex("roughness")
    scale = nt.nodes.new("ShaderNodeMath")
    scale.operation = "MULTIPLY"
    scale.use_clamp = True
    nt.links.new(rough.outputs["Color"], scale.inputs[0])
    scale.inputs[1].default_value = roughness_factor(wood.mean_roughness(), float(spec["pbr"]["roughness"]))
    nt.links.new(scale.outputs["Value"], bsdf.inputs["Roughness"])

    normal = tex("normal")
    nmap = nt.nodes.new("ShaderNodeNormalMap")
    nmap.space = "TANGENT"
    nmap.uv_map = WOOD_UV_NAME
    nt.links.new(normal.outputs["Color"], nmap.inputs["Color"])
    nt.links.new(nmap.outputs["Normal"], bsdf.inputs["Normal"])


def part_key_of(obj: Any) -> str:
    """The booth's part key: the glTF node name.

    TODO(S1): unnamed nodes get the booth's "h:" hash key there, but an importer-made name here,
    so only their texture offsets differ. Blender also cuts names at 63 bytes.
    """
    return base_name(obj.name)


def apply_wood_uvs(obj: Any, wood_by_slot: dict[int, WoodSet]) -> int:
    """Write WOOD.md UVs into a new UV layer on `obj`, for every polygon (all slots together).

    Polygons whose slot has no wood material get UVs from the first wood set, so the layer is
    complete. Returns the polygon count.

    TODO(S1): Onshape GLBs are not expected to carry usable UVs, so any imported UV layers are
    ignored. shared/glb/GLB.md (spike S1) will confirm.
    """
    import array

    if obj.data.users > 1:  # instanced mesh: UVs come from world positions, so give it its own copy
        obj.data = obj.data.copy()
    mesh = obj.data
    nv = len(mesh.vertices)
    co = array.array("f", bytes(4 * 3 * nv))
    mesh.vertices.foreach_get("co", co)
    mw = obj.matrix_world
    m = [[float(mw[r][c]) for c in range(4)] for r in range(3)]
    world: list[Vec3] = []
    for i in range(nv):
        x, y, z = co[3 * i], co[3 * i + 1], co[3 * i + 2]
        world.append(
            (
                m[0][0] * x + m[0][1] * y + m[0][2] * z + m[0][3],
                m[1][0] * x + m[1][1] * y + m[1][2] * z + m[1][3],
                m[2][0] * x + m[2][1] * y + m[2][2] * z + m[2][3],
            )
        )
    key = part_key_of(obj)
    mappings = {slot: WoodMapping(world, w.grain_axis, w.physical_size_cm, key) for slot, w in wood_by_slot.items()}
    default_mapping = next(iter(mappings.values()))

    loop_vert = array.array("i", bytes(4 * len(mesh.loops)))
    mesh.loops.foreach_get("vertex_index", loop_vert)
    uvs = array.array("f", bytes(4 * 2 * len(mesh.loops)))
    for poly in mesh.polygons:
        start, total = poly.loop_start, poly.loop_total
        corners = [world[loop_vert[li]] for li in range(start, start + total)]
        mapping = mappings.get(poly.material_index, default_mapping)
        for j, (u, v) in enumerate(mapping.face_uvs(corners)):
            uvs[2 * (start + j)] = u
            uvs[2 * (start + j) + 1] = v
    layer = mesh.uv_layers.get(WOOD_UV_NAME) or mesh.uv_layers.new(name=WOOD_UV_NAME)
    layer.data.foreach_set("uv", uvs)
    mesh.uv_layers.active = layer
    layer.active_render = True
    return len(mesh.polygons)


def imported_color(mat: Any) -> tuple[float, float, float, float]:
    if mat is None or mat.node_tree is None:
        return (1.0, 1.0, 1.0, 1.0)
    for node in mat.node_tree.nodes:
        if node.type == "BSDF_PRINCIPLED":
            c = node.inputs["Base Color"].default_value
            a = node.inputs["Alpha"].default_value
            return (float(c[0]), float(c[1]), float(c[2]), float(a))
    c = mat.diffuse_color
    return (float(c[0]), float(c[1]), float(c[2]), float(c[3]))


def base_name(name: str) -> str:
    return re.sub(r"\.\d{3}$", "", name)


def override_for(obj: Any, parts: dict[str, Any]) -> dict[str, Any] | None:
    o = obj
    while o is not None:
        spec = parts.get(o.name) or parts.get(base_name(o.name))
        if spec is not None:
            return spec  # type: ignore[no-any-return]
        o = o.parent
    return None


def apply_materials(
    meshes: list[Any],
    resolved: dict[str, Any],
    wood: dict[str, WoodSet] | None = None,
    key_counts: dict[str, int] | None = None,
) -> tuple[dict[str, int], dict[Any, dict[int, WoodSet]]]:
    """Assign materials. Returns use counts per label, and per object the wood set of each
    textured material slot (for apply_wood_uvs). `key_counts`, if given, gets use counts per
    resolved.json spec key ("fallback:<color key>" for a color missing from resolved.json), so the
    contact sheet's legend lists exactly the materials that rendered."""
    wood = wood or {}
    key_counts = key_counts if key_counts is not None else {}
    by_color: dict[str, Any] = resolved["byColor"]
    parts: dict[str, Any] = resolved["parts"]
    built: dict[str, Any] = {}
    counts: dict[str, int] = {}
    wood_slots: dict[Any, dict[int, WoodSet]] = {}

    def wood_for(spec: dict[str, Any]) -> WoodSet | None:
        tex = spec.get("texture")
        return wood.get(tex) if tex else None

    def material_for(spec: dict[str, Any], rgb: tuple[float, float, float] | None = None) -> Any:
        cache_key = spec["key"] + ("" if rgb is None else ":{:.4f},{:.4f},{:.4f}".format(*rgb))
        if cache_key not in built:
            built[cache_key] = build_material(spec, rgb, wood_for(spec))
        counts[spec["label"]] = counts.get(spec["label"], 0) + 1
        used_key = spec["key"] if rgb is None else "fallback:" + color_key((*rgb, 1.0))
        key_counts[used_key] = key_counts.get(used_key, 0) + 1
        return built[cache_key]

    for obj in meshes:
        ov = override_for(obj, parts)
        if not obj.material_slots:
            obj.data.materials.append(None)
        for index, slot in enumerate(obj.material_slots):
            if ov is not None:
                spec = ov
                slot.material = material_for(ov)
            else:
                rgba = imported_color(slot.material)
                key = color_key(rgba)
                spec = by_color.get(key)
                if spec is None:
                    near = nearest_key(key, list(by_color))
                    spec = by_color[near] if near else None
                if spec is None:
                    # Not in resolved.json (should not happen): fallback family in the part's own color.
                    spec = resolved["fallback"]
                    slot.material = material_for(spec, rgba[:3])
                else:
                    slot.material = material_for(spec)
            ws = wood_for(spec)
            if ws is not None:
                wood_slots.setdefault(obj, {})[index] = ws
    return counts, wood_slots


def world_bbox(objs: list[Any]) -> tuple[list[float], list[float]]:
    """Box of the meshes' world-space vertices (mesh_world_box), like the booth's Box3."""
    import array

    box = empty_box()
    for obj in objs:
        verts = obj.data.vertices
        if len(verts) == 0:
            continue

        def coords(verts: Any = verts) -> array.array[float]:
            out = array.array("f", bytes(4 * 3 * len(verts)))
            verts.foreach_get("co", out)
            return out

        local = bbox([(c[0], c[1], c[2]) for c in obj.bound_box])
        box = union_box(box, mesh_world_box(obj.matrix_world, local, coords))
    return box


def import_and_normalize(glb: str, up: str = "auto") -> tuple[Any, list[Any], dict[str, Any]]:
    up_matrix(up)  # an unknown value fails before the import
    before = set(bpy.data.objects)
    bpy.ops.import_scene.gltf(filepath=glb)
    imported = [o for o in bpy.data.objects if o not in before]
    meshes = [o for o in imported if o.type == "MESH"]
    if not meshes:
        raise RuntimeError("the GLB has no meshes")
    bpy.context.view_layer.update()
    used = resolve_up_axis(up, world_bbox(meshes) if up == "auto" else None)
    turn = up_matrix(used)
    if turn != UP_MATRICES["+Y"]:  # +Y is what the importer already did
        # The up-axis override turns the whole scene about the origin before anything is
        # measured, so the box, floor, framing, and ground all follow it, as in the booth.
        from mathutils import Matrix

        m = Matrix(([*turn[0], 0.0], [*turn[1], 0.0], [*turn[2], 0.0], [0.0, 0.0, 0.0, 1.0]))
        for o in imported:
            if o.parent is None:
                o.matrix_world = m @ o.matrix_world
        bpy.context.view_layer.update()
    frame = normalize_frame(*world_bbox(meshes))
    t = frame["translation"]

    # Provisional normalize (normalize_frame): center on x and y, rest on z = 0, after the turn
    # above (auto: Z up, or Y up when the box says "Y axis up" was on; ADR 0008).
    # TODO(S1): apply shared/glb/GLB.md (Onshape up axis, units, and joining per-face meshes
    # into one object per part) once spike S1 writes it. Start with new shared/glb/vectors/.
    root = bpy.data.objects.new("RK_Root", None)
    bpy.context.scene.collection.objects.link(root)
    # Parent at -t, then move the root to the origin: everything shifts by t, and the root (the
    # turntable pivot) sits at the normalized model's floor center.
    root.location = (-t[0], -t[1], -t[2])
    bpy.context.view_layer.update()
    for o in imported:
        if o.parent is None:
            mw = o.matrix_world.copy()
            o.parent = root
            o.matrix_parent_inverse = root.matrix_world.inverted()
            o.matrix_world = mw
    root.location = (0.0, 0.0, 0.0)
    bpy.context.view_layer.update()
    # bboxMin/Max, center, radius, and translation, all in the normalized presets frame. The
    # booth's DoF focusPoint is picked in this same frame, so it goes to Cycles unconverted.
    info = {"objects": len(imported), "meshes": len(meshes), "upAxis": up, "upAxisUsed": used, **frame}
    return root, meshes, info


def join_per_part(root: Any, meshes: list[Any]) -> tuple[list[Any], int]:
    """Join each part's per-face meshes (part_groups) into one object. Returns the surviving mesh
    objects and the number of parts joined."""
    by_name = {o.name: o for o in meshes}
    parents = {o.name: (o.parent.name if o.parent is not None and o.parent.type != "MESH" else None) for o in meshes}
    groups = part_groups(parents, {root.name})
    joined: set[str] = set()
    for names in groups.values():
        objs = [by_name[n] for n in names]
        target = objs[0]
        with bpy.context.temp_override(
            active_object=target, object=target, selected_objects=objs, selected_editable_objects=objs
        ):
            bpy.ops.object.join()
        joined.update(names[1:])
    survivors = [o for n, o in by_name.items() if n not in joined]
    return survivors, len(groups)


def build_ground(env: dict[str, Any], radius: float) -> tuple[Any | None, Any | None]:
    """The sweep (when the backdrop is on) and a shadow-catcher floor (when one may be needed).

    Sweep mode shows the sweep, or the catcher over the HDRI when the backdrop is off. Transparent
    mode hides the sweep and shows the catcher only with "keep the ground shadow" on
    (set_background). A transparent job builds both, since its turntable renders on the sweep.
    """
    transparent = env.get("background") in CLEAR_MODES
    sweep = build_sweep(env, radius) if env["backdrop"]["enabled"] else None
    catcher = None
    if env.get("shadowCatcher") and (transparent or sweep is None):
        s = 40.0 * radius
        mesh = bpy.data.meshes.new("RK_ShadowCatcher")
        mesh.from_pydata([(-s, -s, 0), (s, -s, 0), (s, s, 0), (-s, s, 0)], [], [(0, 1, 2, 3)])
        catcher = bpy.data.objects.new("RK_ShadowCatcher", mesh)
        bpy.context.scene.collection.objects.link(catcher)
        catcher.is_shadow_catcher = True
        # The floor's color still bounces light onto the model, as the booth's ground plane does.
        mat, bsdf = new_node_material("RK_Ground")
        lin = tuple(srgb8_to_linear(c) for c in env["backdrop"]["rgb"])
        set_input(bsdf, "Base Color", (*lin, 1.0))
        set_input(bsdf, "Roughness", float(env["backdrop"]["roughness"]))
        catcher.data.materials.append(mat)
    return sweep, catcher


CLEAR_MODES = ("transparent", "white")
"""Backgrounds rendered with a transparent film. White is then laid over white (flatten_on_white)."""


def flatten_on_white(path: str, shadow_opacity: float) -> None:
    """White background: lay a transparent render over white, with the ground shadow (the shadow
    catcher's black, partly transparent pixels) at `shadow_opacity`. Matches flattenOnWhite() in
    booth/src/render/transparent.ts."""
    import numpy as np  # bundled with Blender

    img = bpy.data.images.load(path, check_existing=False)
    try:
        img.colorspace_settings.name = "Non-Color"  # the PNG's own bytes, no conversion
        w, h = img.size
        px = np.empty(w * h * 4, dtype=np.float32)
        img.pixels.foreach_get(px)
        px = px.reshape(-1, 4)
        rgb, a = px[:, :3], px[:, 3:4]
        shadow = (a < 1.0) & (rgb.max(axis=1, keepdims=True) < 8.0 / 255.0)
        a = np.where(shadow, a * float(shadow_opacity), a)
        px[:, :3] = rgb * a + (1.0 - a)
        px[:, 3] = 1.0
        img.pixels.foreach_set(px.ravel())
        img.filepath_raw = path
        img.file_format = "PNG"
        img.save()
    finally:
        bpy.data.images.remove(img)


def set_background(mode: str, sweep: Any | None, catcher: Any | None) -> None:
    """Transparent: film transparent, no sweep, the catcher (if any) keeps the ground shadow; the
    HDRI still lights the model and shows in reflections. Sweep: the sweep, or the catcher over
    the HDRI when there is no sweep."""
    transparent = mode in CLEAR_MODES
    scene = bpy.context.scene
    scene.render.film_transparent = transparent
    scene.render.image_settings.color_mode = "RGBA" if transparent else "RGB"
    if sweep is not None:
        sweep.hide_render = transparent
    if catcher is not None:
        catcher.hide_render = not transparent and sweep is not None


def set_dof(cam: Any, f_stop: float | None, distance: float | None) -> None:
    dof = cam.data.dof
    dof.use_dof = f_stop is not None
    if f_stop is not None and distance is not None:
        dof.aperture_fstop = float(f_stop)
        dof.aperture_blades = 0  # round bokeh, like the booth
        dof.focus_object = None
        dof.focus_distance = float(distance)


def build_sweep(env: dict[str, Any], radius: float) -> Any:
    backdrop = env["backdrop"]
    profile = sweep_profile(radius)
    w = 30.0 * radius
    verts = [(x, y, z) for (y, z) in profile for x in (-w, w)]
    faces = [(2 * i, 2 * i + 1, 2 * i + 3, 2 * i + 2) for i in range(len(profile) - 1)]
    mesh = bpy.data.meshes.new("RK_Sweep")
    mesh.from_pydata(verts, [], faces)
    for poly in mesh.polygons:
        poly.use_smooth = True
    obj = bpy.data.objects.new("RK_Sweep", mesh)
    bpy.context.scene.collection.objects.link(obj)
    mat, bsdf = new_node_material("RK_Backdrop")
    lin = tuple(srgb8_to_linear(c) for c in backdrop["rgb"])
    set_input(bsdf, "Base Color", (*lin, 1.0))
    set_input(bsdf, "Roughness", float(backdrop["roughness"]))
    # A lit backdrop: the sweep glows in its own color, like a separately lit studio wall, so it
    # reads white without the scene's light washing over the model.
    glow = float(backdrop.get("emission", 0.0))
    if glow > 0.0:
        set_input(bsdf, "Emission Color", (*lin, 1.0))
        set_input(bsdf, "Emission Strength", glow)
    obj.data.materials.append(mat)
    return obj


def build_world(env: dict[str, Any]) -> str:
    scene = bpy.context.scene
    world = scene.world or bpy.data.worlds.new("RK_World")
    scene.world = world
    if bpy.app.version < (5, 0, 0):
        world.use_nodes = True
    nt = world.node_tree
    nt.nodes.clear()
    out = nt.nodes.new("ShaderNodeOutputWorld")
    bg = nt.nodes.new("ShaderNodeBackground")
    bg.inputs["Strength"].default_value = 2.0 ** (float(env["exposureEv"]) + float(env.get("intensityEv", 0.0)))
    nt.links.new(bg.outputs["Background"], out.inputs["Surface"])
    path = env.get("hdriPath")
    if path and os.path.exists(path):
        coord = nt.nodes.new("ShaderNodeTexCoord")
        mapping = nt.nodes.new("ShaderNodeMapping")
        tex = nt.nodes.new("ShaderNodeTexEnvironment")
        tex.image = bpy.data.images.load(path, check_existing=True)
        mapping.inputs["Rotation"].default_value[2] = math.radians(float(env["rotationDeg"]))
        nt.links.new(coord.outputs["Generated"], mapping.inputs["Vector"])
        nt.links.new(mapping.outputs["Vector"], tex.inputs["Vector"])
        nt.links.new(tex.outputs["Color"], bg.inputs["Color"])
        return "hdri"
    # Neutral gray fallback when the HDRI hasn't been fetched (fetch_assets.py).
    bg.inputs["Color"].default_value = (0.5, 0.5, 0.5, 1.0)
    return "gray"


def light_direction(azimuth_deg: float, elevation_deg: float) -> tuple[float, float, float]:
    """Unit vector from the model toward the light, the camera's convention (PRESETS.md)."""
    az, el = math.radians(azimuth_deg), math.radians(elevation_deg)
    return (math.sin(az) * math.cos(el), -math.cos(az) * math.cos(el), math.sin(el))


def build_key_light(env: dict[str, Any]) -> Any | None:
    """The key light: a sun with no angle, so its shadows are as sharp as the booth's directional
    light. aim_key_light() points it for each view. None when it's off."""
    key = env.get("keyLight")
    if not key or not key.get("enabled") or float(key.get("strength", 0)) <= 0:
        return None
    data = bpy.data.lights.new("RK_Key", type="SUN")
    data.energy = float(key["strength"])
    data.angle = 0.0
    obj = bpy.data.objects.new("RK_Key", data)
    bpy.context.scene.collection.objects.link(obj)
    return obj


def key_light_azimuth(key: dict[str, Any], camera_azimuth_deg: float) -> float:
    """The key light's azimuth is relative to the camera (0 = from the camera, 90 = its right),
    so every view, and the sweep behind the model, is lit the same way. A turntable turns the
    model under it. Matches keyLightWorldAzimuth() in booth/src/scene/lighting.ts."""
    return (camera_azimuth_deg + float(key["azimuthDeg"])) % 360.0


def aim_key_light(obj: Any | None, env: dict[str, Any], camera_azimuth_deg: float) -> list[float] | None:
    if obj is None:
        return None
    from mathutils import Vector  # Blender only

    key = env["keyLight"]
    d = light_direction(key_light_azimuth(key, camera_azimuth_deg), float(key["elevationDeg"]))
    # A sun shines down its local -Z axis: point -Z from the light toward the model.
    obj.rotation_euler = (-Vector(d)).to_track_quat("-Z", "Y").to_euler()
    return [round(c, 6) for c in d]


VIEW_TRANSFORMS = {"agx": "AgX", "pbr_neutral": "Khronos PBR Neutral", "standard": "Standard"}


def setup_look(look: dict[str, Any]) -> str:
    vs = bpy.context.scene.view_settings
    # look.json toneMapping -> Blender view transform. three.js: AgXToneMapping, NeutralToneMapping.
    transform = VIEW_TRANSFORMS.get(str(look.get("toneMapping", "agx")).lower(), "Standard")
    try:
        vs.view_transform = transform
    except TypeError:
        transform = vs.view_transform
    agx_look = str(look.get("agxLook", "none"))
    if agx_look.lower() != "none":
        try:
            vs.look = "AgX - " + agx_look.replace("_", " ").title()
        except TypeError:
            pass
    vs.exposure = float(look.get("exposureEv", 0.0))
    wb = float(look.get("whiteBalanceK", 6500))
    if wb != 6500 and hasattr(vs, "use_white_balance"):
        vs.use_white_balance = True
        vs.white_balance_temperature = wb
    return str(transform)


GPU_TYPES = {"darwin": ["METAL"], "linux": ["OPTIX", "CUDA", "HIP", "ONEAPI"], "win32": ["OPTIX", "CUDA", "HIP"]}


def setup_cycles(render: dict[str, Any]) -> dict[str, Any]:
    scene = bpy.context.scene
    scene.render.engine = "CYCLES"
    want = str(render.get("device", "auto")).lower()
    used = "CPU"
    names: list[str] = []
    if want in ("auto", "gpu"):
        prefs = bpy.context.preferences.addons["cycles"].preferences
        for dtype in GPU_TYPES.get(sys.platform, []):
            try:
                prefs.compute_device_type = dtype
                prefs.get_devices()
            except (TypeError, ValueError):
                continue
            gpus = [d for d in prefs.devices if d.type == dtype]
            if gpus:
                for d in prefs.devices:
                    d.use = d.type == dtype
                names = [d.name for d in gpus]
                used = dtype
                break
        if used == "CPU" and want == "gpu":
            raise RuntimeError("device = gpu, but Cycles found no GPU")
    scene.cycles.device = "GPU" if used != "CPU" else "CPU"
    scene.cycles.samples = int(render["samples"])
    scene.cycles.use_denoising = bool(render.get("denoise", True))
    if scene.cycles.use_denoising:
        scene.cycles.denoiser = "OPENIMAGEDENOISE"
    scene.render.resolution_x = int(render["width"])
    scene.render.resolution_y = int(render["height"])
    scene.render.resolution_percentage = 100
    scene.render.film_transparent = False  # set_background() turns it on for transparent stills
    scene.render.image_settings.file_format = "PNG"
    scene.render.image_settings.color_mode = "RGB"
    scene.render.image_settings.color_depth = "8"
    return {"device": used, "gpus": names}


def place_camera(cam: Any, center: list[float], radius: float, view: dict[str, Any], w: int, h: int) -> float:
    cam.data.sensor_fit = "AUTO"
    cam.data.sensor_width = SENSOR_MM
    cam.data.lens = float(view["focalLengthMm"])
    pos = camera_position((center[0], center[1], center[2]), radius, view, w, h)
    cam.location = pos
    cam.rotation_mode = "XYZ"
    cam.rotation_euler = camera_euler(view["azimuthDeg"], view["elevationDeg"])
    dist = math.dist(pos, center)
    cam.data.clip_start = max(0.001, dist / 1000.0)
    cam.data.clip_end = dist + 100.0 * radius
    return dist


def render_to(path: str) -> float:
    t0 = time.monotonic()
    bpy.context.scene.render.filepath = path
    bpy.ops.render.render(write_still=True)
    return time.monotonic() - t0


def peak_rss_mb() -> float | None:
    """Peak resident memory of this Blender process (ru_maxrss is bytes on macOS, KiB on Linux)."""
    if resource is None:
        return None
    rss = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
    return round(rss / (1024 * 1024) if sys.platform == "darwin" else rss / 1024, 1)


def sustain(cam: Any, backdrop: Any | None, norm: dict[str, Any], job: dict[str, Any], out_dir: str) -> dict[str, Any]:
    """Spike S9: render the first view back to back until `seconds` pass (or `maxRenders` renders)."""
    cfg = job["sustain"]
    seconds = float(cfg["seconds"])
    max_renders = int(cfg.get("maxRenders") or 0)
    view = job["views"][0]
    w, h = int(job["render"]["width"]), int(job["render"]["height"])
    if backdrop is not None:
        backdrop.rotation_euler = (0.0, 0.0, math.radians(view["azimuthDeg"]))
    place_camera(cam, norm["center"], norm["radius"], view, w, h)
    tmp = os.path.join(out_dir, "sustain.part.png")
    renders: list[dict[str, float]] = []
    start = time.monotonic()
    while time.monotonic() - start < seconds and (not max_renders or len(renders) < max_renders):
        at = time.monotonic() - start
        secs = render_to(tmp)
        renders.append({"at": round(at, 2), "seconds": round(secs, 3)})
        mark("sustain-done", len(renders), f"{secs:.2f}")
    if os.path.exists(tmp):
        os.remove(tmp)
    return {"view": view["id"], "seconds": seconds, "renders": renders}


def main(job_path: str) -> int:
    with open(job_path, encoding="utf-8") as f:
        job = json.load(f)
    out_dir = job["outputDir"]
    os.makedirs(out_dir, exist_ok=True)
    info: dict[str, Any] = {"blender": bpy.app.version_string, "views": {}, "turntable": None}
    t0 = time.monotonic()

    scene = bpy.context.scene
    for obj in list(bpy.data.objects):  # factory startup's cube, camera, and light
        bpy.data.objects.remove(obj, do_unlink=True)
    timings: dict[str, float] = {}
    root, meshes, norm = import_and_normalize(job["glb"], job.get("upAxis", "auto"))
    info["normalize"] = norm
    timings["import"] = round(time.monotonic() - t0, 2)
    if job.get("joinPerPart"):
        t = time.monotonic()
        meshes, info["joinedParts"] = join_per_part(root, meshes)
        info["meshesAfterJoin"] = len(meshes)
        timings["join"] = round(time.monotonic() - t, 2)
    t = time.monotonic()
    texture_dir = job.get("textureDir") or os.path.join(out_dir, "textures")
    wood, wood_notes = prepare_wood(job.get("textures", {}), texture_dir)
    info["materialKeys"] = {}
    info["materialCounts"], wood_slots = apply_materials(meshes, job["materials"], wood, info["materialKeys"])
    info["wood"] = {
        "textures": sorted(wood),
        "fallbacks": wood_notes,
        "parts": {part_key_of(obj): apply_wood_uvs(obj, slots) for obj, slots in wood_slots.items()},
    }
    timings["materials"] = round(time.monotonic() - t, 2)
    t = time.monotonic()
    backdrop, catcher = build_ground(job["environment"], norm["radius"])
    info["world"] = build_world(job["environment"])
    key_light = build_key_light(job["environment"])
    info["keyLight"] = {"strength": key_light.data.energy, "directions": {}} if key_light is not None else None
    info["viewTransform"] = setup_look(job["look"])
    info["device"] = setup_cycles(job["render"])
    timings["build"] = round(time.monotonic() - t, 2)
    info["sceneTimings"] = timings

    cam_data = bpy.data.cameras.new("RK_Camera")
    cam = bpy.data.objects.new("RK_Camera", cam_data)
    scene.collection.objects.link(cam)
    scene.camera = cam
    info["sceneSeconds"] = round(time.monotonic() - t0, 2)
    mark("scene-ready", info["device"]["device"])

    w, h = int(job["render"]["width"]), int(job["render"]["height"])
    mode = job["environment"].get("background", "sweep")
    set_background(mode, backdrop, catcher)
    info["background"] = {"stills": mode, "shadowCatcher": catcher is not None and not catcher.hide_render}
    dof = job.get("dof")
    focus: dict[str, float] = {}
    if dof:
        focus = view_focus_distances(norm["center"], norm["radius"], job["views"], w, h, dof.get("focusPoint"))
        info["dof"] = {
            "fStop": float(dof["fStop"]),
            "apertureBlades": 0,
            "focusPoint": dof.get("focusPoint"),
            "focusDistances": {k: round(v, 5) for k, v in focus.items()},
        }
    for view in job["views"]:
        path = os.path.join(out_dir, f"{view['id']}.png")
        if os.path.exists(path):
            mark("view-skip", view["id"])
            continue
        if backdrop is not None:
            backdrop.rotation_euler = (0.0, 0.0, math.radians(view["azimuthDeg"]))
        place_camera(cam, norm["center"], norm["radius"], view, w, h)
        aimed = aim_key_light(key_light, job["environment"], float(view["azimuthDeg"]))
        if aimed is not None:
            info["keyLight"]["directions"][view["id"]] = aimed
        set_dof(cam, dof["fStop"] if dof else None, focus.get(view["id"]))
        tmp = path + ".part.png"
        secs = render_to(tmp)
        if mode == "white":
            flatten_on_white(tmp, float(job["environment"].get("shadowOpacity", 1.0)))
        os.replace(tmp, path)
        info["views"][view["id"]] = round(secs, 2)
        mark("view-done", view["id"], f"{secs:.1f}")

    tt = job.get("turntable")
    if tt:
        frames_dir = os.path.join(out_dir, "turntable")
        os.makedirs(frames_dir, exist_ok=True)
        setup_cycles(
            {
                "device": job["render"]["device"],
                "samples": tt["samples"],
                "denoise": tt["denoise"],
                "width": tt["width"],
                "height": tt["height"],
            }
        )
        scene.render.use_persistent_data = True
        tt_mode = tt.get("background", "sweep")
        if mode == "transparent" and tt_mode not in CLEAR_MODES:
            print("renderq: stills are transparent, but the turntable renders on the sweep (an MP4 has no alpha)")
        set_background(tt_mode, backdrop, catcher)
        set_dof(cam, None, None)  # stills only
        view = tt["view"]
        if backdrop is not None:
            backdrop.rotation_euler = (0.0, 0.0, math.radians(view["azimuthDeg"]))
        place_camera(cam, norm["center"], norm["radius"], view, int(tt["width"]), int(tt["height"]))
        aim_key_light(key_light, job["environment"], float(view["azimuthDeg"]))
        frame_secs: list[float] = []
        for i, angle in enumerate(turntable_angles(int(tt["frames"]))):
            path = os.path.join(frames_dir, f"frame_{i:04d}.png")
            if os.path.exists(path):
                continue
            root.rotation_euler = (0.0, 0.0, math.radians(angle))
            tmp = path + ".part.png"
            secs = render_to(tmp)
            if tt_mode == "white":
                flatten_on_white(tmp, float(job["environment"].get("shadowOpacity", 1.0)))
            os.replace(tmp, path)
            frame_secs.append(round(secs, 2))
            mark("frame-done", i, f"{secs:.1f}")
        root.rotation_euler = (0.0, 0.0, 0.0)
        info["turntable"] = {
            "frames": int(tt["frames"]),
            # The model's spin per frame: 0 first, one step short of 360 last, so the MP4 loops.
            "anglesDeg": turntable_angles(int(tt["frames"])),
            "frameSeconds": frame_secs,
            "background": tt_mode,
            "dof": False,
        }

    if job.get("sustain") and job["views"]:
        info["sustain"] = sustain(cam, backdrop, norm, job, out_dir)

    info["peakRssMB"] = peak_rss_mb()
    info["totalSeconds"] = round(time.monotonic() - t0, 2)
    with open(os.path.join(out_dir, "blender_info.json"), "w", encoding="utf-8") as f:
        json.dump(info, f, indent=2)
    mark("all-done")
    return 0


def _args() -> list[str]:
    argv = sys.argv
    return argv[argv.index("--") + 1 :] if "--" in argv else []


if __name__ == "__main__" and bpy is not None:
    args = _args()
    if len(args) != 1:
        print("usage: blender -b --factory-startup --python-exit-code 1 -P render_job.py -- <job.json>")
        sys.exit(2)
    sys.exit(main(args[0]))
