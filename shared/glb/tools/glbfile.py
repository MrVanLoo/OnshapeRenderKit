"""Minimal glTF 2.0 binary reader shared by the S1/S2 tools. Stdlib only.

Reads the JSON chunk and the BIN chunk, resolves accessors (including strided and normalized
data), and does the 4x4 matrix math needed to place nodes in the scene. Nothing here knows about
Onshape; the tools on top of it report what Onshape actually wrote.
"""

from __future__ import annotations

import base64
import json
import math
import struct
import sys
from collections.abc import Iterator, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[3]

GLB_MAGIC = 0x46546C67
CHUNK_JSON = 0x4E4F534A
CHUNK_BIN = 0x004E4942

_COMPONENT = {5120: "b", 5121: "B", 5122: "h", 5123: "H", 5125: "I", 5126: "f"}
_NORMALIZE = {5120: 127.0, 5121: 255.0, 5122: 32767.0, 5123: 65535.0}
_WIDTH = {"SCALAR": 1, "VEC2": 2, "VEC3": 3, "VEC4": 4, "MAT2": 4, "MAT3": 9, "MAT4": 16}

Mat4 = list[float]
"""Column-major 4x4, as glTF stores it."""


def import_renderq() -> None:
    """Make ``import renderq`` work without installing the render queue (stdlib-only runs)."""
    try:
        import renderq  # noqa: F401
    except ImportError:
        sys.path.insert(0, str(ROOT / "render-queue" / "src"))


class GlbError(ValueError):
    pass


@dataclass
class Glb:
    path: Path
    gltf: dict[str, Any]
    bin: bytes | None

    def buffer(self, index: int) -> bytes:
        buf = self.gltf["buffers"][index]
        uri = buf.get("uri")
        if uri is None:
            if index != 0 or self.bin is None:
                raise GlbError(f"buffer {index} has no uri and there is no BIN chunk")
            return self.bin
        if uri.startswith("data:"):
            return base64.b64decode(uri.split(",", 1)[1])
        return (self.path.parent / uri).read_bytes()


def load_glb(path: Path) -> Glb:
    data = path.read_bytes()
    if len(data) < 20:
        raise GlbError(f"{path.name}: too short to be a GLB")
    magic, version, length = struct.unpack_from("<III", data, 0)
    if magic != GLB_MAGIC:
        raise GlbError(f"{path.name}: not a GLB file")
    if version != 2:
        raise GlbError(f"{path.name}: glTF version {version}, expected 2")
    if length > len(data):
        raise GlbError(f"{path.name}: header says {length} bytes, file has {len(data)}")
    offset = 12
    gltf: dict[str, Any] | None = None
    bin_chunk: bytes | None = None
    while offset + 8 <= length:
        chunk_len, chunk_type = struct.unpack_from("<II", data, offset)
        body = data[offset + 8 : offset + 8 + chunk_len]
        if chunk_type == CHUNK_JSON and gltf is None:
            gltf = json.loads(body.decode("utf-8"))
        elif chunk_type == CHUNK_BIN and bin_chunk is None:
            bin_chunk = bytes(body)
        offset += 8 + chunk_len
    if gltf is None:
        raise GlbError(f"{path.name}: no JSON chunk")
    return Glb(path, gltf, bin_chunk)


def read_accessor(glb: Glb, index: int) -> list[tuple[float, ...]]:
    """Every element of an accessor as a tuple, normalized ints scaled to [0, 1] or [-1, 1]."""
    acc = glb.gltf["accessors"][index]
    width = _WIDTH[acc["type"]]
    fmt = _COMPONENT[acc["componentType"]]
    count = int(acc["count"])
    if "bufferView" not in acc:
        rows: list[tuple[float, ...]] = [(0.0,) * width] * count
    else:
        view = glb.gltf["bufferViews"][acc["bufferView"]]
        raw = glb.buffer(view["buffer"])
        start = view.get("byteOffset", 0) + acc.get("byteOffset", 0)
        elem = struct.calcsize("<" + fmt * width)
        stride = view.get("byteStride") or elem
        if stride == elem:
            rows = list(struct.iter_unpack("<" + fmt * width, raw[start : start + elem * count]))
        else:
            rows = [struct.unpack_from("<" + fmt * width, raw, start + i * stride) for i in range(count)]
    if "sparse" in acc:
        rows = list(rows)
        sp = acc["sparse"]
        idx_view = glb.gltf["bufferViews"][sp["indices"]["bufferView"]]
        idx_raw = glb.buffer(idx_view["buffer"])
        idx_fmt = "<" + _COMPONENT[sp["indices"]["componentType"]]
        idx_start = idx_view.get("byteOffset", 0) + sp["indices"].get("byteOffset", 0)
        val_view = glb.gltf["bufferViews"][sp["values"]["bufferView"]]
        val_raw = glb.buffer(val_view["buffer"])
        val_start = val_view.get("byteOffset", 0) + sp["values"].get("byteOffset", 0)
        isz, vsz = struct.calcsize(idx_fmt), struct.calcsize("<" + fmt * width)
        for k in range(int(sp["count"])):
            (i,) = struct.unpack_from(idx_fmt, idx_raw, idx_start + k * isz)
            rows[i] = struct.unpack_from("<" + fmt * width, val_raw, val_start + k * vsz)
    if acc.get("normalized") and acc["componentType"] in _NORMALIZE:
        d = _NORMALIZE[acc["componentType"]]
        return [tuple(max(-1.0, c / d) for c in r) for r in rows]
    return [tuple(float(c) for c in r) for r in rows]


def accessor_range(glb: Glb, index: int) -> tuple[list[float], list[float]]:
    """(min, max) per component, from the accessor's min/max when present, else by reading it."""
    acc = glb.gltf["accessors"][index]
    if "min" in acc and "max" in acc and "sparse" not in acc:
        return [float(x) for x in acc["min"]], [float(x) for x in acc["max"]]
    rows = read_accessor(glb, index)
    if not rows:
        return [], []
    width = len(rows[0])
    return [min(r[i] for r in rows) for i in range(width)], [max(r[i] for r in rows) for i in range(width)]


# --- matrices ---------------------------------------------------------------------------------

IDENTITY: Mat4 = [1.0, 0, 0, 0, 0, 1.0, 0, 0, 0, 0, 1.0, 0, 0, 0, 0, 1.0]


def mat_from_trs(t: Sequence[float], r: Sequence[float], s: Sequence[float]) -> Mat4:
    x, y, z, w = r
    xx, yy, zz = x * x, y * y, z * z
    xy, xz, yz, wx, wy, wz = x * y, x * z, y * z, w * x, w * y, w * z
    return [
        (1 - 2 * (yy + zz)) * s[0],
        2 * (xy + wz) * s[0],
        2 * (xz - wy) * s[0],
        0.0,
        2 * (xy - wz) * s[1],
        (1 - 2 * (xx + zz)) * s[1],
        2 * (yz + wx) * s[1],
        0.0,
        2 * (xz + wy) * s[2],
        2 * (yz - wx) * s[2],
        (1 - 2 * (xx + yy)) * s[2],
        0.0,
        t[0],
        t[1],
        t[2],
        1.0,
    ]


def node_matrix(node: dict[str, Any]) -> Mat4:
    if "matrix" in node:
        return [float(v) for v in node["matrix"]]
    return mat_from_trs(
        node.get("translation", [0.0, 0.0, 0.0]),
        node.get("rotation", [0.0, 0.0, 0.0, 1.0]),
        node.get("scale", [1.0, 1.0, 1.0]),
    )


def mat_mul(a: Mat4, b: Mat4) -> Mat4:
    return [sum(a[k * 4 + r] * b[c * 4 + k] for k in range(4)) for c in range(4) for r in range(4)]


def transform_point(m: Mat4, p: Sequence[float]) -> tuple[float, float, float]:
    x, y, z = p[0], p[1], p[2]
    return (
        m[0] * x + m[4] * y + m[8] * z + m[12],
        m[1] * x + m[5] * y + m[9] * z + m[13],
        m[2] * x + m[6] * y + m[10] * z + m[14],
    )


def transform_box(m: Mat4, lo: Sequence[float], hi: Sequence[float]) -> tuple[list[float], list[float]]:
    corners = [transform_point(m, (x, y, z)) for x in (lo[0], hi[0]) for y in (lo[1], hi[1]) for z in (lo[2], hi[2])]
    return [min(c[i] for c in corners) for i in range(3)], [max(c[i] for c in corners) for i in range(3)]


def is_identity(m: Mat4, eps: float = 1e-9) -> bool:
    return all(math.isclose(a, b, abs_tol=eps) for a, b in zip(m, IDENTITY, strict=True))


@dataclass
class NodeVisit:
    index: int
    parent: int | None
    depth: int
    world: Mat4


def walk_scene(gltf: dict[str, Any], scene: int | None = None) -> Iterator[NodeVisit]:
    """Depth-first over the default scene (or every root if there is no scene)."""
    nodes = gltf.get("nodes", [])
    if gltf.get("scenes"):
        roots = gltf["scenes"][scene if scene is not None else gltf.get("scene", 0)].get("nodes", [])
    else:
        children = {c for n in nodes for c in n.get("children", [])}
        roots = [i for i in range(len(nodes)) if i not in children]
    stack: list[tuple[int, int | None, int, Mat4]] = [(r, None, 0, IDENTITY) for r in reversed(roots)]
    seen: set[int] = set()
    while stack:
        idx, parent, depth, parent_world = stack.pop()
        if idx in seen:  # a cycle would be invalid glTF; never loop forever on it
            continue
        seen.add(idx)
        world = mat_mul(parent_world, node_matrix(nodes[idx]))
        yield NodeVisit(idx, parent, depth, world)
        for c in reversed(nodes[idx].get("children", [])):
            stack.append((c, idx, depth + 1, world))
