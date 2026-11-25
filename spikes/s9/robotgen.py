"""Synthetic FTC-robot-like GLB for spike S9: a stand-in for RK-05 until Bill builds it.

Not an Onshape export. Each part is a glTF node holding one child mesh node per "face" (box sides,
cylinder caps, bands of a cylinder's side), the way Onshape GLBs split parts into per-face meshes.
Parts get palette colors (metals, plastics, rubber, and a few Light parts) so the queue's resolver
matches every color with no fallback. Triangles are spread over the parts by a weight per part type,
so wheels and gears are dense and screws are light.

Pure Python and stdlib only (plus the generated palette), deterministic for a given seed.
"""

from __future__ import annotations

import json
import math
import random
import struct
from array import array
from dataclasses import dataclass, field
from pathlib import Path

from renderq.generated.materials import LIBRARY

GENERATOR = "spikes/s9/robotgen.py (synthetic FTC-robot stand-in, not an Onshape export)"
INCH = 0.0254


@dataclass(frozen=True)
class PartType:
    kind: str
    shape: str  # "box" or "cyl"
    share: float  # fraction of the non-Light parts
    weight: float  # triangle weight per part
    size: tuple[float, float, float]  # box: x, y, z; cyl: radius, length, 0 (meters)
    colors: tuple[str, ...]  # palette keys


# Rough FTC parts mix: lots of screws and standoffs, a few dense wheels and gears.
PART_TYPES: tuple[PartType, ...] = (
    PartType("rail", "box", 0.06, 6.0, (0.384, 0.024, 0.048), ("al_anodized.black", "al_machined.natural")),
    PartType("plate", "box", 0.03, 6.0, (0.30, 0.004, 0.20), ("al_anodized.red", "polycarb.clear", "al_anodized.blue")),
    PartType("bracket", "box", 0.12, 3.0, (0.048, 0.024, 0.032), ("al_anodized.black", "metal_painted.black")),
    PartType("wheel", "cyl", 0.012, 40.0, (0.052, 0.050, 0.0), ("rubber.black", "tpu_printed.black")),
    PartType("motor", "cyl", 0.025, 10.0, (0.018, 0.10, 0.0), ("metal_painted.black",)),
    PartType("gear", "cyl", 0.05, 18.0, (0.030, 0.008, 0.0), ("steel.natural", "brass.natural")),
    PartType("servo", "box", 0.03, 4.0, (0.040, 0.038, 0.020), ("plastic_matte.black",)),
    PartType("hub", "box", 0.01, 6.0, (0.143, 0.024, 0.103), ("plastic_gloss.black", "plastic_gloss.yellow")),
    PartType("printed", "box", 0.05, 5.0, (0.060, 0.030, 0.040), ("petg_printed.orange", "petg_printed.blue")),
    PartType("standoff", "cyl", 0.15, 1.2, (0.005, 0.040, 0.0), ("al_anodized.blue", "stainless.natural")),
    PartType("screw", "cyl", 0.443, 0.6, (0.0024, 0.010, 0.0), ("steel.natural", "stainless.natural")),
)
LIGHT_TYPE = PartType("led", "box", 0.0, 0.5, (0.006, 0.006, 0.004), ())
LIGHT_KEYS = tuple(
    p["key"]
    for level in ("high", "medium", "low")
    for p in LIBRARY["palette"]
    if p["family"] == "light" and p["level"] == level
)


@dataclass
class Part:
    name: str
    kind: str
    shape: str
    size: tuple[float, float, float]
    color: str
    tris_target: int
    translation: tuple[float, float, float]
    rotation: tuple[float, float, float, float] = (0.0, 0.0, 0.0, 1.0)
    faces: list[tuple[array[float], array[float], array[int]]] = field(default_factory=list)  # (pos, nrm, idx)

    @property
    def triangles(self) -> int:
        return sum(len(f[2]) // 3 for f in self.faces)


@dataclass
class RobotStats:
    parts: int
    light_parts: int
    meshes: int
    triangles: int
    vertices: int
    bytes: int
    kinds: dict[str, int]


def palette_rgb(key: str) -> tuple[int, int, int]:
    entry = next(p for p in LIBRARY["palette"] if p["key"] == key)
    r, g, b = entry["rgb"]
    return (int(r), int(g), int(b))


def srgb8_to_linear(c: int) -> float:
    s = c / 255.0
    return s / 12.92 if s <= 0.04045 else ((s + 0.055) / 1.055) ** 2.4


def allocate_counts(total: int, shares: list[float]) -> list[int]:
    """Split `total` by `shares` with the largest-remainder method; every type gets one if it can."""
    if total <= 0:
        return [0] * len(shares)
    s = sum(shares)
    raw = [total * x / s for x in shares]
    counts = [int(math.floor(r)) for r in raw]
    if total >= len(shares):
        counts = [max(1, c) for c in counts]
    while sum(counts) > total:  # the max(1, ...) floor can overshoot; take from the biggest
        i = max(range(len(counts)), key=lambda k: counts[k])
        counts[i] -= 1
    order = sorted(range(len(shares)), key=lambda k: raw[k] - math.floor(raw[k]), reverse=True)
    i = 0
    while sum(counts) < total:
        counts[order[i % len(order)]] += 1
        i += 1
    return counts


# -- tessellation ----------------------------------------------------------------------------


def _grid_face(
    origin: tuple[float, float, float],
    u: tuple[float, float, float],
    v: tuple[float, float, float],
    normal: tuple[float, float, float],
    n: int,
) -> tuple[array[float], array[float], array[int]]:
    pos, nrm, idx = array("f"), array("f"), array("I")
    for j in range(n + 1):
        for i in range(n + 1):
            a, b = i / n, j / n
            pos.extend(origin[k] + a * u[k] + b * v[k] for k in range(3))
            nrm.extend(normal)
    row = n + 1
    for j in range(n):
        for i in range(n):
            p = j * row + i
            idx.extend((p, p + 1, p + row + 1, p, p + row + 1, p + row))
    return pos, nrm, idx


def box_faces(size: tuple[float, float, float], tris: int) -> list[tuple[array[float], array[float], array[int]]]:
    """Six per-face meshes, each an n x n quad grid (2 n^2 triangles per face)."""
    n = max(1, round(math.sqrt(max(12, tris) / 12.0)))
    hx, hy, hz = (s / 2.0 for s in size)
    sx, sy, sz = size
    return [
        _grid_face((hx, -hy, -hz), (0, sy, 0), (0, 0, sz), (1, 0, 0), n),
        _grid_face((-hx, -hy, -hz), (0, 0, sz), (0, sy, 0), (-1, 0, 0), n),
        _grid_face((-hx, hy, -hz), (0, 0, sz), (sx, 0, 0), (0, 1, 0), n),
        _grid_face((-hx, -hy, -hz), (sx, 0, 0), (0, 0, sz), (0, -1, 0), n),
        _grid_face((-hx, -hy, hz), (sx, 0, 0), (0, sy, 0), (0, 0, 1), n),
        _grid_face((-hx, -hy, -hz), (0, sy, 0), (sx, 0, 0), (0, 0, -1), n),
    ]


def cylinder_segments(tris: int) -> tuple[int, int]:
    """(segments around, rings along) so 2 caps (2s) plus the side (2 s r) is close to `tris`."""
    s = max(8, round(math.sqrt(max(tris, 32) / 2.0)))
    r = max(1, round((tris - 2 * s) / (2 * s)))
    return s, r


def cyl_faces(radius: float, length: float, tris: int) -> list[tuple[array[float], array[float], array[int]]]:
    """A cylinder along local Y: two cap fans plus the side split into up to four bands."""
    s, r = cylinder_segments(tris)
    hl = length / 2.0
    faces: list[tuple[array[float], array[float], array[int]]] = []
    angles = [2.0 * math.pi * k / s for k in range(s)]
    for y, ny in ((hl, 1.0), (-hl, -1.0)):
        pos, nrm, idx = array("f", (0.0, y, 0.0)), array("f", (0.0, ny, 0.0)), array("I")
        for a in angles:
            pos.extend((radius * math.cos(a), y, radius * math.sin(a)))
            nrm.extend((0.0, ny, 0.0))
        for k in range(s):
            k1, k2 = 1 + k, 1 + (k + 1) % s
            idx.extend((0, k2, k1) if ny > 0 else (0, k1, k2))
        faces.append((pos, nrm, idx))
    bands = min(4, r)
    rings_per = [r // bands + (1 if b < r % bands else 0) for b in range(bands)]
    y0 = -hl
    for rings in rings_per:
        y1 = y0 + length * rings / r
        pos, nrm, idx = array("f"), array("f"), array("I")
        for j in range(rings + 1):
            y = y0 + (y1 - y0) * j / rings
            for a in angles:
                c, sn = math.cos(a), math.sin(a)
                pos.extend((radius * c, y, radius * sn))
                nrm.extend((c, 0.0, sn))
        for j in range(rings):
            for k in range(s):
                a0, a1 = j * s + k, j * s + (k + 1) % s
                b0, b1 = a0 + s, a1 + s
                idx.extend((a0, b0, b1, a0, b1, a1))
        faces.append((pos, nrm, idx))
        y0 = y1
    return faces


# -- layout ----------------------------------------------------------------------------------

_ROT_X_TO_Y = (0.0, 0.0, math.sin(math.pi / 4), math.cos(math.pi / 4))  # 90 deg about Z: Y axis to X
_ROT_Y_TO_Z = (math.sin(math.pi / 4), 0.0, 0.0, math.cos(math.pi / 4))  # 90 deg about X


def _place(kind: str, i: int, count: int, rng: random.Random) -> tuple[tuple[float, float, float], tuple[float, ...]]:
    """Roughly where an FTC robot keeps each kind of part, in glTF coordinates (Y up, meters).

    The robot fits in an 18-inch cube with its floor at y = 0.
    """
    half = 9 * INCH
    ident = (0.0, 0.0, 0.0, 1.0)
    if kind == "wheel":
        corners = [(-1, -1), (1, -1), (-1, 1), (1, 1)]
        cx, cz = corners[i % 4]
        return (cx * (half - 0.03), 0.052, cz * (half - 0.06)), _ROT_X_TO_Y
    if kind == "rail":
        level = (i // 4) % 3
        side = i % 4
        y = 0.07 + 0.12 * level
        if side < 2:
            return ((-1 if side == 0 else 1) * (half - 0.06), y, 0.0), _ROT_X_TO_Y
        return (0.0, y, (-1 if side == 2 else 1) * (half - 0.06)), ident
    if kind == "plate":
        return (0.0, 0.05 + 0.14 * (i % 3), rng.uniform(-0.05, 0.05)), ident
    if kind == "motor":
        return (rng.uniform(-half, half) * 0.7, rng.uniform(0.05, 0.35), rng.uniform(-half, half) * 0.7), _ROT_X_TO_Y
    if kind == "hub":
        return (0.0, 0.12 + 0.05 * i, -0.08), ident
    if kind in ("gear", "standoff"):
        rot = _ROT_X_TO_Y if kind == "gear" else ident
        return (rng.uniform(-half, half) * 0.85, rng.uniform(0.02, 0.42), rng.uniform(-half, half) * 0.85), rot
    if kind == "screw":
        rot = rng.choice((ident, _ROT_X_TO_Y, _ROT_Y_TO_Z))
        return (rng.uniform(-half, half), rng.uniform(0.01, 0.44), rng.uniform(-half, half)), rot
    if kind == "led":
        return (rng.uniform(-half, half) * 0.6, rng.uniform(0.15, 0.40), rng.uniform(-half, half) * 0.6), ident
    return (rng.uniform(-half, half) * 0.8, rng.uniform(0.04, 0.42), rng.uniform(-half, half) * 0.8), ident


def plan_parts(parts: int = 350, triangles: int = 1_000_000, lights: int = 3, seed: int = 5) -> list[Part]:
    """The part list with names, colors, placements, and triangle targets (no geometry yet)."""
    if parts < 1:
        raise ValueError("parts must be at least 1")
    lights = max(0, min(lights, parts))
    rng = random.Random(seed)
    counts = allocate_counts(parts - lights, [t.share for t in PART_TYPES])
    typed: list[PartType] = [t for t, c in zip(PART_TYPES, counts, strict=True) for _ in range(c)]
    typed += [LIGHT_TYPE] * lights
    total_w = sum(t.weight for t in typed)
    out: list[Part] = []
    per_kind: dict[str, int] = {}
    for t in typed:
        n = per_kind.get(t.kind, 0)
        per_kind[t.kind] = n + 1
        if t.kind == "led":
            color = LIGHT_KEYS[n % len(LIGHT_KEYS)]
        else:
            color = t.colors[n % len(t.colors)]
        jitter = 1.0 if t.kind in ("rail", "plate", "wheel", "hub") else rng.uniform(0.8, 1.2)
        size = (t.size[0] * jitter, t.size[1] * jitter, t.size[2] * jitter)
        translation, rotation = _place(t.kind, n, per_kind[t.kind], rng)
        out.append(
            Part(
                name=f"{t.kind.capitalize()} <{n + 1}>",
                kind=t.kind,
                shape=t.shape,
                size=size,
                color=color,
                tris_target=max(12, round(triangles * t.weight / total_w)),
                translation=translation,
                rotation=(rotation[0], rotation[1], rotation[2], rotation[3]),
            )
        )
    return out


def tessellate(part: Part) -> Part:
    if part.shape == "box":
        part.faces = box_faces(part.size, part.tris_target)
    else:
        part.faces = cyl_faces(part.size[0], part.size[1], part.tris_target)
    return part


# -- GLB writer ------------------------------------------------------------------------------


def _bounds(pos: array[float]) -> tuple[list[float], list[float]]:
    xs, ys, zs = pos[0::3], pos[1::3], pos[2::3]
    return [min(xs), min(ys), min(zs)], [max(xs), max(ys), max(zs)]


def build_glb(parts: list[Part]) -> tuple[bytes, RobotStats]:
    palette_keys = sorted({p.color for p in parts})
    mat_index = {k: i for i, k in enumerate(palette_keys)}
    materials = []
    for k in palette_keys:
        rgb = [srgb8_to_linear(c) for c in palette_rgb(k)]
        materials.append(
            {
                "name": k,
                "pbrMetallicRoughness": {"baseColorFactor": [*rgb, 1.0], "metallicFactor": 0.0, "roughnessFactor": 0.5},
            }
        )
    nodes: list[dict[str, object]] = [{"name": "FTC Robot (synthetic)", "children": []}]
    meshes: list[dict[str, object]] = []
    accessors: list[dict[str, object]] = []
    views: list[dict[str, object]] = []
    blob = bytearray()
    vertices = triangles = 0

    def add_view(data: bytes, target: int) -> int:
        while len(blob) % 4:
            blob.append(0)
        views.append({"buffer": 0, "byteOffset": len(blob), "byteLength": len(data), "target": target})
        blob.extend(data)
        return len(views) - 1

    root_children: list[int] = nodes[0]["children"]  # type: ignore[assignment]
    for part in parts:
        part_node: dict[str, object] = {
            "name": part.name,
            "translation": list(part.translation),
            "rotation": list(part.rotation),
            "children": [],
        }
        nodes.append(part_node)
        root_children.append(len(nodes) - 1)
        children: list[int] = part_node["children"]  # type: ignore[assignment]
        for f, (pos, nrm, idx) in enumerate(part.faces):
            lo, hi = _bounds(pos)
            nv = len(pos) // 3
            accessors.append(
                {
                    "bufferView": add_view(pos.tobytes(), 34962),
                    "componentType": 5126,
                    "count": nv,
                    "type": "VEC3",
                    "min": lo,
                    "max": hi,
                }
            )
            accessors.append(
                {"bufferView": add_view(nrm.tobytes(), 34962), "componentType": 5126, "count": nv, "type": "VEC3"}
            )
            accessors.append(
                {
                    "bufferView": add_view(idx.tobytes(), 34963),
                    "componentType": 5125,
                    "count": len(idx),
                    "type": "SCALAR",
                }
            )
            a = len(accessors)
            prim = {
                "attributes": {"POSITION": a - 3, "NORMAL": a - 2},
                "indices": a - 1,
                "material": mat_index[part.color],
            }
            meshes.append({"name": f"{part.name} face {f}", "primitives": [prim]})
            nodes.append({"name": f"{part.name} face {f}", "mesh": len(meshes) - 1})
            children.append(len(nodes) - 1)
            vertices += nv
            triangles += len(idx) // 3

    while len(blob) % 4:
        blob.append(0)
    gltf = {
        "asset": {"version": "2.0", "generator": GENERATOR},
        "scene": 0,
        "scenes": [{"nodes": [0]}],
        "nodes": nodes,
        "meshes": meshes,
        "materials": materials,
        "accessors": accessors,
        "bufferViews": views,
        "buffers": [{"byteLength": len(blob)}],
    }
    js = json.dumps(gltf, separators=(",", ":")).encode()
    js += b" " * ((4 - len(js) % 4) % 4)
    total = 12 + 8 + len(js) + 8 + len(blob)
    out = struct.pack("<III", 0x46546C67, 2, total)
    out += struct.pack("<II", len(js), 0x4E4F534A) + js
    out += struct.pack("<II", len(blob), 0x004E4942) + bytes(blob)
    kinds: dict[str, int] = {}
    for p in parts:
        kinds[p.kind] = kinds.get(p.kind, 0) + 1
    stats = RobotStats(
        parts=len(parts),
        light_parts=kinds.get("led", 0),
        meshes=len(meshes),
        triangles=triangles,
        vertices=vertices,
        bytes=len(out),
        kinds=kinds,
    )
    return out, stats


def generate(parts: int = 350, triangles: int = 1_000_000, lights: int = 3, seed: int = 5) -> tuple[bytes, RobotStats]:
    planned = [tessellate(p) for p in plan_parts(parts, triangles, lights, seed)]
    return build_glb(planned)


def cached_robot(cache_dir: Path, parts: int, triangles: int, lights: int, seed: int = 5) -> tuple[Path, RobotStats]:
    """Write (or reuse) the GLB under cache_dir. The stats sit next to it as JSON."""
    cache_dir.mkdir(parents=True, exist_ok=True)
    stem = f"s9-robot-p{parts}-t{triangles}-l{lights}-s{seed}-v1"
    glb, meta = cache_dir / f"{stem}.glb", cache_dir / f"{stem}.json"
    if glb.exists() and meta.exists():
        return glb, RobotStats(**json.loads(meta.read_text(encoding="utf-8")))
    data, stats = generate(parts, triangles, lights, seed)
    glb.write_bytes(data)
    meta.write_text(json.dumps(stats.__dict__, indent=2), encoding="utf-8")
    return glb, stats
