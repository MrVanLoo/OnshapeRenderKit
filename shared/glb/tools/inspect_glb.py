#!/usr/bin/env python3
"""Spike S1: dump what is in Onshape GLB exports. Stdlib only.

    uv run --project render-queue python shared/glb/tools/inspect_glb.py [PATH ...] [options]

PATH is a .glb file or a folder of them. With no PATH it reads fixtures/glb/ and the fixture
GLB cache (see shared/glb/README.md). Per file it reports the asset generator, scenes, the node
tree with transforms, meshes and primitives, every material's baseColorFactor in floats and as
8-bit sRGB read both ways (as linear and converted, and as 8-bit sRGB / 255 with no conversion,
by the resolver's own function), the palette color each reading matches, whether the material
name's first three floats equal baseColorFactor (Onshape names materials after their color),
alpha, metallic/roughness, textures,
TEXCOORD_0 and its range, vertex and triangle counts, the world bounding box, and unit and up-axis
hints checked against the fixture sizes in docs/fixture-drawings.md. With several files it adds a
comparison table across Y-up/Z-up and Coarse/Medium/Fine.

Options:
    --json          machine-readable output instead of markdown
    --colors        list every distinct base color with counts, both readings and their palette
                    matches, plus a reservedColors snippet in the resolver's reading
                    (paletteRules.colorEncoding; never edits materials.json)
    --primitives    list every primitive in markdown (always in --json)
    --tree-limit N  max node-tree lines per file in markdown (default 300)
    --write-docs    fill the generated blocks of docs/spikes/S1.md
    --docs-dir DIR  where S1.md lives (default docs/spikes)
"""

from __future__ import annotations

import argparse
import hashlib
import json
import math
import os
import re
import sys
from collections import Counter
from collections.abc import Iterable, Sequence
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parent))

from glbfile import (  # noqa: E402
    ROOT,
    GlbError,
    accessor_range,
    import_renderq,
    is_identity,
    load_glb,
    node_matrix,
    transform_box,
    walk_scene,
)

import_renderq()

from renderq.generated.materials import LIBRARY  # noqa: E402
from renderq.resolver import COLOR_ENCODINGS, dist, is_transparent, part_color  # noqa: E402

RESOLVER_ENCODING = LIBRARY["paletteRules"]["colorEncoding"]
"""How the resolver reads baseColorFactor today (shared/resolver/RESOLVER.md, "Color encoding").
``srgb8``/``hex`` in this tool's output are this reading; ``readings`` has both."""

ENCODING_LABELS = {"linear": "as linear -> sRGB", "srgb-in-linear": "as raw sRGB 8-bit"}

NAME_FLOATS_RE = re.compile(r"^-?\d+(?:\.\d+)?(?:_-?\d+(?:\.\d+)?){2,}$")
"""An Onshape material name made of color floats, e.g. 0.941176_0.874510_0.678431_0.000000_0.000000."""

FIXTURE_GLB_DIR = ROOT / "fixtures" / "glb"

NAME_RE = re.compile(
    r"^(?P<fixture>RK-\d\d)(?:[_-](?P<extra>.+?))?_(?P<detail>coarse|medium|fine)_(?P<up>yup|zup)\.glb$", re.I
)

Vec3 = tuple[float, float, float]

FIXTURE_DIMS: dict[str, list[tuple[str, Vec3, Vec3]]] = {
    "RK-01": [("L-bracket", (60.0, 40.0, 30.0), (0.0, 0.0, 0.0))],
    "RK-02": [("Phase 0 swatches S1-S8", (460.0, 40.0, 40.0), (-20.0, -20.0, 0.0))],
    "RK-03": [
        ("parts A-C", (220.0, 60.0, 50.0), (0.0, 0.0, 0.0)),
        ("parts A-D", (300.0, 60.0, 50.0), (0.0, 0.0, 0.0)),
    ],
    # RK-04 as Bill built it (docs/fixture-drawings.md, "RK-04 as built"), keyed by the export tag.
    "RK-04_ps": [("Part Studio, arm at 30 degrees", (226.6, 130.0, 30.0), (0.0, 0.0, 0.0))],
    # The assembly's arm sits at about 50 degrees and the countersunk screw's head 5.2 mm below the
    # base. The arm and hub are rotated, so this is the inspector's box (each part's local box moved
    # to world space), a little larger than the arm's true reach of X 204, Y 157.
    "RK-04_asm": [("assembly, arm at 50 degrees", (224.16, 159.51, 35.2), (0.0, 0.0, -5.2))],
}
"""(label, overall size, min corner) in mm, X/Y/Z with +Z up, from docs/fixture-drawings.md. The
min corner assumes the drawing's origin (front-left-bottom; RK-02 under S1's center). A key with an
export tag (``RK-04_asm``) is used for files with that tag (``RK-04_asm_medium_zup.glb``) before the
plain fixture key. RK-05/RK-06 have no drawings, so they get the generic heuristic."""


HAND_SET_COLORS: list[tuple[tuple[int, int, int], str]] = [
    ((168, 34, 41), "red stand-in (RK-01, RK-03 A/B, RK-04 arm)"),
    ((255, 250, 248), "RK-02 S1 near white"),
    ((6, 6, 8), "RK-02 S2 near black"),
    ((128, 128, 128), "RK-02 S3 mid gray"),
    ((200, 60, 60), "RK-02 S4"),
    ((201, 60, 60), "RK-02 S5"),
    ((32, 82, 192), "RK-02 S6 blue / RK-03 A top face"),
    ((60, 160, 90), "RK-02 S7 translucent green"),
    ((90, 140, 60), "RK-03 B"),
    ((120, 180, 220), "RK-03 C plate"),
    ((230, 120, 30), "RK-03 D hand override"),
    ((30, 30, 32), "RK-04 base plate"),
    ((200, 160, 60), "RK-04 standoff"),
    ((150, 150, 152), "RK-04 pin"),
    ((182, 186, 191), "RK-04 hub"),
]
"""Colors Bill sets by hand (docs/fixture-drawings.md). Any other color in an export is a
candidate Onshape default, vendor color, or a palette color."""

UNITS = [("m", 0.001), ("mm", 1.0), ("cm", 0.1), ("in", 1 / 25.4)]
"""File units per mm of model."""


def default_cache_dir() -> Path:
    home = os.environ.get("RENDERKIT_HOME")
    if home:
        base = Path(home).expanduser()
    elif sys.platform == "darwin":
        base = Path.home() / "Library" / "Application Support" / "RenderKit"
    else:
        base = Path(os.environ.get("XDG_DATA_HOME", str(Path.home() / ".local" / "share"))) / "RenderKit"
    return base / "cache" / "fixtures-glb"


def collect(paths: Sequence[str | Path], pattern: str = "*.glb") -> list[Path]:
    """Expand files and folders to a sorted, de-duplicated list of GLBs."""
    if not paths:
        paths = [p for p in (FIXTURE_GLB_DIR, default_cache_dir()) if p.is_dir()]
    out: dict[str, Path] = {}
    for raw in paths:
        p = Path(raw)
        found = sorted(p.glob(pattern)) if p.is_dir() else [p]
        for f in found:
            out.setdefault(f.name, f)  # same file name in repo and cache: the first one wins
    return sorted(out.values(), key=sort_key)


def parse_name(name: str) -> dict[str, str | None]:
    m = NAME_RE.match(name)
    if not m:
        return {"fixture": None, "extra": None, "detail": None, "up": None}
    return {
        "fixture": m["fixture"].upper(),
        "extra": m["extra"],
        "detail": m["detail"].lower(),
        "up": m["up"].lower(),
    }


def sort_key(p: Path) -> tuple[str, str, int, str]:
    n = parse_name(p.name)
    order = {"coarse": 0, "medium": 1, "fine": 2}
    return (n["fixture"] or p.name, n["extra"] or "", order.get(n["detail"] or "", 9), n["up"] or "")


def srgb_hex(rgb: Sequence[int]) -> str:
    return "#{:02X}{:02X}{:02X}".format(*rgb)


def alpha8(a: float) -> int:
    return min(255, max(0, math.floor(a * 255.0 + 0.5)))


ColorKey = tuple[tuple[int, ...], int, tuple[tuple[int, ...], ...]]


def color_key(c: dict[str, Any]) -> ColorKey:
    """Distinct-color key: the resolver's reading and alpha, plus every reading, so two colors that
    agree in one reading but not the other stay apart."""
    return (
        tuple(c["srgb8"]),
        c["alpha8"],
        tuple(tuple(c["readings"][e]["srgb8"]) for e in COLOR_ENCODINGS),
    )


# --- per-file inspection ----------------------------------------------------------------------


def encoding_label(encoding: str) -> str:
    return ENCODING_LABELS[encoding] + (" (resolver)" if encoding == RESOLVER_ENCODING else "")


def reading(bcf: Sequence[float], encoding: str) -> dict[str, Any]:
    """One way of reading baseColorFactor as 8-bit sRGB, and what it matches."""
    rgb = list(part_color(bcf, encoding))  # type: ignore[arg-type]
    key, prgb, d = nearest_palette(rgb)
    tol = LIBRARY["paletteRules"]["matchTolerance"]
    return {
        "srgb8": rgb,
        "hex": srgb_hex(rgb),
        "nearestPalette": {"key": key, "rgb": prgb, "dist": d, "matches": d <= tol},
        "palette": key if d <= tol else None,
        "handSet": hand_set_label(rgb),
    }


def readings(bcf: Sequence[float]) -> dict[str, dict[str, Any]]:
    return {enc: reading(bcf, enc) for enc in COLOR_ENCODINGS}


def name_floats(name: str | None) -> list[float] | None:
    """The floats in an Onshape-style material name, or None for any other name."""
    if not name or not NAME_FLOATS_RE.match(name):
        return None
    return [float(x) for x in name.split("_")]


def name_matches_color(floats: list[float] | None, bcf: Sequence[float]) -> bool | None:
    """Whether the name's first three floats equal baseColorFactor's RGB (to the name's six decimals)."""
    if floats is None:
        return None
    return all(math.isclose(a, b, rel_tol=0, abs_tol=1e-6) for a, b in zip(floats[:3], bcf[:3], strict=True))


def material_info(index: int | None, mat: dict[str, Any] | None) -> dict[str, Any]:
    pbr = (mat or {}).get("pbrMetallicRoughness", {})
    bcf = [float(x) for x in pbr.get("baseColorFactor", [1.0, 1.0, 1.0, 1.0])]
    srgb = list(part_color(bcf, RESOLVER_ENCODING))
    a = bcf[3] if len(bcf) > 3 else 1.0
    floats = name_floats((mat or {}).get("name"))
    textures = {}
    for slot in ("baseColorTexture", "metallicRoughnessTexture"):
        if slot in pbr:
            textures[slot] = pbr[slot].get("index")
    for slot in ("normalTexture", "occlusionTexture", "emissiveTexture"):
        if mat and slot in mat:
            textures[slot] = mat[slot].get("index")
    return {
        "index": index,
        "name": (mat or {}).get("name"),
        "baseColorFactor": bcf,
        "srgb8": srgb,
        "hex": srgb_hex(srgb),
        "readings": readings(bcf),
        "nameFloats": floats,
        "nameMatchesBaseColor": name_matches_color(floats, bcf),
        "alpha": a,
        "alpha8": alpha8(a),
        "transparent": is_transparent(a),
        "alphaMode": (mat or {}).get("alphaMode", "OPAQUE"),
        "alphaCutoff": (mat or {}).get("alphaCutoff"),
        "doubleSided": (mat or {}).get("doubleSided", False),
        "metallic": float(pbr.get("metallicFactor", 1.0)),
        "roughness": float(pbr.get("roughnessFactor", 1.0)),
        "emissiveFactor": (mat or {}).get("emissiveFactor"),
        "textures": textures,
        "extensions": sorted((mat or {}).get("extensions", {})),
        "extrasKeys": sorted((mat or {}).get("extras", {}) or {}),
        "default": mat is None,
    }


def _triangles(mode: int, n: int) -> int:
    if mode == 4:
        return n // 3
    if mode in (5, 6):
        return max(0, n - 2)
    return 0


def inspect_file(path: Path) -> dict[str, Any]:
    glb = load_glb(path)
    g = glb.gltf
    data = path.read_bytes()
    warnings: list[str] = []
    materials = [material_info(i, m) for i, m in enumerate(g.get("materials", []))]
    default_mat = material_info(None, None)

    meshes = []
    uv_lo = [math.inf, math.inf]
    uv_hi = [-math.inf, -math.inf]
    for mi, mesh in enumerate(g.get("meshes", [])):
        prims = []
        for p in mesh.get("primitives", []):
            attrs = p.get("attributes", {})
            mode = int(p.get("mode", 4))
            verts = int(g["accessors"][attrs["POSITION"]]["count"]) if "POSITION" in attrs else 0
            n = int(g["accessors"][p["indices"]]["count"]) if "indices" in p else verts
            prim: dict[str, Any] = {
                "material": p.get("material"),
                "mode": mode,
                "attributes": sorted(attrs),
                "vertices": verts,
                "triangles": _triangles(mode, n),
                "uvRange": None,
            }
            if "POSITION" in attrs:
                prim["positionMin"], prim["positionMax"] = accessor_range(glb, attrs["POSITION"])
            if "TEXCOORD_0" in attrs:
                lo, hi = accessor_range(glb, attrs["TEXCOORD_0"])
                prim["uvRange"] = [lo, hi]
                if lo:
                    uv_lo = [min(uv_lo[i], lo[i]) for i in range(2)]
                    uv_hi = [max(uv_hi[i], hi[i]) for i in range(2)]
            if p.get("targets"):
                prim["morphTargets"] = len(p["targets"])
            prims.append(prim)
        meshes.append({"index": mi, "name": mesh.get("name"), "primitives": prims, "instances": 0})

    nodes_out = []
    lo_all = [math.inf] * 3
    hi_all = [-math.inf] * 3
    scene_tris = scene_verts = scene_prims = 0
    root_hints = []
    for v in walk_scene(g):
        node = g["nodes"][v.index]
        local: dict[str, Any] = {k: node[k] for k in ("translation", "rotation", "scale", "matrix") if k in node}
        info: dict[str, Any] = {
            "index": v.index,
            "name": node.get("name"),
            "parent": v.parent,
            "depth": v.depth,
            "children": node.get("children", []),
            "local": local,
            "mesh": node.get("mesh"),
            "extrasKeys": sorted(node.get("extras", {}) or {}),
            "extensions": sorted(node.get("extensions", {})),
        }
        if v.depth == 0:
            w = node_matrix(node)
            if not is_identity(w):
                z_col = (w[8], w[9], w[10])
                if all(math.isclose(a, b, abs_tol=1e-4) for a, b in zip(z_col, (0, 1, 0), strict=True)):
                    root_hints.append(f"root node {v.index} rotates +Z onto +Y (Y-up applied as a node transform)")
                else:
                    root_hints.append(f"root node {v.index} has a non-identity transform")
        if "mesh" in node:
            mesh = meshes[node["mesh"]]
            mesh["instances"] += 1
            info["meshName"] = mesh["name"]
            info["primitives"] = len(mesh["primitives"])
            info["triangles"] = sum(p["triangles"] for p in mesh["primitives"])
            info["materials"] = sorted({p["material"] for p in mesh["primitives"]}, key=lambda m: (m is None, m or 0))
            n_lo = [math.inf] * 3
            n_hi = [-math.inf] * 3
            for p in mesh["primitives"]:
                if p.get("positionMin"):
                    blo, bhi = transform_box(v.world, p["positionMin"], p["positionMax"])
                    n_lo = [min(a, b) for a, b in zip(n_lo, blo, strict=True)]
                    n_hi = [max(a, b) for a, b in zip(n_hi, bhi, strict=True)]
            if n_lo[0] != math.inf:
                info["bboxWorld"] = [n_lo, n_hi]
                lo_all = [min(a, b) for a, b in zip(lo_all, n_lo, strict=True)]
                hi_all = [max(a, b) for a, b in zip(hi_all, n_hi, strict=True)]
            scene_tris += info["triangles"]
            scene_verts += sum(p["vertices"] for p in mesh["primitives"])
            scene_prims += len(mesh["primitives"])
        nodes_out.append(info)

    if lo_all[0] == math.inf:
        bbox = None
        warnings.append("no POSITION data: no bounding box")
    else:
        bbox = {"min": lo_all, "max": hi_all, "size": [h - lo for lo, h in zip(lo_all, hi_all, strict=True)]}

    # colors: one entry per primitive instance in the scene
    colors: dict[ColorKey, dict[str, Any]] = {}
    prim_mats: Counter[int | None] = Counter()
    for n in nodes_out:
        if n["mesh"] is None:
            continue
        for p in meshes[n["mesh"]]["primitives"]:
            prim_mats[p["material"]] += 1
            m = default_mat if p["material"] is None else materials[p["material"]]
            key = color_key(m)
            c = colors.setdefault(
                key,
                {
                    "srgb8": m["srgb8"],
                    "hex": m["hex"],
                    "alpha": m["alpha"],
                    "alpha8": m["alpha8"],
                    "linear": m["baseColorFactor"],
                    "readings": m["readings"],
                    "primitives": 0,
                    "nodes": set(),
                    "materialNames": set(),
                    "linearVariants": set(),
                    "nameMatches": set(),
                },
            )
            c["primitives"] += 1
            c["nodes"].add(n["index"])
            if m["name"]:
                c["materialNames"].add(m["name"])
            c["linearVariants"].add(tuple(m["baseColorFactor"]))
            c["nameMatches"].add(m["nameMatchesBaseColor"])
    for m in materials:
        m["primitiveCount"] = prim_mats.get(m["index"], 0)

    per_mesh = sorted(len(m["primitives"]) for m in meshes) or [0]
    uv_prims = sum(1 for m in meshes for p in m["primitives"] if "TEXCOORD_0" in p["attributes"])
    all_prims = sum(len(m["primitives"]) for m in meshes)
    name_info = parse_name(path.name)
    result: dict[str, Any] = {
        "file": path.name,
        "path": str(path),
        "bytes": len(data),
        "sha256": hashlib.sha256(data).hexdigest(),
        "nameInfo": name_info,
        "asset": g.get("asset", {}),
        "extensionsUsed": g.get("extensionsUsed", []),
        "extensionsRequired": g.get("extensionsRequired", []),
        "scene": g.get("scene"),
        "scenes": [{"name": s.get("name"), "nodes": s.get("nodes", [])} for s in g.get("scenes", [])],
        "counts": {
            "nodes": len(g.get("nodes", [])),
            "namedNodes": sum(1 for n in g.get("nodes", []) if n.get("name")),
            "meshNodes": sum(1 for n in nodes_out if n["mesh"] is not None),
            "meshes": len(meshes),
            "primitives": all_prims,
            "scenePrimitives": scene_prims,
            "materials": len(materials),
            "textures": len(g.get("textures", [])),
            "images": len(g.get("images", [])),
            "samplers": len(g.get("samplers", [])),
            "triangles": scene_tris,
            "vertices": scene_verts,
            "meshTriangles": sum(p["triangles"] for m in meshes for p in m["primitives"]),
            "distinctColors": len(colors),
            "primitivesWithoutMaterial": prim_mats.get(None, 0),
        },
        "primitivesPerMesh": {
            "min": per_mesh[0],
            "median": per_mesh[len(per_mesh) // 2],
            "max": per_mesh[-1],
            "singlePrimitiveMeshes": sum(1 for x in per_mesh if x == 1),
        },
        "nodes": nodes_out,
        "meshes": meshes,
        "materials": materials,
        "images": [
            {k: im.get(k) for k in ("name", "mimeType", "uri", "bufferView") if k in im} for im in g.get("images", [])
        ],
        "uv": {
            "primitivesWithUv": uv_prims,
            "primitives": all_prims,
            "range": None if uv_prims == 0 or uv_lo[0] == math.inf else [uv_lo, uv_hi],
        },
        "bbox": bbox,
        "colors": [
            {
                **{k: v for k, v in c.items() if k not in ("nodes", "materialNames", "linearVariants", "nameMatches")},
                "nodes": len(c["nodes"]),
                "materialNames": sorted(c["materialNames"]),
                "linearVariants": len(c["linearVariants"]),
                "nameMatchesBaseColor": name_match_summary(c["nameMatches"]),
            }
            for c in sorted(colors.values(), key=lambda c: -c["primitives"])
        ],
        "warnings": warnings,
    }
    result["inference"] = infer_units_and_up(result, root_hints)
    return result


# --- units and up axis ------------------------------------------------------------------------


def infer_units_and_up(r: dict[str, Any], root_hints: list[str]) -> dict[str, Any]:
    out: dict[str, Any] = {"units": None, "unitsBasis": None, "up": None, "upBasis": [], "filenameUp": None}
    out["filenameUp"] = r["nameInfo"]["up"]
    out["rootHints"] = root_hints
    bbox = r["bbox"]
    if not bbox:
        return out
    size, lo, hi = bbox["size"], bbox["min"], bbox["max"]
    maxe = max(size)
    if maxe <= 0:
        return out
    fixture = r["nameInfo"]["fixture"]
    extra = r["nameInfo"].get("extra")
    dims_up: str | None = None
    best: tuple[float, str, float, str, Vec3, Vec3] | None = None
    drawings = FIXTURE_DIMS.get(f"{fixture}_{extra}") if extra else None
    for label, dims, origin in drawings or FIXTURE_DIMS.get(fixture or "", []):
        for unit, per_mm in UNITS:
            err = abs(math.log(maxe / (max(dims) * per_mm)))
            if best is None or err < best[0]:
                best = (err, unit, per_mm, label, dims, origin)
    if best is not None and best[0] < math.log(1.1):
        _, unit, per_mm, label, dims, origin = best
        out["units"] = unit
        out["unitsBasis"] = (
            f"largest extent {maxe:.6g} vs {label} {max(dims):g} mm from docs/fixture-drawings.md "
            f"(1 file unit = {1 / per_mm:g} mm)"
        )
        exp_z = [d * per_mm for d in dims]
        exp_y = [dims[0] * per_mm, dims[2] * per_mm, dims[1] * per_mm]
        err_z = max(abs(a - b) for a, b in zip(size, exp_z, strict=True)) / maxe
        err_y = max(abs(a - b) for a, b in zip(size, exp_y, strict=True)) / maxe
        out["expectedSize"] = {"zup": exp_z, "yup": exp_y}
        # Where the box sits, if Bill kept the drawing's origin: Y-up maps (x, y, z) to (x, z, -y).
        zlo = [c * per_mm for c in origin]
        zhi = [a + d * per_mm for a, d in zip(zlo, dims, strict=True)]
        ylo, yhi = [zlo[0], zlo[2], -zhi[1]], [zhi[0], zhi[2], -zlo[1]]
        pos_z = max(abs(a - b) for a, b in zip(lo + hi, zlo + zhi, strict=True)) / maxe
        pos_y = max(abs(a - b) for a, b in zip(lo + hi, ylo + yhi, strict=True)) / maxe
        if abs(err_z - err_y) < 0.02 and min(pos_z, pos_y) < 0.05 and abs(pos_z - pos_y) >= 0.02:
            dims_up = "zup" if pos_z < pos_y else "yup"
            out["upBasis"].append(
                f"bbox position fits {label} at the drawing's origin with {'+Z' if dims_up == 'zup' else '+Y'} up"
            )
        elif abs(err_z - err_y) < 0.02:
            out["upBasis"].append(f"bbox size can't tell: {label} is as tall as it is deep")
        elif min(err_z, err_y) < 0.05:
            dims_up = "zup" if err_z < err_y else "yup"
            out["upBasis"].append(f"bbox size fits {label} with {'+Z' if dims_up == 'zup' else '+Y'} up")
        else:
            out["upBasis"].append(f"bbox size fits neither orientation of {label} within 5%")
    else:
        if best is not None:
            out["upBasis"].append(f"largest extent {maxe:.6g} matches no unit for {fixture}'s drawing")
        out["units"] = "m (guess)" if maxe <= 10 else "mm (guess)"
        out["unitsBasis"] = (
            f"no drawing size to check; largest extent {maxe:.6g} (models under 10 units are taken to be meters)"
        )

    eps = maxe * 0.01
    y_floor, z_floor = abs(lo[1]) < eps, abs(lo[2]) < eps
    z_top_only = abs(hi[2]) < eps and lo[2] < -eps
    floor_up: str | None = None
    if z_top_only:
        floor_up = "yup"
        out["upBasis"].append("model lies entirely at z <= 0 (a Z-up model's +Y turned into -Z)")
    elif z_floor:
        floor_up = "zup"
        out["upBasis"].append("model sits on z = 0 (Top plane at z = 0)")
    elif y_floor and lo[2] < -eps < eps < hi[2]:
        out["upBasis"].append("model starts at y = 0 but straddles z = 0: floor hint is inconclusive")
    elif y_floor:
        floor_up = "yup"
        out["upBasis"].append("model sits on y = 0")
    node_up = "yup" if any("+Z onto +Y" in h for h in root_hints) else None
    out["up"] = dims_up or node_up or floor_up
    out["upFrom"] = "bbox size" if dims_up else "root rotation" if node_up else "floor" if floor_up else None
    if out["up"] and out["filenameUp"] and out["up"] != out["filenameUp"]:
        out["mismatch"] = f"file name says {out['filenameUp']}, contents look {out['up']}"
    return out


# --- comparison across files ------------------------------------------------------------------


def part_names(r: dict[str, Any]) -> list[str]:
    return sorted(n["name"] for n in r["nodes"] if n["name"])


def color_set(r: dict[str, Any]) -> set[tuple[tuple[int, ...], int]]:
    return {(tuple(c["srgb8"]), c["alpha8"]) for c in r["colors"]}


def reference(group: list[dict[str, Any]]) -> dict[str, Any]:
    for want in (("medium", "zup"), ("medium", "yup")):
        for r in group:
            if (r["nameInfo"]["detail"], r["nameInfo"]["up"]) == want:
                return r
    return group[0]


def groups(results: list[dict[str, Any]]) -> dict[str, list[dict[str, Any]]]:
    out: dict[str, list[dict[str, Any]]] = {}
    for r in results:
        ni = r["nameInfo"]
        key = (ni["fixture"] + (f" {ni['extra']}" if ni["extra"] else "")) if ni["fixture"] else r["file"]
        out.setdefault(key, []).append(r)
    return out


def pair_check(a: dict[str, Any], b: dict[str, Any]) -> str:
    """How the bbox of one export relates to its twin with the other up-axis setting."""
    if not a["bbox"] or not b["bbox"]:
        return "no bbox"
    sa, sb = a["bbox"]["size"], b["bbox"]["size"]
    tol = max(max(sa), max(sb)) * 0.01

    def close(x: Sequence[float], y: Sequence[float]) -> bool:
        return all(abs(p - q) <= tol for p, q in zip(x, y, strict=True))

    swapped = close(sa, [sb[0], sb[2], sb[1]])
    same = close(sa, sb)
    if same and swapped:
        return "same size, Y and Z extents equal (can't tell)"
    if swapped:
        return "Y and Z extents swapped (the Y-up option rotates the model)"
    if same:
        return "**same size and orientation** (the Y-up option changed nothing?)"
    return "**sizes differ** beyond a Y/Z swap"


def compare(results: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """One row per file, compared against its fixture's reference export (Medium Z-up)."""
    rows = []
    for key, group in groups(results).items():
        ref = reference(group)
        ref_names, ref_colors, ref_tris = part_names(ref), color_set(ref), ref["counts"]["triangles"]
        for r in group:
            names = part_names(r)
            pair = next(
                (
                    o
                    for o in group
                    if o is not r
                    and o["nameInfo"]["detail"] == r["nameInfo"]["detail"]
                    and o["nameInfo"]["up"] not in (None, r["nameInfo"]["up"])
                ),
                None,
            )
            cols = color_set(r)
            rows.append(
                {
                    "group": key,
                    "file": r["file"],
                    "reference": ref["file"],
                    "detail": r["nameInfo"]["detail"],
                    "up": r["nameInfo"]["up"],
                    "nodes": r["counts"]["nodes"],
                    "meshes": r["counts"]["meshes"],
                    "primitives": r["counts"]["scenePrimitives"],
                    "triangles": r["counts"]["triangles"],
                    "triangleRatio": (r["counts"]["triangles"] / ref_tris) if ref_tris else None,
                    "vertices": r["counts"]["vertices"],
                    "bytes": r["bytes"],
                    "size": r["bbox"]["size"] if r["bbox"] else None,
                    "units": r["inference"]["units"],
                    "inferredUp": r["inference"]["up"],
                    "upMismatch": r["inference"].get("mismatch"),
                    "namesSame": names == ref_names,
                    "namesAdded": sorted(set(names) - set(ref_names)),
                    "namesMissing": sorted(set(ref_names) - set(names)),
                    "colorsSame": cols == ref_colors,
                    "colorsAdded": sorted(cols - ref_colors),
                    "colorsMissing": sorted(ref_colors - cols),
                    "uv": f"{r['uv']['primitivesWithUv']}/{r['uv']['primitives']}",
                    "pair": pair["file"] if pair else None,
                    "pairCheck": pair_check(r, pair) if pair else None,
                }
            )
    return rows


# --- colors mode ------------------------------------------------------------------------------


def hand_set_label(rgb: Sequence[int]) -> str | None:
    for c, label in HAND_SET_COLORS:
        if dist(rgb, c) == 0:
            return label
    return None


def name_match_summary(values: Iterable[bool | None]) -> str:
    """'yes', 'no', 'mixed', or 'n/a' (no Onshape-style color name) over several materials."""
    vals = {v for v in values if v is not None}
    if not vals:
        return "n/a"
    if len(vals) > 1:
        return "mixed"
    return "yes" if vals.pop() else "no"


def nearest_palette(rgb: Sequence[int]) -> tuple[str, list[int], int]:
    best = min(LIBRARY["palette"], key=lambda p: dist(rgb, p["rgb"]))
    return best["key"], list(best["rgb"]), dist(rgb, best["rgb"])


def distinct_colors(results: list[dict[str, Any]]) -> list[dict[str, Any]]:
    merged: dict[ColorKey, dict[str, Any]] = {}
    for r in results:
        for c in r["colors"]:
            key = color_key(c)
            m = merged.setdefault(
                key,
                {
                    "srgb8": c["srgb8"],
                    "hex": c["hex"],
                    "alpha": c["alpha"],
                    "linear": c["linear"],
                    "readings": c["readings"],
                    "primitives": 0,
                    "nodes": 0,
                    "files": [],
                    "materialNames": set(),
                    "nameMatches": [],
                },
            )
            m["primitives"] += c["primitives"]
            m["nodes"] += c["nodes"]
            m["files"].append(r["file"])
            m["materialNames"].update(c["materialNames"])
            m["nameMatches"].append(c["nameMatchesBaseColor"])
    out = []
    tol = LIBRARY["paletteRules"]["matchTolerance"]
    reserved = [tuple(rc["rgb"]) for rc in LIBRARY["reservedColors"]]
    for m in sorted(merged.values(), key=lambda m: (-m["primitives"], m["srgb8"])):
        key, prgb, d = nearest_palette(m["srgb8"])
        hand = hand_set_label(m["srgb8"])
        m["materialNames"] = sorted(m["materialNames"])
        summaries = set(m.pop("nameMatches"))
        m["nameMatchesBaseColor"] = summaries.pop() if len(summaries) == 1 else "mixed"
        m["encoding"] = RESOLVER_ENCODING
        m["handSet"] = hand
        m["nearestPalette"] = {"key": key, "rgb": prgb, "dist": d, "matches": d <= tol}
        m["alreadyReserved"] = tuple(m["srgb8"]) in reserved
        m["candidateDefault"] = hand is None and d > tol and not m["alreadyReserved"]
        out.append(m)
    return out


def reserved_snippet(colors: list[dict[str, Any]]) -> str:
    entries = [c for c in colors if c["candidateDefault"]]
    lines = ['"reservedColors": [']
    for i, c in enumerate(entries):
        r, g, b = c["srgb8"]
        files = sorted({f.split("_")[0] for f in c["files"]})
        label = f"Onshape default? {c['hex']} ({', '.join(files)}, {c['primitives']} primitives)"
        comma = "," if i < len(entries) - 1 else ""
        lines.append(f'  {{ "label": {json.dumps(label)}, "rgb": [{r}, {g}, {b}] }}{comma}')
    lines.append("]")
    return "\n".join(lines)


def reading_cell(rd: dict[str, Any]) -> str:
    """``240, 223, 173 #F0DFAD; no match (nearest x.y, 9); hand-set: ...`` for a markdown table."""
    np_ = rd["nearestPalette"]
    match = f"**{np_['key']}** ({np_['dist']})" if np_["matches"] else f"no match (nearest {np_['key']}, {np_['dist']})"
    hand = f"; hand-set: {rd['handSet']}" if rd["handSet"] else ""
    return f"{', '.join(map(str, rd['srgb8']))} {rd['hex']}; {match}{hand}"


def reading_headers() -> str:
    return " | ".join(f"{encoding_label(e)}; palette (dist)" for e in COLOR_ENCODINGS)


def reading_cells(rds: dict[str, dict[str, Any]]) -> str:
    return " | ".join(reading_cell(rds[e]) for e in COLOR_ENCODINGS)


def encoding_note() -> str:
    return (
        f"Each color is shown read both ways: {ENCODING_LABELS['linear']} (the glTF spec) and "
        f"{ENCODING_LABELS['srgb-in-linear']} (what Onshape may write). The resolver uses "
        f'`paletteRules.colorEncoding` = `{RESOLVER_ENCODING}` (shared/resolver/RESOLVER.md, "Color '
        'encoding"); candidate-default checks and the snippet use that reading. Each column flags its own '
        "palette match and hand-set fixture color; one that shows up in only one column is evidence for that "
        "reading. "
        '"Name = factor" says whether an Onshape-style material name\'s first three floats equal '
        "baseColorFactor."
    )


def colors_markdown(colors: list[dict[str, Any]]) -> str:
    out = ["## Distinct base colors", ""]
    out.append(f"| {reading_headers()} | Alpha | Primitives | Nodes | Files | Name = factor | Candidate default |")
    out.append("| --- | --- | --- | --- | --- | --- | --- | --- |")
    for c in colors:
        out.append(
            f"| {reading_cells(c['readings'])} | {c['alpha']:.4g} | {c['primitives']} | {c['nodes']} "
            f"| {len(c['files'])} | {c['nameMatchesBaseColor']} | {'yes' if c['candidateDefault'] else ''} |"
        )
    out += [
        "",
        encoding_note(),
        "",
        "Candidate defaults are colors that, in the resolver's reading, are not hand-set in "
        "docs/fixture-drawings.md and match no palette entry. Check each one in Onshape before pasting "
        "(vendor colors from RK-05 belong in `knownCotsColors`, not here). If `colorEncoding` flips, rerun "
        "this: the snippet's values change with it. This tool never edits materials.json.",
        "",
        "```json",
        reserved_snippet(colors),
        "```",
    ]
    return "\n".join(out)


# --- markdown ---------------------------------------------------------------------------------


def _fmt(v: Iterable[float], digits: int = 6) -> str:
    return "[" + ", ".join(f"{x:.{digits}g}" for x in v) + "]"


def _transform(local: dict[str, Any]) -> str:
    parts = []
    if "matrix" in local:
        parts.append("M=" + _fmt(local["matrix"], 4))
    for k, short in (("translation", "T"), ("rotation", "R"), ("scale", "S")):
        if k in local:
            parts.append(f"{short}={_fmt(local[k])}")
    return " ".join(parts)


def file_markdown(r: dict[str, Any], tree_limit: int = 300, primitives: bool = False) -> str:
    c, a, inf = r["counts"], r["asset"], r["inference"]
    out = [f"## {r['file']}", ""]
    out.append(f"- Size {r['bytes']:,} bytes, sha256 `{r['sha256']}`")
    out.append(f"- Generator: {a.get('generator')!r}, glTF {a.get('version')}, copyright {a.get('copyright')!r}")
    out.append(f"- Extensions used: {r['extensionsUsed'] or 'none'}; required: {r['extensionsRequired'] or 'none'}")
    out.append(f"- Scenes: {len(r['scenes'])}, default {r['scene']}")
    out.append(
        f"- Nodes {c['nodes']} ({c['namedNodes']} named, {c['meshNodes']} with a mesh), meshes {c['meshes']}, "
        f"primitives {c['primitives']} (in scene {c['scenePrimitives']}), materials {c['materials']}, "
        f"textures {c['textures']}, images {c['images']}"
    )
    ppm = r["primitivesPerMesh"]
    out.append(
        f"- Primitives per mesh: min {ppm['min']}, median {ppm['median']}, max {ppm['max']}; "
        f"{ppm['singlePrimitiveMeshes']} meshes have exactly one"
    )
    out.append(f"- Triangles {c['triangles']:,}, vertices {c['vertices']:,} (scene, instances counted)")
    uv = r["uv"]
    rng = uv["range"]
    out.append(
        f"- TEXCOORD_0 on {uv['primitivesWithUv']} of {uv['primitives']} primitives"
        + (f", u {rng[0][0]:.4g} to {rng[1][0]:.4g}, v {rng[0][1]:.4g} to {rng[1][1]:.4g}" if rng else "")
    )
    if r["bbox"]:
        b = r["bbox"]
        out.append(f"- World bbox min {_fmt(b['min'])} max {_fmt(b['max'])} size {_fmt(b['size'])}")
    out.append(f"- Units: **{inf['units']}** ({inf['unitsBasis']})")
    up_line = f"- Up axis: **{inf['up'] or 'unknown'}**"
    if inf.get("upFrom"):
        up_line += f" from {inf['upFrom']}"
    up_line += f"; file name says {inf['filenameUp'] or 'nothing'}"
    out.append(up_line)
    for basis in inf["upBasis"] + inf["rootHints"]:
        out.append(f"  - {basis}")
    if inf.get("mismatch"):
        out.append(f"  - **MISMATCH: {inf['mismatch']}**")
    for w in r["warnings"]:
        out.append(f"- Warning: {w}")

    out += ["", "### Node tree", ""]
    for i, n in enumerate(r["nodes"]):
        if i >= tree_limit:
            out.append(f"- ... {len(r['nodes']) - tree_limit} more nodes (use --tree-limit or --json)")
            break
        label = repr(n["name"]) if n["name"] is not None else "(unnamed)"
        bits = [f"#{n['index']} {label}"]
        if n["mesh"] is not None:
            bits.append(f"mesh {n['mesh']} {n.get('meshName')!r}: {n['primitives']} prims, {n['triangles']} tris")
        tr = _transform(n["local"])
        if tr:
            bits.append(tr)
        if n["extrasKeys"]:
            bits.append(f"extras {n['extrasKeys']}")
        out.append("  " * n["depth"] + "- " + "; ".join(bits))

    out += ["", "### Materials", ""]
    out.append(
        f"| # | Name | baseColorFactor | {reading_headers()} | Name = factor | Alpha | alphaMode | Metal | Rough "
        "| Textures | Prims |"
    )
    out.append("| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |")
    for m in r["materials"]:
        tex = ", ".join(f"{k}={v}" for k, v in m["textures"].items()) or ""
        if m["extensions"]:
            tex += (" " if tex else "") + f"ext {m['extensions']}"
        out.append(
            f"| {m['index']} | {m['name'] or ''} | {_fmt(m['baseColorFactor'], 7)} | {reading_cells(m['readings'])} | "
            f"{name_match_summary([m['nameMatchesBaseColor']])} | {m['alpha']:.4g} ({m['alpha8']}) | "
            f"{m['alphaMode']} | {m['metallic']:.3g} | {m['roughness']:.3g} | {tex} | {m['primitiveCount']} |"
        )
    if r["materials"]:
        out += ["", encoding_note()]
    if c["primitivesWithoutMaterial"]:
        out.append(f"\n{c['primitivesWithoutMaterial']} primitives have no material (glTF default white).")
    if r["images"]:
        out += ["", "Images: " + "; ".join(json.dumps(im) for im in r["images"])]

    out += ["", "### Meshes", ""]
    shown = 0
    for m in r["meshes"]:
        if shown >= tree_limit:
            out.append(f"- ... {len(r['meshes']) - shown} more meshes")
            break
        shown += 1
        tris = sum(p["triangles"] for p in m["primitives"])
        mats = sorted({p["material"] for p in m["primitives"]}, key=lambda x: (x is None, x or 0))
        out.append(
            f"- mesh {m['index']} {m['name']!r}: {len(m['primitives'])} primitives, {tris} tris, "
            f"materials {mats}, used by {m['instances']} node(s)"
        )
        if primitives:
            for j, p in enumerate(m["primitives"]):
                out.append(
                    f"  - prim {j}: material {p['material']}, mode {p['mode']}, {p['vertices']} verts, "
                    f"{p['triangles']} tris, attrs {p['attributes']}"
                    + (f", uv {_fmt(p['uvRange'][0], 4)}..{_fmt(p['uvRange'][1], 4)}" if p["uvRange"] else "")
                )
    return "\n".join(out)


def _yn(v: bool) -> str:
    return "same" if v else "**differs**"


def comparison_markdown(rows: list[dict[str, Any]]) -> str:
    out = ["## Comparison across exports", ""]
    out.append(
        "| File | Detail | Up (name / contents) | Nodes | Meshes | Prims | Triangles | x ref | Bytes "
        "| Size | Units | Names | Colors | UV prims |"
    )
    out.append("| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |")
    for row in rows:
        ratio = f"{row['triangleRatio']:.2f}" if row["triangleRatio"] is not None else ""
        up = f"{row['up'] or '?'} / {row['inferredUp'] or '?'}" + (" **!**" if row["upMismatch"] else "")
        size = _fmt(row["size"], 4) if row["size"] else ""
        out.append(
            f"| {row['file']} | {row['detail'] or ''} | {up} | {row['nodes']} | {row['meshes']} | "
            f"{row['primitives']} | {row['triangles']:,} | {ratio} | {row['bytes']:,} | {size} | {row['units']} | "
            f"{_yn(row['namesSame'])} | {_yn(row['colorsSame'])} | {row['uv']} |"
        )
    notes = []
    for row in rows:
        if row["namesAdded"] or row["namesMissing"]:
            notes.append(
                f"- {row['file']} vs {row['reference']}: names added {row['namesAdded'][:10]}, "
                f"missing {row['namesMissing'][:10]}"
            )
        if row["colorsAdded"] or row["colorsMissing"]:
            notes.append(
                f"- {row['file']} vs {row['reference']}: colors added {row['colorsAdded'][:10]}, "
                f"missing {row['colorsMissing'][:10]}"
            )
        if row["upMismatch"]:
            notes.append(f"- {row['file']}: {row['upMismatch']}")
        if row["pairCheck"] and row["up"] == "yup":
            notes.append(f"- {row['file']} vs {row['pair']}: {row['pairCheck']}")
    out += [
        "",
        "Names and colors are compared with each fixture's Medium Z-up export (x ref is its triangle "
        "ratio). Colors compare 8-bit sRGB plus 8-bit alpha.",
    ]
    if notes:
        out += ["", *notes]
    return "\n".join(out)


def report_markdown(results: list[dict[str, Any]], tree_limit: int = 300, primitives: bool = False) -> str:
    out = ["# GLB inspection", ""]
    if len(results) > 1:
        out += [comparison_markdown(compare(results)), ""]
    for r in results:
        out += [file_markdown(r, tree_limit, primitives), ""]
    return "\n".join(out)


# --- S1 doc sections --------------------------------------------------------------------------


def s1_sections(results: list[dict[str, Any]]) -> dict[str, str]:
    """Generated blocks for docs/spikes/S1.md (see spike_docs.py)."""
    rows = compare(results)
    colors = distinct_colors(results)
    files = ["| File | Bytes | sha256 | Generator |", "| --- | --- | --- | --- |"]
    for r in results:
        files.append(f"| {r['file']} | {r['bytes']:,} | `{r['sha256'][:16]}` | {r['asset'].get('generator')} |")

    structure = [
        "| File | Nodes (named) | Max depth | Mesh nodes | Meshes | Prims | Prims/mesh min-max | Materials | "
        "Extensions | Node extras |",
        "| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |",
    ]
    for r in results:
        c, ppm = r["counts"], r["primitivesPerMesh"]
        depth = max((n["depth"] for n in r["nodes"]), default=0)
        extras = sorted({k for n in r["nodes"] for k in n["extrasKeys"]})
        structure.append(
            f"| {r['file']} | {c['nodes']} ({c['namedNodes']}) | {depth} | {c['meshNodes']} | {c['meshes']} | "
            f"{c['primitives']} | {ppm['min']}-{ppm['max']} | {c['materials']} | "
            f"{', '.join(r['extensionsUsed']) or 'none'} | {', '.join(extras) or 'none'} |"
        )

    naming = []
    for key, group in groups(results).items():
        ref = reference(group)
        names = [n for n in ref["nodes"] if n["name"]]
        sample = ", ".join(f"`{n['name']}`" + (" (mesh)" if n["mesh"] is not None else "") for n in names[:15])
        more = f" and {len(names) - 15} more" if len(names) > 15 else ""
        mat_names = sorted({m["name"] for m in ref["materials"] if m["name"]})
        naming.append(f"- **{key}** ({ref['file']}): {len(names)} named nodes: {sample}{more}")
        if mat_names:
            naming.append(f"  - material names: {', '.join(f'`{n}`' for n in mat_names[:15])}")
        tree = [
            "  " * (n["depth"] + 1)
            + f"- `{n['name'] or '(unnamed)'}`"
            + (f" mesh {n['mesh']}" if n["mesh"] is not None else "")
            for n in ref["nodes"][:12]
        ]
        naming += ["  - top of the tree:", *tree]
    materials_tbl = [
        f"| File | Material | {reading_headers()} | Name = factor | Alpha | alphaMode | Metal | Rough | Textures "
        "| Prims |",
        "| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |",
    ]
    for r in results:
        if r["nameInfo"]["detail"] not in (None, "medium"):
            continue
        for m in r["materials"][:40]:
            materials_tbl.append(
                f"| {r['file']} | {m['name'] or m['index']} | {reading_cells(m['readings'])} | "
                f"{name_match_summary([m['nameMatchesBaseColor']])} | "
                f"{m['alpha']:.4g} | {m['alphaMode']} | {m['metallic']:.3g} | {m['roughness']:.3g} | "
                f"{', '.join(m['textures']) or 'none'} | {m['primitiveCount']} |"
            )
    materials_tbl += ["", encoding_note()]
    uv = ["| File | Primitives with TEXCOORD_0 | Range (u min, v min) to (u max, v max) |", "| --- | --- | --- |"]
    units = ["| File | Size | Units | Up (name) | Up (contents) | Basis |", "| --- | --- | --- | --- | --- | --- |"]
    for r in results:
        rng = r["uv"]["range"]
        uv.append(
            f"| {r['file']} | {r['uv']['primitivesWithUv']}/{r['uv']['primitives']} | "
            + (f"{_fmt(rng[0], 4)} to {_fmt(rng[1], 4)}" if rng else "none")
            + " |"
        )
        inf = r["inference"]
        size = _fmt(r["bbox"]["size"], 4) if r["bbox"] else ""
        units.append(
            f"| {r['file']} | {size} | {inf['units']} | {inf['filenameUp'] or ''} | {inf['up'] or '?'}"
            + (" **mismatch**" if inf.get("mismatch") else "")
            + f" | {'; '.join(inf['upBasis'] + inf['rootHints'])} |"
        )
    return {
        "files": "\n".join(files),
        "comparison": comparison_markdown(rows).split("\n", 2)[2],
        "structure": "\n".join(structure),
        "naming": "\n".join(naming) or "No files.",
        "materials": "\n".join(materials_tbl),
        "uv": "\n".join(uv),
        "units": "\n".join(units),
        "colors": colors_markdown(colors).split("\n", 2)[2],
    }


# --- CLI --------------------------------------------------------------------------------------


def _jsonable(obj: Any) -> Any:
    if isinstance(obj, set):
        return sorted(obj)
    if isinstance(obj, tuple):
        return list(obj)
    raise TypeError(type(obj))


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("paths", nargs="*")
    ap.add_argument("--json", action="store_true")
    ap.add_argument("--colors", action="store_true")
    ap.add_argument("--primitives", action="store_true")
    ap.add_argument("--tree-limit", type=int, default=300)
    ap.add_argument("--write-docs", action="store_true")
    ap.add_argument("--docs-dir", type=Path, default=None)
    args = ap.parse_args(argv)

    files = collect(args.paths)
    if not files:
        print(
            f"No GLB files found. Put exports in {FIXTURE_GLB_DIR} or {default_cache_dir()}, or pass paths.",
            file=sys.stderr,
        )
        return 1
    results = []
    for f in files:
        try:
            results.append(inspect_file(f))
        except (GlbError, OSError, KeyError, ValueError) as e:
            print(f"error: {f}: {e}", file=sys.stderr)
            return 1

    if args.colors:
        colors = distinct_colors(results)
        if args.json:
            print(json.dumps({"colors": colors, "reservedColorsSnippet": reserved_snippet(colors)}, indent=2))
        else:
            print(colors_markdown(colors))
    elif args.json:
        payload = {"files": results, "comparison": compare(results)}
        print(json.dumps(payload, indent=2, default=_jsonable))
    else:
        print(report_markdown(results, args.tree_limit, args.primitives))

    if args.write_docs:
        from spike_docs import write_s1

        path = write_s1(s1_sections(results), args.docs_dir, command=" ".join(["inspect_glb.py", *(argv or [])]))
        print(f"wrote {path}", file=sys.stderr)
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
