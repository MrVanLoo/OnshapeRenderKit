"""Tiny pure-Python glTF 2.0 binary writer for synthetic test models. Not an Onshape export."""

from __future__ import annotations

import json
import struct
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from renderq.generated.materials import LIBRARY
from renderq.resolver import srgb8_to_factor

# 6 faces x 4 corners; each face has its own normal so cubes shade flat.
_FACES = [
    ((1, 0, 0), [(1, -1, -1), (1, 1, -1), (1, 1, 1), (1, -1, 1)]),
    ((-1, 0, 0), [(-1, -1, 1), (-1, 1, 1), (-1, 1, -1), (-1, -1, -1)]),
    ((0, 1, 0), [(-1, 1, -1), (-1, 1, 1), (1, 1, 1), (1, 1, -1)]),
    ((0, -1, 0), [(-1, -1, 1), (-1, -1, -1), (1, -1, -1), (1, -1, 1)]),
    ((0, 0, 1), [(-1, -1, 1), (1, -1, 1), (1, 1, 1), (-1, 1, 1)]),
    ((0, 0, -1), [(1, -1, -1), (-1, -1, -1), (-1, 1, -1), (1, 1, -1)]),
]


@dataclass
class Cube:
    name: str
    center: tuple[float, float, float]
    size: float
    rgba: tuple[float, float, float, float]
    scale: tuple[float, float, float] = (1.0, 1.0, 1.0)  # node scale, for boards and posts


def palette_linear(key: str) -> tuple[float, float, float, float]:
    """The palette color as a baseColorFactor, written per paletteRules.colorEncoding."""
    entry = next(p for p in LIBRARY["palette"] if p["key"] == key)
    r, g, b = (srgb8_to_factor(c) for c in entry["rgb"])
    return (r, g, b, 1.0)


def _cube_arrays(size: float) -> tuple[bytes, bytes, bytes, list[float], list[float]]:
    h = size / 2.0
    pos: list[float] = []
    nrm: list[float] = []
    idx: list[int] = []
    for n, corners in _FACES:
        base = len(pos) // 3
        for c in corners:
            pos += [c[0] * h, c[1] * h, c[2] * h]
            nrm += list(map(float, n))
        idx += [base, base + 1, base + 2, base, base + 2, base + 3]
    return (
        struct.pack(f"<{len(pos)}f", *pos),
        struct.pack(f"<{len(nrm)}f", *nrm),
        struct.pack(f"<{len(idx)}H", *idx),
        [-h, -h, -h],
        [h, h, h],
    )


def write_glb(path: Path, cubes: list[Cube]) -> Path:
    """glTF is Y up; cube centers are given in glTF coordinates."""
    gltf: dict[str, object] = {
        "asset": {"version": "2.0", "generator": "renderq tests/glbgen.py (synthetic)"},
        "scene": 0,
        "scenes": [{"nodes": list(range(len(cubes)))}],
        "nodes": [],
        "meshes": [],
        "materials": [],
        "accessors": [],
        "bufferViews": [],
        "buffers": [],
    }
    nodes: list[object] = gltf["nodes"]  # type: ignore[assignment]
    meshes: list[object] = gltf["meshes"]  # type: ignore[assignment]
    materials: list[object] = gltf["materials"]  # type: ignore[assignment]
    accessors: list[object] = gltf["accessors"]  # type: ignore[assignment]
    views: list[object] = gltf["bufferViews"]  # type: ignore[assignment]
    blob = bytearray()

    def add_view(data: bytes, target: int) -> int:
        while len(blob) % 4:
            blob.append(0)
        views.append({"buffer": 0, "byteOffset": len(blob), "byteLength": len(data), "target": target})
        blob.extend(data)
        return len(views) - 1

    for i, cube in enumerate(cubes):
        pos, nrm, idx, lo, hi = _cube_arrays(cube.size)
        pos_view = add_view(pos, 34962)
        vec3 = {"componentType": 5126, "count": 24, "type": "VEC3"}
        accessors.append({"bufferView": pos_view, **vec3, "min": lo, "max": hi})
        accessors.append({"bufferView": add_view(nrm, 34962), "componentType": 5126, "count": 24, "type": "VEC3"})
        accessors.append({"bufferView": add_view(idx, 34963), "componentType": 5123, "count": 36, "type": "SCALAR"})
        a = len(accessors)
        pbr = {"baseColorFactor": list(cube.rgba), "metallicFactor": 0, "roughnessFactor": 0.5}
        materials.append({"name": f"mat_{cube.name}", "pbrMetallicRoughness": pbr})
        meshes.append(
            {
                "name": f"mesh_{cube.name}",
                "primitives": [{"attributes": {"POSITION": a - 3, "NORMAL": a - 2}, "indices": a - 1, "material": i}],
            }
        )
        node: dict[str, object] = {"name": cube.name, "mesh": i, "translation": list(cube.center)}
        if cube.scale != (1.0, 1.0, 1.0):
            node["scale"] = list(cube.scale)
        nodes.append(node)

    path.write_bytes(_pack_glb(gltf, blob))
    return path


def _pack_glb(gltf: dict[str, object], blob: bytearray) -> bytes:
    while len(blob) % 4:
        blob.append(0)
    gltf["buffers"] = [{"byteLength": len(blob)}]
    js = json.dumps(gltf, separators=(",", ":")).encode()
    js += b" " * ((4 - len(js) % 4) % 4)
    total = 12 + 8 + len(js) + 8 + len(blob)
    out = struct.pack("<III", 0x46546C67, 2, total)
    out += struct.pack("<II", len(js), 0x4E4F534A) + js
    out += struct.pack("<II", len(blob), 0x004E4942) + bytes(blob)
    return out


def write_vector_glb(path: Path, case: dict[str, Any]) -> Path:
    """One case of shared/glb/vectors/ as a GLB: its meshes (positions fanned into triangles from
    vertex 0, so every vertex is used), nodes with their TRS and children, and scene roots."""
    accessors: list[object] = []
    views: list[object] = []
    meshes: list[object] = []
    blob = bytearray()
    for mesh in case["meshes"]:
        pos = mesh["positions"]
        flat = [float(c) for p in pos for c in p]
        idx = [i for k in range(1, len(pos) - 1) for i in (0, k, k + 1)]
        for data, target in (
            (struct.pack(f"<{len(flat)}f", *flat), 34962),
            (struct.pack(f"<{len(idx)}H", *idx), 34963),
        ):
            while len(blob) % 4:
                blob.append(0)
            views.append({"buffer": 0, "byteOffset": len(blob), "byteLength": len(data), "target": target})
            blob.extend(data)
        lo = [min(p[i] for p in pos) for i in range(3)]
        hi = [max(p[i] for p in pos) for i in range(3)]
        n = len(views)
        accessors.append(
            {"bufferView": n - 2, "componentType": 5126, "count": len(pos), "type": "VEC3", "min": lo, "max": hi}
        )
        accessors.append({"bufferView": n - 1, "componentType": 5123, "count": len(idx), "type": "SCALAR"})
        a = len(accessors)
        meshes.append({"name": mesh["name"], "primitives": [{"attributes": {"POSITION": a - 2}, "indices": a - 1}]})
    keys = ("name", "mesh", "translation", "rotation", "scale", "children")
    gltf: dict[str, object] = {
        "asset": {"version": "2.0", "generator": "renderq tests/glbgen.py (normalizer vector)"},
        "scene": 0,
        "scenes": [{"nodes": case["scene"]}],
        "nodes": [{k: node[k] for k in keys if k in node} for node in case["nodes"]],
        "meshes": meshes,
        "accessors": accessors,
        "bufferViews": views,
    }
    path.write_bytes(_pack_glb(gltf, blob))
    return path


def sample_cubes() -> list[Cube]:
    """Red anodized aluminum, a high blue Light, and an unknown color that falls back."""
    light_key = next(p["key"] for p in LIBRARY["palette"] if p["family"] == "light" and p["level"] == "high")
    return [
        Cube("Base Plate", (0.0, 0.01, 0.0), 0.02 * 5, palette_linear("al_anodized.red")),
        Cube("Status LED", (0.035, 0.07, 0.0), 0.02, palette_linear(light_key)),
        Cube("Bracket", (-0.03, 0.07, 0.01), 0.04, (0.2, 0.5, 0.3, 1.0)),
    ]
