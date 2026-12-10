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

Stdlib only, except that the palette-based stand-ins import the generated palette from renderq.
Colors are given as 8-bit sRGB and written as ``baseColorFactor`` floats the way the resolver
expects Onshape to write them: linear, or 8-bit / 255 if ``paletteRules.colorEncoding`` says
"srgb-in-linear" (shared/resolver/RESOLVER.md, "Color encoding"; read from the generated library,
"linear" if renderq can't be imported).
Run it directly to write the RK-01 to RK-06 look-alikes into a folder:

    uv run --project render-queue python shared/glb/tools/synth.py /tmp/synth-glb

With ``--standins`` it writes the acceptance-test stand-ins instead (an RK-02 palette sampler,
RK-04 before and after a dimension change, a 300-part RK-05-lite, an untagged RK-06) and a
``standins.json`` manifest. They are SYNTHETIC STAND-INS for Bill's real exports, used by the
booth's acceptance tests until the fixtures exist. That part reads the generated palette, so it
needs the render queue's environment:

    uv run --project render-queue python shared/glb/tools/synth.py --standins /tmp/standins
"""

from __future__ import annotations

import json
import math
import struct
import sys
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

Vec3 = tuple[float, float, float]
Rgb = tuple[int, int, int]

DETAIL_SEGMENTS = {"coarse": 12, "medium": 24, "fine": 48}
"""Longitude segments for spheres and cylinders at each export detail level."""

SYNTH_DEFAULT_RGB: Rgb = (161, 165, 172)
"""Stand-in for Onshape's default part color. Made up: the real value comes from RK-06 and S8."""

RK02_COLORS: dict[str, tuple[Rgb, float]] = {
    "S1": ((255, 250, 248), 1.0),
    "S2": ((6, 6, 8), 1.0),
    "S3": ((128, 128, 128), 1.0),
    "S4": ((200, 60, 60), 1.0),
    "S5": ((201, 60, 60), 1.0),
    "S6": ((32, 82, 192), 1.0),
    "S7": ((60, 160, 90), 0.5),
    "S8": (SYNTH_DEFAULT_RGB, 1.0),
}

RED: Rgb = (168, 34, 41)
BLUE: Rgb = (32, 82, 192)


def srgb8_to_linear(c: int) -> float:
    s = c / 255.0
    return s / 12.92 if s <= 0.04045 else ((s + 0.055) / 1.055) ** 2.4


def library_encoding() -> str:
    """paletteRules.colorEncoding from the generated library, or "linear" without renderq."""
    try:
        return str(_library()["paletteRules"]["colorEncoding"])
    except ImportError:
        return "linear"


def srgb8_to_factor(c: int, encoding: str | None = None) -> float:
    """The baseColorFactor float for 8-bit ``c``: linear, or c / 255 for "srgb-in-linear"."""
    enc = encoding or library_encoding()
    if enc == "linear":
        return srgb8_to_linear(c)
    if enc == "srgb-in-linear":
        return c / 255.0
    raise ValueError(f"bad encoding {enc}")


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
    material_name: str | None = None
    """Material name to write instead of ``Appearance RRGGBB`` (see ``onshape_style``)."""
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
        lin = list(face.linear) if face.linear is not None else [srgb8_to_factor(c) for c in face.color]
        key = (tuple(lin), face.alpha, face.metallic, face.roughness, face.material_name)
        if key not in self.material_keys:
            mat: dict[str, object] = {
                "name": face.material_name or "Appearance {:02X}{:02X}{:02X}".format(*face.color),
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
    """Cube A with a blue top face, cube B with a red front face, 0.4-alpha plate C (Bill's names)."""
    del detail
    a = box_faces((50, 50, 50), (0, 0, 0), RED)
    a[4].color = BLUE  # +Z
    b = box_faces((50, 50, 50), (0, 0, 0), (90, 140, 60))
    b[3].color = RED  # -Y
    c = box_faces((60, 60, 4), (0, 0, 0), (120, 180, 220), alpha=0.4)
    return [
        Part("A", a),
        Part("B", b, translation=(80, 0, 0)),
        Part("C", c, translation=(160, 0, 0)),
    ]


RK04_SCREW = "PH Countersunk flat head screw M5x0.8 x 25"
RK04_SCREW_RGB: Rgb = (154, 165, 175)
"""The Standard Content screw in Bill's RK-04 assembly, and the color Onshape exported it in."""
RK04_ARM_DEG = 50.0
"""Where the arm sits in Bill's assembly: about 50 degrees from +X (the drawing says 30)."""


def _occurrence(name: str, faces: list[Face], translation: Vec3 = (0.0, 0.0, 0.0), rotation_z_deg: float = 0.0) -> Part:
    """An assembly instance as Onshape writes it: an "occurrence of NAME" node, placed, holding a
    mesh node named NAME. Every instance of a part has the same name, with no "<1>" numbering."""
    return Part(
        f"occurrence of {name}", children=[Part(name, faces)], translation=translation, rotation_z_deg=rotation_z_deg
    )


def rk04(detail: str = "medium", arm_length: float = 120.0) -> list[Part]:
    """Pivot arm assembly as Bill built and exported it (docs/fixture-drawings.md, "RK-04 as built").

    One root node, "RK-04 Assembly", over a flat list of occurrences (no Arm sub-assembly), in the
    real export's order. The four standoffs are all named "Standoff". The arm and hub are turned
    RK04_ARM_DEG about the pin, and the Standard Content countersunk screw's head sits 5.2 mm below
    the base. ``arm_length`` (mm) is the arm's length; change it to fake a re-export after a
    dimension change (see :func:`rk04_resized`)."""
    del detail

    def standoff(x: float) -> Part:
        return _occurrence("Standoff", box_faces((10, 10, 20), (-5, -5, 0), (200, 160, 60)), (x, 20, 8))

    return [
        Part(
            "RK-04 Assembly",
            children=[
                _occurrence(RK04_SCREW, box_faces((10, 10, 25), (-5, -5, -5.2), RK04_SCREW_RGB), (20, 20, 0)),
                standoff(50),
                standoff(20),
                _occurrence("Arm", box_faces((arm_length, 20, 6), (-10, -10, 0), RED), (130, 70, 8), RK04_ARM_DEG),
                _occurrence("Pin", box_faces((8, 8, 30), (-4, -4, 0), (150, 150, 152)), (130, 70, 0)),
                standoff(110),
                standoff(80),
                _occurrence("Hub", box_faces((24, 24, 12), (-12, -12, 6), (182, 186, 191)), (130, 70, 8), RK04_ARM_DEG),
                _occurrence("Base plate", box_faces((160, 100, 8), (0, 0, 0), (30, 30, 32))),
            ],
        )
    ]


def rk06(detail: str = "medium") -> list[Part]:
    """Untagged student model: everything in the (stand-in) default color, one part red."""
    segs = DETAIL_SEGMENTS[detail]
    return [
        Part("Part 1", box_faces((100, 60, 10), (0, 0, 0), SYNTH_DEFAULT_RGB)),
        Part("Part 2", box_faces((20, 20, 40), (0, 0, 10), SYNTH_DEFAULT_RGB), translation=(10, 10, 0)),
        Part("Wheel <1>", [sphere_face((70, 30, 30), 20, segs, SYNTH_DEFAULT_RGB)]),
        Part("Part 3", box_faces((10, 10, 10), (85, 45, 10), RED)),
    ]


def onshape_material_name(floats: Sequence[float]) -> str:
    """Onshape names a GLB material after its color, as underscore-joined six-decimal floats."""
    return "_".join(f"{x:.6f}" for x in floats)


def onshape_style(faces: list[Face], encoding: str = "srgb-in-linear") -> list[Face]:
    """Write ``faces`` the way the IKEA Skadis export looked (docs/spikes/S1.md): the material is
    named after its color as five floats, and baseColorFactor holds the same three numbers.

    ``encoding="srgb-in-linear"`` writes 8-bit sRGB / 255 into baseColorFactor (Onshape skipping
    the linear conversion); ``"linear"`` writes proper linear floats. Either way the name carries
    exactly what baseColorFactor carries, rounded to six decimals, plus two zeros.
    """
    for f in faces:
        if encoding == "srgb-in-linear":
            lin = [round(c / 255.0, 6) for c in f.color]
        elif encoding == "linear":
            lin = [round(srgb8_to_linear(c), 6) for c in f.color]
        else:
            raise ValueError(f"bad encoding {encoding}")
        f.linear = lin
        f.material_name = onshape_material_name([*lin, 0.0, 0.0])
    return faces


SKADIS_RGB: Rgb = (240, 223, 173)
"""The IKEA Skadis board's color, if Onshape writes 8-bit sRGB / 255 (docs/spikes/S1.md)."""


def skadis(encoding: str = "srgb-in-linear") -> list[Part]:
    """A Skadis-like board: one part, 362 x 5 x 562 mm standing on the Front plane, Onshape-style
    material. Not the real export (that file is never committed)."""
    return [Part("Ikea Skadis Board", onshape_style(box_faces((361.95, 5, 561.975), (0, -5, 0), SKADIS_RGB), encoding))]


FIXTURES = {"RK-01": rk01, "RK-02": rk02, "RK-03": rk03, "RK-04": rk04, "RK-06": rk06}


def write_fixture_set(folder: Path, fixtures: Sequence[str] = ("RK-01", "RK-02", "RK-03", "RK-06")) -> list[Path]:
    """Every detail x up combination per fixture, named like Bill's exports."""
    out = []
    for fx in fixtures:
        for detail in DETAIL_SEGMENTS:
            for up in ("zup", "yup"):
                out.append(write_glb(folder / f"{fx}_{detail}_{up}.glb", FIXTURES[fx](detail), up=up))
    return out


# --- acceptance-test stand-ins ------------------------------------------------------------------
#
# SYNTHETIC STAND-INS. Replace them with Bill's real Onshape exports (docs/plan.md, "Fixtures")
# once those exist. The booth's acceptance tests (booth/e2e/acceptance.spec.ts) use them: an RK-02
# palette sampler, RK-04 before and after a dimension change, an untagged RK-06, and a 300-part
# RK-05-lite. None is an Onshape export, and none is committed as a binary: they are written at
# test time with write_standin_set() or `synth.py --standins FOLDER`. The palette-based builders
# need the render queue's environment (`uv run --project render-queue`) for the generated palette.

STANDIN_GENERATOR = "shared/glb/tools/synth.py (SYNTHETIC STAND-IN, not an Onshape export)"

RK04_RESIZED_ARM_LENGTH = 150.0
"""The arm's length (mm) in the stand-in "re-export after a dimension change" (rk04 uses 120)."""

RK06_UNTAGGED_COLORS: dict[str, tuple[Rgb, float]] = {
    "Part 1": (SYNTH_DEFAULT_RGB, 1.0),
    "Part 2": (SYNTH_DEFAULT_RGB, 1.0),
    "Wheel <1>": (SYNTH_DEFAULT_RGB, 1.0),
    "Bumper": ((123, 45, 67), 1.0),
    "Logo plate": ((200, 160, 60), 1.0),
    "Cover": ((120, 180, 220), 0.4),
}
"""The stand-in default gray plus student-picked appearances, all made up. None is within the
match tolerance of a palette color (test_synth_standins.py checks), so every part falls back."""

VENDORISH_RGB: dict[str, Rgb] = {
    "channel": (205, 207, 210),
    "hub": (236, 179, 21),
    "motor": (24, 24, 26),
    "servo": (33, 81, 160),
    "wheel": (60, 62, 64),
    "screw": (95, 97, 101),
    "standoff": (176, 180, 186),
    "control_hub": (230, 105, 25),
}
"""goBILDA- and REV-ish colors picked by eye, not vendor data. The real RK-05 decides the list
(knownCotsColors in shared/materials/materials.json stays empty until then)."""


def cylinder_faces(base: Vec3, radius: float, height: float, segments: int, color: Rgb) -> list[Face]:
    """A Z-axis cylinder standing on ``base`` as three B-rep faces: side, top cap, bottom cap."""
    cx, cy, cz = base
    ring = [(math.cos(2 * math.pi * j / segments), math.sin(2 * math.pi * j / segments)) for j in range(segments)]
    pos: list[Vec3] = []
    nrm: list[Vec3] = []
    uvs: list[tuple[float, float]] = []
    for j, (c, s) in enumerate([*ring, ring[0]]):
        for k, z in enumerate((0.0, height)):
            pos.append((cx + radius * c, cy + radius * s, cz + z))
            nrm.append((c, s, 0.0))
            uvs.append((j / segments, float(k)))
    idx: list[int] = []
    for j in range(segments):
        a = 2 * j
        idx += [a, a + 2, a + 3, a, a + 3, a + 1]
    faces = [Face(pos, nrm, uvs, idx, color)]
    for z, nz in ((height, 1.0), (0.0, -1.0)):
        cap: list[Vec3] = [(cx + radius * c, cy + radius * s, cz + z) for c, s in ring]
        tri: list[int] = []
        for j in range(1, segments - 1):
            tri += [0, j, j + 1] if nz > 0 else [0, j + 1, j]
        cap_uvs = [(0.5 + c / 2, 0.5 + s / 2) for c, s in ring]
        faces.append(Face(cap, [(0.0, 0.0, nz)] * segments, cap_uvs, tri, color))
    return faces


def _library() -> dict[str, Any]:
    """The generated material library, from the render queue's environment."""
    from renderq.generated.materials import LIBRARY

    return dict(LIBRARY)


def rk02_palette_sampler(detail: str = "coarse", drift: int = 1, columns: int = 10) -> list[Part]:
    """STAND-IN for RK-02's full sampler: one Ø40 sphere per palette color, named by palette key.

    Swatches sit on a 60 mm grid. Every other swatch is written ``drift`` units off its palette
    color on one channel, like export rounding, which the resolver's match tolerance must absorb.
    Transmissive families (acrylic, polycarbonate) get alpha 0.5, as a transparent Onshape
    appearance would."""
    lib = _library()
    if drift > lib["paletteRules"]["matchTolerance"]:
        raise ValueError(f"drift {drift} is outside the match tolerance")
    clear = {f["id"] for f in lib["families"] if f["pbr"].get("transmission", 0) > 0}
    segs = DETAIL_SEGMENTS[detail]
    parts = []
    for i, entry in enumerate(lib["palette"]):
        rgb = [int(c) for c in entry["rgb"]]
        if drift and i % 2:
            ch = (i // 2) % 3
            rgb[ch] += drift if rgb[ch] + drift <= 255 else -drift
        alpha = 0.5 if entry["family"] in clear else 1.0
        face = sphere_face((0, 0, 20), 20, segs, (rgb[0], rgb[1], rgb[2]), alpha)
        x, y = 60.0 * (i % columns), 60.0 * (i // columns)
        parts.append(Part(str(entry["key"]), [face], translation=(x, y, 0)))
    return parts


def rk04_resized(detail: str = "medium") -> list[Part]:
    """STAND-IN for RK-04 re-exported after a dimension change: same part names, a longer arm."""
    return rk04(detail, arm_length=RK04_RESIZED_ARM_LENGTH)


def rk06_untagged(detail: str = "medium") -> list[Part]:
    """STAND-IN for RK-06: a student-style model in default and hand-picked colors, none a palette color."""
    segs = DETAIL_SEGMENTS[detail]
    c = RK06_UNTAGGED_COLORS
    return [
        Part("Part 1", box_faces((100, 60, 10), (0, 0, 0), *c["Part 1"])),
        Part("Part 2", box_faces((20, 20, 40), (0, 0, 10), *c["Part 2"]), translation=(10, 10, 0)),
        Part("Wheel <1>", [sphere_face((70, 30, 30), 20, segs, *c["Wheel <1>"])]),
        Part("Bumper", box_faces((100, 6, 14), (0, -6, 0), *c["Bumper"])),
        Part("Logo plate", box_faces((30, 2, 20), (35, 60, 10), *c["Logo plate"])),
        Part("Cover", box_faces((40, 30, 3), (5, 20, 50), *c["Cover"])),
    ]


def rk05_lite(detail: str = "coarse", count: int = 300) -> list[Part]:
    """STAND-IN for RK-05, scaled down: ``count`` parts of an FTC-style drivetrain in vendor-ish colors.

    A channel frame, four wheels with motors and hubs, two servos, a control hub, then standoffs
    and screws up to ``count``. A few hundred triangles per part at most. S8 and S9 numbers still
    need the real 300+ part RK-05 (and spikes/s9/robotgen.py is the heavier synthetic robot)."""
    if count < 20:
        raise ValueError("rk05_lite needs at least 20 parts")
    segs = DETAIL_SEGMENTS[detail]
    v = VENDORISH_RGB
    frame = [((432, 48, 48), (0, 0, 0)), ((432, 48, 48), (0, 288, 0)), ((48, 240, 48), (0, 48, 0))]
    frame.append(((48, 240, 48), (384, 48, 0)))
    parts = [Part(f"1120 U-Channel <{i + 1}>", box_faces(size, o, v["channel"])) for i, (size, o) in enumerate(frame)]
    for i, (x, y) in enumerate([(48.0, -30.0), (384.0, -30.0), (48.0, 366.0), (384.0, 366.0)]):
        inward = 60.0 if y < 0 else -60.0
        parts += [
            Part(f"96mm Mecanum Wheel <{i + 1}>", cylinder_faces((0, 0, 0), 48, 38, segs * 2, v["wheel"]), (x, y, 0)),
            Part(
                f"Yellow Jacket Motor <{i + 1}>",
                cylinder_faces((0, 0, 0), 18, 110, segs, v["motor"]),
                (x, y + inward, 10),
            ),
            Part(f"Hub <{i + 1}>", cylinder_faces((0, 0, 0), 16, 12, segs, v["hub"]), (x, y, 38)),
        ]
    for i in range(2):
        parts.append(
            Part(f"Torque Servo <{i + 1}>", box_faces((40, 20, 38), (0, 0, 0), v["servo"]), (150 + 100 * i, 150, 48))
        )
    parts.append(Part("Control Hub <1>", box_faces((143, 103, 23), (0, 0, 0), v["control_hub"]), (144, 60, 48)))
    standoffs = screws = 0
    while len(parts) < count:
        k = len(parts)
        at = (12.0 + (k * 37) % 408, 12.0 + (k * 53) % 312, 48.0)
        if k % 5 == 0:
            standoffs += 1
            faces = cylinder_faces((0, 0, 0), 4, 32, 6, v["standoff"])
            parts.append(Part(f"Standoff M4 x 32 <{standoffs}>", faces, at))
        else:
            screws += 1
            faces = cylinder_faces((0, 0, 0), 3.5, 4, segs, v["screw"])
            parts.append(Part(f"Socket head cap screw M4 x 8 <{screws}>", faces, at))
    return parts[:count]


STANDINS: dict[str, tuple[str, Callable[[], list[Part]]]] = {
    "RK-02-standin": ("RK-02 full sampler: one swatch per palette color", rk02_palette_sampler),
    "RK-04-standin": ("RK-04 pivot arm assembly as built, arm 120 mm at 50 degrees", rk04),
    "RK-04-standin-resized": ("RK-04 re-exported after a dimension change: arm 150 mm", rk04_resized),
    "RK-05-lite-standin": ("RK-05 scaled down to 300 parts in vendor-ish colors", rk05_lite),
    "RK-06-standin": ("RK-06 untagged student model, no palette colors", rk06_untagged),
}
"""Stand-in name -> (what it stands in for, builder). SYNTHETIC: replace with Bill's exports."""


def part_records(parts: list[Part]) -> list[dict[str, Any]]:
    """Mesh-bearing parts in scene order, as the booth lists them: name, colors, alpha, triangles."""
    out: list[dict[str, Any]] = []

    def walk(p: Part) -> None:
        if p.faces:
            out.append(
                {
                    "name": p.name or "",
                    "colors": sorted({"#{:02x}{:02x}{:02x}".format(*f.color) for f in p.faces}),
                    "alpha": min(f.alpha for f in p.faces),
                    "triangles": sum(len(f.indices) // 3 for f in p.faces),
                }
            )
        for c in p.children:
            walk(c)

    for p in parts:
        walk(p)
    return out


def write_standin_set(folder: Path, *, up: str = "zup") -> dict[str, Path]:
    """Write every stand-in GLB and ``standins.json``, the manifest the acceptance tests read.

    Z up by default, as Onshape writes a GLB with "Export models oriented Y axis up" off (S1) and
    the normalizer's provisional auto rule reads it. The manifest
    lists each file's parts (name, colors, alpha, triangles) and, for RK-02, each swatch's palette
    entry. Returns stand-in name -> path, plus "manifest"."""
    folder.mkdir(parents=True, exist_ok=True)
    palette = {str(e["key"]): e for e in _library()["palette"]}
    files: dict[str, Any] = {}
    paths: dict[str, Path] = {}
    for name, (desc, builder) in STANDINS.items():
        parts = builder()
        paths[name] = write_glb(folder / f"{name}.glb", parts, up=up, generator=STANDIN_GENERATOR)
        records = part_records(parts)
        if name == "RK-02-standin":
            for r in records:
                e = palette[r["name"]]
                r["palette"] = {k: e[k] for k in ("key", "family", "tint", "level")}
        files[name] = {
            "file": paths[name].name,
            "standsInFor": desc,
            "triangles": sum(r["triangles"] for r in records),
            "parts": records,
        }
    manifest = {
        "synthetic": True,
        "note": "SYNTHETIC STAND-INS written by shared/glb/tools/synth.py. Replace with Bill's real Onshape exports.",
        "generator": STANDIN_GENERATOR,
        "up": up,
        "files": files,
    }
    paths["manifest"] = folder / "standins.json"
    paths["manifest"].write_text(json.dumps(manifest, indent=2) + "\n")
    return paths


def main(argv: list[str]) -> int:
    if len(argv) == 2 and argv[0] == "--standins":
        paths = write_standin_set(Path(argv[1]))
        print(f"wrote {len(paths) - 1} SYNTHETIC stand-in GLBs and standins.json to {argv[1]}")
        return 0
    if len(argv) != 1 or argv[0].startswith("-"):
        print("usage: synth.py OUTPUT_FOLDER | synth.py --standins OUTPUT_FOLDER", file=sys.stderr)
        return 2
    paths = write_fixture_set(Path(argv[0]), tuple(FIXTURES))
    print(f"wrote {len(paths)} synthetic GLBs to {argv[0]}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
