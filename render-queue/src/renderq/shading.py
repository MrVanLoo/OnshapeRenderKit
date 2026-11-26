"""Resolve stage: glTF base colors and booth overrides to PBR material specs for Blender.

The GLB road resolves by color, so every primitive with the same base color gets the same
material. Overrides are keyed by part key, which for now is the glTF node name. Spike S1 may add
the booth's bounding-box hash for unnamed nodes (see shared/glb/GLB.md once it exists).
"""

from __future__ import annotations

import math
from collections.abc import Collection, Mapping, Sequence
from typing import TYPE_CHECKING, Any

from renderq.generated.materials import LIBRARY, MATERIALS_SHA256, Family
from renderq.glb import base_color
from renderq.resolver import RenderTag, Resolution, Resolver, ResolverInput, to_srgb8

if TYPE_CHECKING:
    # Type-only: shading stays standard-library-only at runtime, so student-blender/ can vendor it
    # into Blender's Python, which has no pydantic. Any object with family, tint and level works.
    from renderq.models import MaterialOverride

FAMILIES: dict[str, Family] = {f["id"]: f for f in LIBRARY["families"]}


def color_key(linear_rgba: list[float]) -> str:
    """sRGB8 + alpha8 as hex. render_job.py computes the same key from Blender's imported colors."""
    r, g, b = to_srgb8(linear_rgba)
    a = linear_rgba[3] if len(linear_rgba) > 3 else 1.0
    a8 = min(255, max(0, math.floor(a * 255.0 + 0.5)))
    return f"{r:02x}{g:02x}{b:02x}{a8:02x}"


def _label(family: Family, tint: str | None, level: str | None) -> str:
    parts = [family["label"]]
    t = next((x for x in family["tints"] if x["id"] == tint), None)
    if t is not None and len(family["tints"]) > 1:
        parts.append(t["label"])
    if level is not None and family["levels"]:
        lv = next((x for x in family["levels"] if x["id"] == level), None)
        if lv is not None:
            parts.append(lv["label"])
    return ", ".join(parts)


def spec_from_resolution(res: Resolution, key: str) -> dict[str, Any]:
    fam = FAMILIES[res.family]
    emission = 0.0
    if fam["levels"] and res.level is not None:
        emission = next((lv["emissiveStrength"] for lv in fam["levels"] if lv["id"] == res.level), 0.0)
    return {
        "key": key,
        "family": res.family,
        "tint": res.tint,
        "level": res.level,
        "step": res.step,
        "paletteKey": res.palette_key,
        "label": _label(fam, res.tint, res.level),
        "rgb": list(res.rgb),
        "alpha": res.alpha,
        "pbr": dict(fam["pbr"]),
        "emission": emission,
        "texture": fam["texture"],
    }


def resolve_override(ov: MaterialOverride, part_rgba: list[float], resolver: Resolver) -> Resolution:
    if ov.family not in FAMILIES:
        raise ValueError(f"override names unknown family {ov.family!r}")
    tag = RenderTag(ov.family, ov.tint, ov.level)
    res = resolver.resolve(ResolverInput(base_color_factor=part_rgba, render_tag=tag))
    if res.step != "render_tag":
        raise ValueError(f"override {ov.family}/{ov.tint}/{ov.level} is not a valid family, tint, and level")
    return res


def _part_colors(gltf: dict[str, Any]) -> dict[str, list[float]]:
    """Node name to the base color of its mesh's first primitive (generic glTF, no Onshape rules)."""
    materials = gltf.get("materials", [])
    meshes = gltf.get("meshes", [])
    out: dict[str, list[float]] = {}
    for node in gltf.get("nodes", []):
        name = node.get("name")
        mesh_index = node.get("mesh")
        if name is None or mesh_index is None:
            continue
        prims = meshes[mesh_index].get("primitives", [])
        mat_index = prims[0].get("material") if prims else None
        out[str(name)] = base_color(materials[mat_index] if mat_index is not None else None)
    return out


def resolve_gltf(gltf: dict[str, Any], overrides: Mapping[str, MaterialOverride]) -> dict[str, Any]:
    """Build resolved.json: one spec per distinct base color, plus one per overridden part."""
    resolver = Resolver()
    by_color: dict[str, dict[str, Any]] = {}
    materials = gltf.get("materials", [])
    used: set[int | None] = set()
    for mesh in gltf.get("meshes", []):
        for prim in mesh.get("primitives", []):
            used.add(prim.get("material"))
    for index in sorted(used, key=lambda i: -1 if i is None else i):
        rgba = base_color(materials[index] if index is not None else None)
        key = color_key(rgba)
        if key in by_color:
            continue
        res = resolver.resolve(ResolverInput(base_color_factor=rgba))
        by_color[key] = spec_from_resolution(res, key)

    part_colors = _part_colors(gltf)
    parts: dict[str, dict[str, Any]] = {}
    unmatched: list[str] = []
    for part_key, ov in overrides.items():
        part_rgba = part_colors.get(part_key)
        if part_rgba is None:
            unmatched.append(part_key)
            part_rgba = [0.8, 0.8, 0.8, 1.0]
        res = resolve_override(ov, part_rgba, resolver)
        parts[part_key] = spec_from_resolution(res, f"part:{part_key}") | {"step": "override"}

    fb = resolver.resolve(ResolverInput(base_color_factor=(0.8, 0.8, 0.8, 1.0)))
    return {
        "materialsSha256": MATERIALS_SHA256,
        "byColor": by_color,
        "parts": parts,
        "unmatchedOverrides": unmatched,
        "fallback": spec_from_resolution(fb, "fallback"),
    }


LEGEND_RGB_TOLERANCE = 2
"""sRGB8 steps per channel within which two swatches of one label count as the same color (export
float drift, as in render_job.nearest_key)."""


def _hex(rgb: Sequence[int]) -> str:
    return "#{:02X}{:02X}{:02X}".format(*(int(c) for c in rgb[:3]))


def legend(
    resolved: Mapping[str, Any],
    used_labels: Collection[str] | None = None,
    used_keys: Collection[str] | None = None,
) -> list[dict[str, Any]]:
    """The contact sheet's material legend: one swatch per material that rendered.

    A material is a label plus its swatch color, so the fallback plastic in three different part
    colors gives three swatches; when one label has several swatches, each `text` adds the color's
    hex so they read apart. Colors within LEGEND_RGB_TOLERANCE of each other merge.

    `used_keys` (blender_info.json `materialKeys`: resolved.json spec keys, plus "fallback:<key>"
    for colors Blender found outside resolved.json) keeps exactly the materials that rendered.
    Without it, `used_labels` (`materialCounts`, from older renders) filters by label only.
    """
    specs: list[dict[str, Any]] = list(resolved["byColor"].values()) + list(resolved["parts"].values())
    if used_keys is not None:
        keep = set(used_keys)
        specs = [s for s in specs if s["key"] in keep]
        fb = resolved.get("fallback")
        for key in sorted(k for k in keep if k.startswith("fallback:")):
            if fb is None:
                continue
            hx = key.split(":", 1)[1]
            rgb = [int(hx[i : i + 2], 16) for i in (0, 2, 4)]
            specs.append({**fb, "key": key, "rgb": rgb})
    elif used_labels is not None:
        specs = [s for s in specs if s["label"] in used_labels]

    by_label: dict[str, list[dict[str, Any]]] = {}
    for spec in specs:
        rgb = [int(c) for c in spec["rgb"]]
        swatches = by_label.setdefault(str(spec["label"]), [])
        if any(max(abs(a - b) for a, b in zip(rgb, s["rgb"], strict=True)) <= LEGEND_RGB_TOLERANCE for s in swatches):
            continue
        swatches.append({"label": spec["label"], "rgb": rgb, "step": spec["step"]})
    out: list[dict[str, Any]] = []
    for label in sorted(by_label):
        swatches = sorted(by_label[label], key=lambda s: s["rgb"])
        for s in swatches:
            s["text"] = label if len(swatches) == 1 else f"{label} {_hex(s['rgb'])}"
        out.extend(swatches)
    return out
