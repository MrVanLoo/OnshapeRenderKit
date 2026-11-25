"""Generic glTF 2.0 binary reading: the JSON chunk only.

Nothing here knows how Onshape lays out its exports. Onshape-specific rules (part grouping,
node naming, per-face meshes) wait for spike S1 and shared/glb/GLB.md.
"""

from __future__ import annotations

import json
import struct
from pathlib import Path
from typing import Any

GLB_MAGIC = 0x46546C67  # "glTF"
CHUNK_JSON = 0x4E4F534A


class GlbError(ValueError):
    pass


def read_gltf_json(path: Path) -> dict[str, Any]:
    with path.open("rb") as f:
        header = f.read(12)
        if len(header) < 12:
            raise GlbError(f"{path.name}: too short to be a GLB")
        magic, version, _length = struct.unpack("<III", header)
        if magic != GLB_MAGIC:
            raise GlbError(f"{path.name}: not a GLB file")
        if version != 2:
            raise GlbError(f"{path.name}: glTF version {version}, expected 2")
        chunk_head = f.read(8)
        if len(chunk_head) < 8:
            raise GlbError(f"{path.name}: missing JSON chunk")
        chunk_len, chunk_type = struct.unpack("<II", chunk_head)
        if chunk_type != CHUNK_JSON:
            raise GlbError(f"{path.name}: first chunk is not JSON")
        data: dict[str, Any] = json.loads(f.read(chunk_len).decode("utf-8"))
        return data


def base_color(material: dict[str, Any] | None) -> list[float]:
    """baseColorFactor in linear RGBA, glTF's default when absent."""
    if material is None:
        return [1.0, 1.0, 1.0, 1.0]
    pbr = material.get("pbrMetallicRoughness", {})
    factor = pbr.get("baseColorFactor", [1.0, 1.0, 1.0, 1.0])
    return [float(x) for x in factor]


def summarize(gltf: dict[str, Any]) -> dict[str, Any]:
    """Counts for provenance and logs."""
    return {
        "nodes": len(gltf.get("nodes", [])),
        "meshes": len(gltf.get("meshes", [])),
        "materials": len(gltf.get("materials", [])),
        "primitives": sum(len(m.get("primitives", [])) for m in gltf.get("meshes", [])),
        "generator": gltf.get("asset", {}).get("generator"),
    }


def node_names(gltf: dict[str, Any]) -> list[str]:
    return [str(n["name"]) for n in gltf.get("nodes", []) if "name" in n]
