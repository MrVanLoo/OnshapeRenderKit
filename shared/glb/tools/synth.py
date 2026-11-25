#!/usr/bin/env python3
"""Synthetic Onshape-like GLB writer for the S1/S2 tool tests. Not an Onshape export.

Nobody knows yet exactly how Onshape lays out a GLB; that is what spike S1 finds out. This
writer makes files shaped the way the plan expects, so the inspection tools can be tested before
the real exports arrive:

- one node per part, named like Onshape parts ("Part 1", "Bracket <1>"), nested for assemblies
- one primitive per face (``layout="primitives"``), or one child node and mesh per face
  (``layout="meshes"``), each face with its own material
- geometry authored in mm with +Z up, as in docs/fixture-drawings.md, then written in meters
  (``units="m"``, the glTF convention) or millimeters (``units="mm"``), and Z-up or Y-up
- Y-up either baked into the vertices or applied as a -90 degree root rotation about X

Stdlib only. Colors are given as 8-bit sRGB and written as linear ``baseColorFactor`` floats.
Run it directly to write the RK-01 to RK-06 look-alikes into a folder:

    uv run --project render-queue python shared/glb/tools/synth.py /tmp/synth-glb
"""

from __future__ import annotations

import json
import math
import struct
import sys
from collections.abc import Sequence
from dataclasses import dataclass, field
from pathlib import Path

Vec3 = tuple[float, float, float]
Rgb = tuple[int, int, int]

DETAIL_SEGMENTS = {"coarse": 12, "medium": 24, "fine": 48}
"""Longitude segments for spheres and cylinders at each export detail level."""

SYNTH_DEFAULT_RGB: Rgb = (161, 165, 172)
"""Stand-in for Onshape's default part color. Made up: the real value comes from RK-06 and S8."""

RK02_COLORS: dict[str, tuple[Rgb, float]] = {
    "S1": ((250, 250, 248), 1.0),
    "S2": ((6, 6, 8), 1.0),
    "S3": ((128, 128, 128), 1.0),
    "S4": ((200, 60, 60), 1.0),
    "S5": ((201, 60, 60), 1.0),
    "S6": ((40, 90, 200), 1.0),
    "S7": ((60, 160, 90), 0.5),
    "S8": (SYNTH_DEFAULT_RGB, 1.0),
}

RED: Rgb = (168, 34, 41)
BLUE: Rgb = (40, 90, 200)


def srgb8_to_linear(c: int) -> float:
    s = c / 255.0
    return s / 12.92 if s <= 0.04045 else ((s + 0.055) / 1.055) ** 2.4


@dataclass
class Face:
    """One B-rep face: a triangle list in part-local mm, Z up."""

    positions: list[Vec3]
    normals: list[Vec3]
    uvs: list[tuple[float, float]]
    indices: list[int]
    color: Rgb
    alpha: float = 1.0
    linear: Sequence[float] | None = None
    """Exact linear RGB to write instead of converting ``color``, to fake export drift."""
    metallic: float = 0.0
    roughness: float = 0.5


@dataclass
class Part:
    name: str | None
    faces: list[Face] = field(default_factory=list)
    translation: Vec3 = (0.0, 0.0, 0.0)
    rotation_z_deg: float = 0.0
    children: list[Part] = field(default_factory=list)


# --- geometry, all in mm, Z up ---------------------------------------------------------------


def box_faces(size: Vec3, origin: Vec3, color: Rgb, alpha: float = 1.0) -> list[Face]:
    """Six faces of an axis-aligned box from ``origin`` to ``origin + size``. Order: +X -X +Y -Y +Z -Z."""
    x0, y0, z0 = origin
    x1, y1, z1 = x0 + size[0], y0 + size[1], z0 + size[2]
    quads: list[tuple[Vec3, list[Vec3]]] = [
        ((1, 0, 0), [(x1, y0, z0), (x1, y1, z0), (x1, y1, z1), (x1, y0, z1)]),
        ((-1, 0, 0), [(x0, y1, z0), (x0, y0, z0), (x0, y0, z1), (x0, y1, z1)]),
        ((0, 1, 0), [(x1, y1, z0), (x0, y1, z0), (x0, y1, z1), (x1, y1, z1)]),
        ((0, -1, 0), [(x0, y0, z0), (x1, y0, z0), (x1, y0, z1), (x0, y0, z1)]),
        ((0, 0, 1), [(x0, y0, z1), (x1, y0, z1), (x1, y1, z1), (x0, y1, z1)]),
        ((0, 0, -1), [(x0, y1, z0), (x1, y1, z0), (x1, y0, z0), (x0, y0, z0)]),
    ]
    faces = []
    for n, corners in quads:
        faces.append(
            Face(
                positions=list(corners),
                normals=[n] * 4,
                uvs=[(0.0, 0.0), (1.0, 0.0), (1.0, 1.0), (0.0, 1.0)],
                indices=[0, 1, 2, 0, 2, 3],
                color=color,
                alpha=alpha,
            )
        )
    return faces


def sphere_face(center: Vec3, radius: float, segments: int, color: Rgb, alpha: float = 1.0) -> Face:
    """A whole sphere as one face, like Onshape's single spherical B-rep face."""
    rings = max(2, segments // 2)
    pos: list[Vec3] = []
    nrm: list[Vec3] = []
    uvs: list[tuple[float, float]] = []
    for i in range(rings + 1):
        theta = math.pi * i / rings
        for j in range(segments + 1):
            phi = 2 * math.pi * j / segments
            n = (math.sin(theta) * math.cos(phi), math.sin(theta) * math.sin(phi), math.cos(theta))
            nrm.append(n)
            pos.append((center[0] + radius * n[0], center[1] + radius * n[1], center[2] + radius * n[2]))
            uvs.append((j / segments, i / rings))
    idx: list[int] = []
    row = segments + 1
    for i in range(rings):
        for j in range(segments):
            a, b = i * row + j, (i + 1) * row + j
            if i != 0:
                idx += [a, b, a + 1]
            if i != rings - 1:
                idx += [a + 1, b, b + 1]
    return Face(pos, nrm, uvs, idx, color, alpha)


# --- writer -----------------------------------------------------------------------------------


def _zup_to_yup(v: Vec3) -> Vec3:
    """Rotate -90 degrees about X: Z up becomes Y up, +Y (back) becomes -Z."""
    return (v[0], v[2], -v[1])


def _quat_z(deg: float, yup: bool) -> list[float]:
    h = math.radians(deg) / 2
    if yup:  # the same rotation, about the image of +Z, which is +Y
        return [0.0, math.sin(h), 0.0, math.cos(h)]
    return [0.0, 0.0, math.sin(h), math.cos(h)]


class _Builder:
    def __init__(self, scale: float, bake_yup: bool, uvs: bool) -> None:
        self.scale = scale
        self.bake_yup = bake_yup
        self.uvs = uvs
        self.blob = bytearray()
        self.views: list[dict[str, object]] = []
        self.accessors: list[dict[str, object]] = []
        self.materials: list[dict[str, object]] = []
        self.material_keys: dict[tuple[object, ...], int] = {}
        self.meshes: list[dict[str, object]] = []
        self.nodes: list[dict[str, object]] = []

    def _view(self, data: bytes, target: int) -> int:
        while len(self.blob) % 4:
            self.blob.append(0)
        self.views.append({"buffer": 0, "byteOffset": len(self.blob), "byteLength": len(data), "target": target})
        self.blob.extend(data)
        return len(self.views) - 1

    def _vec(self, v: Vec3, scale: float) -> Vec3:
        out = (v[0] * scale, v[1] * scale, v[2] * scale)
        return _zup_to_yup(out) if self.bake_yup else out

    def material(self, face: Face) -> int:
        lin = list(face.linear) if face.linear is not None else [srgb8_to_linear(c) for c in face.color]
        key = (tuple(lin), face.alpha, face.metallic, face.roughness)
        if key not in self.material_keys:
            mat: dict[str, object] = {
                "name": "Appearance {:02X}{:02X}{:02X}".format(*face.color),
                "pbrMetallicRoughness": {
                    "baseColorFactor": [*lin, face.alpha],
                    "metallicFactor": face.metallic,
                    "roughnessFactor": face.roughness,
                },
                "doubleSided": False,
            }
            if face.alpha < 1.0:
                mat["alphaMode"] = "BLEND"
            self.materials.append(mat)
            self.material_keys[key] = len(self.materials) - 1
        return self.material_keys[key]

    def primitive(self, face: Face) -> dict[str, object]:
        pos = [self._vec(p, self.scale) for p in face.positions]
        nrm = [self._vec(n, 1.0) for n in face.normals]
        flat_p = [c for p in pos for c in p]
        lo = [min(p[i] for p in pos) for i in range(3)]
        hi = [max(p[i] for p in pos) for i in range(3)]
        p_acc = self._accessor(struct.pack(f"<{len(flat_p)}f", *flat_p), 34962, 5126, len(pos), "VEC3", lo, hi)
        flat_n = [c for n in nrm for c in n]
        n_acc = self._accessor(struct.pack(f"<{len(flat_n)}f", *flat_n), 34962, 5126, len(nrm), "VEC3")
        attrs: dict[str, int] = {"POSITION": p_acc, "NORMAL": n_acc}
        if self.uvs:
            flat_t = [c for t in face.uvs for c in t]
            attrs["TEXCOORD_0"] = self._accessor(
                struct.pack(f"<{len(flat_t)}f", *flat_t), 34962, 5126, len(face.uvs), "VEC2"
            )
        if len(pos) < 65536:
            idx_bytes, ctype = struct.pack(f"<{len(face.indices)}H", *face.indices), 5123
        else:
            idx_bytes, ctype = struct.pack(f"<{len(face.indices)}I", *face.indices), 5125
        i_acc = self._accessor(idx_bytes, 34963, ctype, len(face.indices), "SCALAR")
        return {"attributes": attrs, "indices": i_acc, "material": self.material(face), "mode": 4}

    def _accessor(
        self,
        data: bytes,
        target: int,
        ctype: int,
        count: int,
        kind: str,
        lo: list[float] | None = None,
        hi: list[float] | None = None,
    ) -> int:
        acc: dict[str, object] = {"bufferView": self._view(data, target), "componentType": ctype, "count": count}
        acc["type"] = kind
        if lo is not None and hi is not None:
            acc["min"], acc["max"] = lo, hi
        self.accessors.append(acc)
        return len(self.accessors) - 1

    def mesh(self, name: str | None, prims: list[dict[str, object]]) -> int:
        m: dict[str, object] = {"primitives": prims}
        if name:
            m["name"] = name
        self.meshes.append(m)
        return len(self.meshes) - 1

    def node(self, part: Part, layout: str, yup: bool) -> int:
        n: dict[str, object] = {}
        if part.name is not None:
            n["name"] = part.name
        if any(part.translation):
            n["translation"] = list(self._vec(part.translation, self.scale))
        if part.rotation_z_deg:
            n["rotation"] = _quat_z(part.rotation_z_deg, yup and self.bake_yup)
        self.nodes.append(n)
        idx = len(self.nodes) - 1
        children: list[int] = []
        if part.faces:
            if layout == "primitives":
                n["mesh"] = self.mesh(part.name, [self.primitive(f) for f in part.faces])
            else:  # one unnamed child node and one mesh per face
                for face in part.faces:
                    self.nodes.append({"mesh": self.mesh(None, [self.primitive(face)])})
                    children.append(len(self.nodes) - 1)
        for child in part.children:
            children.append(self.node(child, layout, yup))
        if children:
            n["children"] = children
        return idx


def build_glb(
    parts: list[Part],
    *,
    up: str = "zup",
    units: str = "m",
    layout: str = "primitives",
    yup_mode: str = "vertices",
    uvs: bool = False,
    root_name: str | None = None,
    generator: str = "shared/glb/tools/synth.py (synthetic, not Onshape)",
) -> bytes:
    """Encode ``parts`` (authored in mm, Z up) as a GLB."""
    if up not in ("zup", "yup") or units not in ("m", "mm") or layout not in ("primitives", "meshes"):
        raise ValueError(f"bad option: up={up} units={units} layout={layout}")
    if yup_mode not in ("vertices", "node"):
        raise ValueError(f"bad yup_mode {yup_mode}")
    scale = 0.001 if units == "m" else 1.0
    b = _Builder(scale, bake_yup=(up == "yup" and yup_mode == "vertices"), uvs=uvs)
    tops = [b.node(p, layout, up == "yup") for p in parts]
    if up == "yup" and yup_mode == "node":
        h = math.sqrt(0.5)
        b.nodes.append({"name": root_name or "Y up", "rotation": [-h, 0.0, 0.0, h], "children": tops})
        tops = [len(b.nodes) - 1]
    elif root_name is not None:
        b.nodes.append({"name": root_name, "children": tops})
        tops = [len(b.nodes) - 1]
    while len(b.blob) % 4:
        b.blob.append(0)
    gltf: dict[str, object] = {
        "asset": {"version": "2.0", "generator": generator},
        "scene": 0,
        "scenes": [{"name": "Scene", "nodes": tops}],
        "nodes": b.nodes,
        "meshes": b.meshes,
        "materials": b.materials,
        "accessors": b.accessors,
        "bufferViews": b.views,
        "buffers": [{"byteLength": len(b.blob)}],
    }
    js = json.dumps(gltf, separators=(",", ":")).encode()
    js += b" " * ((4 - len(js) % 4) % 4)
    total = 12 + 8 + len(js) + 8 + len(b.blob)
    out = struct.pack("<III", 0x46546C67, 2, total)
    out += struct.pack("<II", len(js), 0x4E4F534A) + js
    out += struct.pack("<II", len(b.blob), 0x004E4942) + bytes(b.blob)
    return out


def write_glb(path: Path, parts: list[Part], **opts: object) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(build_glb(parts, **opts))  # type: ignore[arg-type]
    return path


# --- fixture look-alikes (mm, Z up, from docs/fixture-drawings.md) ------------------------------


def rk01(detail: str = "medium") -> list[Part]:
    """L-bracket 60 x 40 x 30, 4 mm wall, as two boxes in one part."""
    del detail  # planar faces tessellate the same at every detail
    faces = box_faces((60, 40, 4), (0, 0, 0), RED) + box_faces((60, 4, 26), (0, 0, 4), RED)
    return [Part("Part 1", faces)]


def rk02(
    detail: str = "medium",
    names: bool = True,
    overrides: dict[str, Rgb] | None = None,
    linear_overrides: dict[str, Sequence[float]] | None = None,
) -> list[Part]:
    """Eight Ø40 spheres at 60 mm pitch along X, resting on Z 0, origin under S1."""
    segs = DETAIL_SEGMENTS[detail]
    parts = []
    for i, (sid, (rgb, alpha)) in enumerate(RK02_COLORS.items()):
        rgb = (overrides or {}).get(sid, rgb)
        face = sphere_face((0, 0, 20), 20, segs, rgb, alpha)
        face.linear = (linear_overrides or {}).get(sid)
        parts.append(Part(sid if names else f"Part {i + 1}", [face], translation=(60.0 * i, 0, 0)))
    return parts


def rk03(detail: str = "medium") -> list[Part]:
    """Cube A with a blue top face, cube B with a red front face, 0.4-alpha plate C."""
    del detail
    a = box_faces((50, 50, 50), (0, 0, 0), RED)
    a[4].color = BLUE  # +Z
    b = box_faces((50, 50, 50), (0, 0, 0), (90, 140, 60))
    b[3].color = RED  # -Y
    c = box_faces((60, 60, 4), (0, 0, 0), (120, 180, 220), alpha=0.4)
    return [
        Part("Part 1", a),
        Part("Part 2", b, translation=(80, 0, 0)),
        Part("Part 3", c, translation=(160, 0, 0)),
    ]


def rk04(detail: str = "medium") -> list[Part]:
    """Pivot arm assembly: nested instance names, a 4x pattern, a sub-assembly at 30 degrees."""
    del detail
    base = Part("Base plate <1>", box_faces((160, 100, 8), (0, 0, 0), (30, 30, 32)))
    standoffs = [
        Part(
            f"Standoff <{i + 1}>",
            box_faces((10, 10, 20), (-5, -5, 0), (200, 160, 60)),
            translation=(20 + 30 * i, 20, 8),
        )
        for i in range(4)
    ]
    pin = Part("Pin <1>", box_faces((8, 8, 30), (-4, -4, 0), (150, 150, 152)), translation=(130, 70, 0))
    arm = Part("Arm <1>", box_faces((120, 20, 6), (-10, -10, 0), RED))
    hub = Part("Hub <1>", box_faces((24, 24, 12), (-12, -12, 6), (182, 186, 191)))
    sub = Part("Arm <1>", children=[arm, hub], translation=(130, 70, 8), rotation_z_deg=30)
    bolt = Part("Socket head cap screw <1>", box_faces((8.5, 8.5, 30), (-4.25, -4.25, -5), (40, 40, 40)))
    bolt.translation = (20, 20, 0)
    return [base, *standoffs, pin, sub, bolt]


def rk06(detail: str = "medium") -> list[Part]:
    """Untagged student model: everything in the (stand-in) default color, one part red."""
    segs = DETAIL_SEGMENTS[detail]
    return [
        Part("Part 1", box_faces((100, 60, 10), (0, 0, 0), SYNTH_DEFAULT_RGB)),
        Part("Part 2", box_faces((20, 20, 40), (0, 0, 10), SYNTH_DEFAULT_RGB), translation=(10, 10, 0)),
        Part("Wheel <1>", [sphere_face((70, 30, 30), 20, segs, SYNTH_DEFAULT_RGB)]),
        Part("Part 3", box_faces((10, 10, 10), (85, 45, 10), RED)),
    ]


FIXTURES = {"RK-01": rk01, "RK-02": rk02, "RK-03": rk03, "RK-04": rk04, "RK-06": rk06}


def write_fixture_set(folder: Path, fixtures: Sequence[str] = ("RK-01", "RK-02", "RK-03", "RK-06")) -> list[Path]:
    """Every detail x up combination per fixture, named like Bill's exports."""
    out = []
    for fx in fixtures:
        for detail in DETAIL_SEGMENTS:
            for up in ("zup", "yup"):
                out.append(write_glb(folder / f"{fx}_{detail}_{up}.glb", FIXTURES[fx](detail), up=up))
    return out


def main(argv: list[str]) -> int:
    if len(argv) != 1:
        print("usage: synth.py OUTPUT_FOLDER", file=sys.stderr)
        return 2
    paths = write_fixture_set(Path(argv[0]), tuple(FIXTURES))
    print(f"wrote {len(paths)} synthetic GLBs to {argv[0]}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
