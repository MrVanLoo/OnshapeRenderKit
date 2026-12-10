#!/usr/bin/env python3
"""Render Kit codegen.

Reads shared/materials/materials.json, validates it, assigns palette colors, and writes:

  featurescript/src/generated/RenderKitMaterials.fs
  booth/src/generated/materials.ts
  render-queue/src/renderq/generated/materials.py
  shared/materials/palette.md
  shared/materials/palette.svg

Every file starts with a header holding the SHA-256 of materials.json.

  python shared/codegen/gen.py           write the files
  python shared/codegen/gen.py --check   exit 1 if any committed file is stale
  python shared/codegen/gen.py --pin-all freeze every current palette color in materials.json
                                          (run once per Render Prep release, see ADR 0001)
  python shared/codegen/gen.py --check-pins OLD.json
                                          exit 1 if a color pinned in OLD.json moved or vanished

Uses only the standard library plus jsonschema. Runs on Python 3.9+ so it also works with
the macOS system python; the repo targets 3.12.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import re
import sys
from dataclasses import dataclass
from html import escape
from pathlib import Path
from typing import Any, Dict, Iterator, List, Optional, Sequence, Tuple

ROOT = Path(__file__).resolve().parents[2]
MATERIALS = ROOT / "shared" / "materials" / "materials.json"
SCHEMA = ROOT / "shared" / "materials" / "materials.schema.json"
MANIFEST = ROOT / "shared" / "assets" / "manifest.json"

OUT_FS = ROOT / "featurescript" / "src" / "generated" / "RenderKitMaterials.fs"
OUT_TS = ROOT / "booth" / "src" / "generated" / "materials.ts"
OUT_PY = ROOT / "render-queue" / "src" / "renderq" / "generated" / "materials.py"
OUT_MD = ROOT / "shared" / "materials" / "palette.md"
OUT_SVG = ROOT / "shared" / "materials" / "palette.svg"

# FeatureScript std version, pinned 2026-11-25 (docs/adr/0002-featurescript-std-version.md).
# Bump it only as that ADR describes; lint_fs.py keeps every .fs header in step with it.
FS_STD_VERSION = "3132"

Rgb = Tuple[int, int, int]


class LibraryError(Exception):
    pass


# --------------------------------------------------------------------------- loading


def sha256_of(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def load_library(path: Path = MATERIALS) -> Dict[str, Any]:
    with path.open(encoding="utf-8") as f:
        data: Dict[str, Any] = json.load(f)
    return data


def validate_schema(lib: Dict[str, Any]) -> None:
    try:
        import jsonschema
    except ImportError:  # pragma: no cover
        raise LibraryError("jsonschema is not installed. Run: pip install jsonschema")
    with SCHEMA.open(encoding="utf-8") as f:
        schema = json.load(f)
    validator = jsonschema.Draft202012Validator(schema)
    errors = sorted(validator.iter_errors(lib), key=lambda e: list(e.absolute_path))
    if errors:
        lines = []
        for e in errors[:20]:
            where = "/".join(str(p) for p in e.absolute_path) or "(root)"
            lines.append(f"  {where}: {e.message}")
        raise LibraryError("materials.json fails its schema:\n" + "\n".join(lines))


def family_tints(lib: Dict[str, Any], fam: Dict[str, Any]) -> List[Dict[str, Any]]:
    if "tintSet" in fam:
        tints: List[Dict[str, Any]] = lib["tintSets"][fam["tintSet"]]["tints"]
        return tints
    if fam.get("tintMode") == "partColor":
        return []
    own: List[Dict[str, Any]] = fam["tints"]
    return own


def validate_semantics(lib: Dict[str, Any]) -> None:
    errs: List[str] = []
    rules = lib["paletteRules"]
    if rules["minSeparation"] <= 2 * rules["matchTolerance"]:
        errs.append("paletteRules.minSeparation must exceed 2 x matchTolerance, or match windows overlap")

    fam_ids = [f["id"] for f in lib["families"]]
    dupes = sorted({i for i in fam_ids if fam_ids.count(i) > 1})
    if dupes:
        errs.append(f"duplicate family ids: {dupes}")
    families = {f["id"]: f for f in lib["families"]}

    enum_names = ["RenderFamily"]
    for set_id, ts in lib["tintSets"].items():
        enum_names.append(ts["enumName"])
        ids = [t["id"] for t in ts["tints"]]
        if len(ids) != len(set(ids)):
            errs.append(f"tint set {set_id}: duplicate tint ids")
        for t in ts["tints"]:
            if "pin" in t:
                errs.append(f"tint set {set_id}.{t['id']}: pins are not allowed on shared tint sets")

    for fam in lib["families"]:
        fid = fam["id"]
        if "tintSet" in fam and fam["tintSet"] not in lib["tintSets"]:
            errs.append(f"{fid}: unknown tintSet {fam['tintSet']}")
            continue
        tints = family_tints(lib, fam)
        ids = [t["id"] for t in tints]
        if len(ids) != len(set(ids)):
            errs.append(f"{fid}: duplicate tint ids")
        if "tints" in fam:
            if len(fam["tints"]) > 1 and "tintEnumName" not in fam:
                errs.append(f"{fid}: more than one tint needs tintEnumName")
            if len(fam["tints"]) == 1 and "tintEnumName" in fam:
                errs.append(f"{fid}: a single fixed tint gets no enum; drop tintEnumName")
            if "tintEnumName" in fam:
                enum_names.append(fam["tintEnumName"])
        elif "tintEnumName" in fam:
            errs.append(f"{fid}: tintEnumName only applies to a family's own tints")
        levels = fam.get("levels")
        if levels:
            enum_names.append(levels["enumName"])
            lids = [lv["id"] for lv in levels["items"]]
            if len(lids) != len(set(lids)):
                errs.append(f"{fid}: duplicate level ids")
            for t in tints:
                pin = t.get("pin")
                if pin is not None and (not isinstance(pin, dict) or sorted(pin) != sorted(lids)):
                    errs.append(f"{fid}.{t['id']}: a family with levels pins one color per level id")
        else:
            for t in tints:
                if isinstance(t.get("pin"), dict):
                    errs.append(f"{fid}.{t['id']}: per-level pins need levels on the family")

    pins = lib.get("palettePins", {})
    if pins:
        slot_keys = set()
        for fam in lib["families"]:
            if fam.get("tintMode") == "partColor" or "tintSet" in fam and fam["tintSet"] not in lib["tintSets"]:
                continue
            levels = fam.get("levels")
            for t in family_tints(lib, fam):
                for lid in ([lv["id"] for lv in levels["items"]] if levels else [None]):
                    k = slot_key(fam, t, lid)
                    slot_keys.add(k)
                    if k in pins and t.get("pin") is not None:
                        errs.append(f"{k}: pinned both on the tint and in palettePins; keep one")
        for k in sorted(set(pins) - slot_keys):
            errs.append(f"palettePins[{k!r}] is not a palette key (family.tint or family.tint.level)")

    seen = set()
    for name in enum_names:
        if name in seen:
            errs.append(f"enum name {name} is used twice")
        seen.add(name)

    fb = lib["fallback"]
    if fb["family"] not in families:
        errs.append(f"fallback.family {fb['family']} is not a family")
    elif families[fb["family"]].get("tintMode") != "partColor":
        errs.append("fallback.family must have tintMode partColor")
    if fb["transparentFamily"] not in families:
        errs.append(f"fallback.transparentFamily {fb['transparentFamily']} is not a family")
    elif families[fb["transparentFamily"]]["pbr"]["transmission"] <= 0:
        errs.append("fallback.transparentFamily must have transmission > 0")

    for name, fid in lib["onshapeMaterialAliases"].items():
        if fid not in families:
            errs.append(f"onshapeMaterialAliases[{name!r}] -> unknown family {fid}")
        elif families[fid].get("levels"):
            errs.append(f"onshapeMaterialAliases[{name!r}]: a family with levels can't be an alias target")
    for c in lib["knownCotsColors"]:
        if c["family"] not in families:
            errs.append(f"knownCotsColors {c['label']}: unknown family {c['family']}")
        elif families[c["family"]].get("levels"):
            errs.append(f"knownCotsColors {c['label']}: a family with levels can't be a COTS target")
        elif "tint" in c and c["tint"] not in [t["id"] for t in family_tints(lib, families[c["family"]])]:
            errs.append(f"knownCotsColors {c['label']}: unknown tint {c['tint']}")

    if MANIFEST.exists():
        with MANIFEST.open(encoding="utf-8") as f:
            asset_ids = {a["id"] for a in json.load(f).get("assets", [])}
        for fam in lib["families"]:
            if fam["texture"] is not None and fam["texture"] not in asset_ids:
                errs.append(f"{fam['id']}: texture {fam['texture']} is not in shared/assets/manifest.json")

    if errs:
        raise LibraryError("materials.json has problems:\n" + "\n".join("  " + e for e in errs))


# --------------------------------------------------------------------------- palette


@dataclass(frozen=True)
class PaletteEntry:
    key: str
    family: str
    tint: str
    level: Optional[str]
    rgb: Rgb
    nominal: Rgb
    pinned: bool


def cheb(a: Sequence[int], b: Sequence[int]) -> int:
    """Largest per-channel difference."""
    return max(abs(a[0] - b[0]), abs(a[1] - b[1]), abs(a[2] - b[2]))


def nudge_offsets(radius: int) -> List[Rgb]:
    """Every offset within the radius, smallest first. Order is fixed so output is stable."""
    r = range(-radius, radius + 1)
    offs = [(dr, dg, db) for dr in r for dg in r for db in r]
    offs.sort(key=lambda o: (max(abs(o[0]), abs(o[1]), abs(o[2])), abs(o[0]) + abs(o[1]) + abs(o[2]), o))
    return offs


def slot_key(fam: Dict[str, Any], tint: Dict[str, Any], level: Optional[str]) -> str:
    """Palette key: family.tint, or family.tint.level for families with levels."""
    return ".".join(p for p in (fam["id"], tint["id"], level) if p)


def palette_slots(lib: Dict[str, Any]) -> Iterator[Tuple[Dict[str, Any], Dict[str, Any], Optional[str], Optional[Rgb]]]:
    """(family, tint, level id, pin) in library order. A pin comes from the tint's own "pin" or from
    the top-level "palettePins" map (validate_semantics rejects a slot pinned both ways)."""
    pins = lib.get("palettePins", {})
    for fam in lib["families"]:
        levels = fam.get("levels")
        for tint in family_tints(lib, fam):
            pin = tint.get("pin")
            if levels:
                for lv in levels["items"]:
                    p = pin[lv["id"]] if isinstance(pin, dict) else pins.get(slot_key(fam, tint, lv["id"]))
                    yield fam, tint, lv["id"], (tuple(p) if p is not None else None)  # type: ignore[misc]
            else:
                p = pin if isinstance(pin, list) else pins.get(slot_key(fam, tint, None))
                yield fam, tint, None, (tuple(p) if p is not None else None)  # type: ignore[misc]


def assign_palette(lib: Dict[str, Any]) -> List[PaletteEntry]:
    rules = lib["paletteRules"]
    sep, lo, hi, max_nudge = rules["minSeparation"], rules["channelMin"], rules["channelMax"], rules["maxNudge"]
    reserved: List[Rgb] = [tuple(c["rgb"]) for c in lib["reservedColors"]]  # type: ignore[misc]
    taken: List[Rgb] = []
    errs: List[str] = []

    def ok(c: Sequence[int], against: List[Rgb]) -> bool:
        return all(lo <= v <= hi for v in c) and all(cheb(c, o) >= sep for o in against)

    key_of = slot_key

    slots = list(palette_slots(lib))
    result: Dict[str, PaletteEntry] = {}

    # Pinned colors first: they never move.
    for fam, tint, level, pin in slots:
        if pin is None:
            continue
        key = key_of(fam, tint, level)
        if not ok(pin, reserved + taken):
            errs.append(f"{key}: pinned color {list(pin)} breaks the palette rules")
        taken.append(pin)
        result[key] = PaletteEntry(key, fam["id"], tint["id"], level, pin, tuple(tint["rgb"]), True)  # type: ignore[arg-type]

    offsets = nudge_offsets(max_nudge)
    for fam, tint, level, pin in slots:
        if pin is not None:
            continue
        key = key_of(fam, tint, level)
        nominal: Rgb = tuple(tint["rgb"])  # type: ignore[assignment]
        base = tuple(min(hi, max(lo, v)) for v in nominal)
        chosen: Optional[Rgb] = None
        for o in offsets:
            cand = (base[0] + o[0], base[1] + o[1], base[2] + o[2])
            if cheb(cand, nominal) > max_nudge:
                continue
            if ok(cand, reserved + taken):
                chosen = cand
                break
        if chosen is None:
            errs.append(f"{key}: no free palette color within {max_nudge} of {list(nominal)}")
            continue
        taken.append(chosen)
        result[key] = PaletteEntry(key, fam["id"], tint["id"], level, chosen, nominal, False)

    if errs:
        raise LibraryError("palette assignment failed:\n" + "\n".join("  " + e for e in errs))
    # Library order, not assignment order.
    return [result[key_of(f, t, lv)] for f, t, lv, _ in slots]


def check_palette(lib: Dict[str, Any], palette: List[PaletteEntry]) -> None:
    """Independent re-check of the rules on the final palette."""
    rules = lib["paletteRules"]
    reserved = [tuple(c["rgb"]) for c in lib["reservedColors"]]
    for i, a in enumerate(palette):
        assert all(rules["channelMin"] <= v <= rules["channelMax"] for v in a.rgb), a
        assert all(0 < v < 255 for v in a.rgb), a
        assert a.pinned or cheb(a.rgb, a.nominal) <= rules["maxNudge"], a
        for r in reserved:
            assert cheb(a.rgb, r) >= rules["minSeparation"], (a, r)
        for b in palette[i + 1:]:
            assert cheb(a.rgb, b.rgb) >= rules["minSeparation"], (a, b)


# --------------------------------------------------------------------------- normalized model


def normalized(lib: Dict[str, Any], palette: List[PaletteEntry], digest: str) -> Dict[str, Any]:
    """The library as both runtimes see it: tint sets expanded, defaults filled in."""
    fams = []
    for fam in lib["families"]:
        levels = fam.get("levels")
        fams.append({
            "id": fam["id"],
            "label": fam["label"],
            "onshapeMaterial": {
                "name": fam["onshapeMaterial"]["name"],
                "densityGPerCm3": fam["onshapeMaterial"]["density_g_cm3"],
                "verified": fam["onshapeMaterial"]["verified"],
            },
            "pbr": {
                "metalness": float(fam["pbr"]["metalness"]),
                "roughness": float(fam["pbr"]["roughness"]),
                "clearcoat": float(fam["pbr"]["clearcoat"]),
                "clearcoatRoughness": float(fam["pbr"]["clearcoatRoughness"]),
                "anisotropy": float(fam["pbr"]["anisotropy"]),
                "transmission": float(fam["pbr"]["transmission"]),
                "ior": float(fam["pbr"]["ior"]),
                "sheen": float(fam["pbr"].get("sheen", 0.0)),
                "sheenRoughness": float(fam["pbr"].get("sheenRoughness", 0.0)),
            },
            "texture": fam["texture"],
            "viewportAlpha": float(fam.get("viewportAlpha", 1.0)),
            "tintMode": fam.get("tintMode", "palette"),
            "tintSet": fam.get("tintSet"),
            "tints": [{"id": t["id"], "label": t["label"], "rgb": list(t["rgb"])} for t in family_tints(lib, fam)],
            "levels": (
                [{"id": lv["id"], "label": lv["label"], "emissiveStrength": float(lv["emissiveStrength"])}
                 for lv in levels["items"]] if levels else None
            ),
        })
    return {
        "schemaVersion": lib["schemaVersion"],
        "sha256": digest,
        "paletteRules": dict(lib["paletteRules"]),
        "families": fams,
        "palette": [
            {"key": p.key, "family": p.family, "tint": p.tint, "level": p.level,
             "rgb": list(p.rgb), "nominal": list(p.nominal)}
            for p in palette
        ],
        "onshapeMaterialAliases": dict(lib["onshapeMaterialAliases"]),
        "knownCotsColors": [
            {"vendor": c["vendor"], "label": c["label"], "rgb": list(c["rgb"]), "family": c["family"],
             "tint": c.get("tint")}
            for c in lib["knownCotsColors"]
        ],
        "reservedColors": [{"label": c["label"], "rgb": list(c["rgb"])} for c in lib["reservedColors"]],
        "fallback": dict(lib["fallback"]),
    }


# --------------------------------------------------------------------------- emitters


def header_lines(digest: str) -> List[str]:
    return [
        "GENERATED by shared/codegen/gen.py. Do not edit.",
        "Edit shared/materials/materials.json and run: python shared/codegen/gen.py",
        f"materials.json sha256: {digest}",
    ]


def compact_json(value: Any, indent: int = 2) -> str:
    """json.dumps with lists of numbers kept on one line."""
    text = json.dumps(value, indent=indent, ensure_ascii=False)
    return re.sub(
        r"\[\s+(-?[\d.eE+-]+(?:,\s+-?[\d.eE+-]+)*)\s+\]",
        lambda m: "[" + ", ".join(x.strip() for x in m.group(1).split(",")) + "]",
        text,
    )


def emit_fs(model: Dict[str, Any], digest: str) -> str:
    L: List[str] = [f"FeatureScript {FS_STD_VERSION};"]
    L += ["// " + h for h in header_lines(digest)]
    L.append("// FeatureScript can't run locally. This file is unverified until Phase 2 pastes it into Onshape.")
    L.append(f'import(path : "onshape/std/common.fs", version : "{FS_STD_VERSION}.0");')
    L.append("")
    L.append(f"export const RENDER_KIT_SCHEMA_VERSION = {model['schemaVersion']};")
    L.append(f'export const RENDER_KIT_MATERIALS_SHA256 = "{digest}";')
    L.append("")

    def enum(name: str, items: List[Tuple[str, str]], doc: str) -> None:
        L.append(f"/** {doc} */")
        L.append(f"export enum {name}")
        L.append("{")
        for i, (value, label) in enumerate(items):
            L.append(f'    annotation {{ "Name" : {json.dumps(label)} }}')
            L.append(f"    {value}" + ("," if i < len(items) - 1 else ""))
        L.append("}")
        L.append("")

    fams = model["families"]
    enum("RenderFamily", [(f["id"].upper(), f["label"]) for f in fams], "Render material families, in library order.")

    lib_sets: Dict[str, Tuple[str, List[Dict[str, Any]]]] = {}
    tint_enum_of: Dict[str, Optional[str]] = {}
    level_enum_of: Dict[str, Optional[str]] = {}
    raw = model["_raw"]
    for set_id, ts in raw["tintSets"].items():
        lib_sets[set_id] = (ts["enumName"], ts["tints"])
        enum(ts["enumName"], [(t["id"].upper(), t["label"]) for t in ts["tints"]], f"Shared tint set {set_id}.")
    for rf in raw["families"]:
        fid = rf["id"]
        if "tintSet" in rf:
            tint_enum_of[fid] = lib_sets[rf["tintSet"]][0]
        elif "tintEnumName" in rf:
            tint_enum_of[fid] = rf["tintEnumName"]
            enum(rf["tintEnumName"], [(t["id"].upper(), t["label"]) for t in rf["tints"]], f"Tints for {fid}.")
        else:
            tint_enum_of[fid] = None
        if rf.get("levels"):
            level_enum_of[fid] = rf["levels"]["enumName"]
            enum(rf["levels"]["enumName"], [(lv["id"].upper(), lv["label"]) for lv in rf["levels"]["items"]],
                 f"Levels for {fid}.")
        else:
            level_enum_of[fid] = None

    # Render Material shows one parameter per tint or level enum. Families that share an enum
    # (PLA, PETG, TPU share PrintColor) share the parameter, so the color survives a family switch.
    def param_of(enum_name: Optional[str]) -> str:
        return fs_param_name(enum_name) if enum_name else ""

    enum_order: List[str] = []
    families_of_enum: Dict[str, List[str]] = {}
    enum_kind: Dict[str, str] = {}
    for rf in raw["families"]:
        for ename, kind in ((tint_enum_of[rf["id"]], "tint"), (level_enum_of[rf["id"]], "level")):
            if not ename:
                continue
            if ename not in families_of_enum:
                enum_order.append(ename)
                families_of_enum[ename] = []
                enum_kind[ename] = kind
            families_of_enum[ename].append(rf["id"])

    L.append("/**")
    L.append(" * Family facts Render Material needs. tintEnum and levelEnum name the enum shown for the family;")
    L.append(" * tintParam and levelParam name the Render Material parameter that holds it (\"\" when none).")
    L.append(" */")
    L.append("export const RENDER_FAMILIES = {")
    for i, f in enumerate(fams):
        fixed = f["tints"][0]["id"] if len(f["tints"]) == 1 else ""
        alpha = f["viewportAlpha"]
        L.append(f"        RenderFamily.{f['id'].upper()} : {{")
        L.append(f'            "id" : "{f["id"]}",')
        L.append(f'            "label" : {json.dumps(f["label"])},')
        L.append(f'            "materialName" : {json.dumps(f["onshapeMaterial"]["name"])},')
        L.append(f'            "density" : {f["onshapeMaterial"]["densityGPerCm3"]} * gram / centimeter ^ 3,')
        L.append(f'            "alpha" : {alpha},')
        L.append(f'            "transmissive" : {"true" if f["pbr"]["transmission"] > 0 else "false"},')
        L.append(f'            "usesPartColor" : {"true" if f["tintMode"] == "partColor" else "false"},')
        L.append(f'            "tintEnum" : "{tint_enum_of[f["id"]] or ""}",')
        L.append(f'            "tintParam" : "{param_of(tint_enum_of[f["id"]])}",')
        L.append(f'            "fixedTint" : "{fixed}",')
        L.append(f'            "levelEnum" : "{level_enum_of[f["id"]] or ""}",')
        L.append(f'            "levelParam" : "{param_of(level_enum_of[f["id"]])}"')
        L.append("        }" + ("," if i < len(fams) - 1 else ""))
    L.append("    };")
    L.append("")

    L.append("/**")
    L.append(" * Conditional tint and level parameters for Render Material. Call it from the precondition after")
    L.append(" * definition.family. Each enum gets one parameter, shown only for the families that use it.")
    L.append(" */")
    L.append("// CONFIRMED in Onshape 2026-12-09 (std 3132): annotated parameters inside an exported predicate called from a precondition.")
    L.append("export predicate renderTintParameters(definition is map)")
    L.append("{")
    for ename in enum_order:
        cond = " || ".join(f"definition.family == RenderFamily.{fid.upper()}" for fid in families_of_enum[ename])
        label = "Brightness" if enum_kind[ename] == "level" else "Color"
        L.append(f"    if ({cond})")
        L.append("    {")
        L.append(f'        annotation {{ "Name" : "{label}", "UIHint" : UIHint.REMEMBER_PREVIOUS_VALUE }}')
        L.append(f"        definition.{fs_param_name(ename)} is {ename};")
        L.append("    }")
    L.append("}")
    L.append("")

    L.append("/** Tint and level enum values to their library ids. */")
    L.append("export const RENDER_TINT_IDS = {")
    pairs: List[str] = []
    for set_id, (ename, tints) in lib_sets.items():
        pairs += [f'        {ename}.{t["id"].upper()} : "{t["id"]}"' for t in tints]
    for rf in raw["families"]:
        if "tintEnumName" in rf:
            pairs += [f'        {rf["tintEnumName"]}.{t["id"].upper()} : "{t["id"]}"' for t in rf["tints"]]
        if rf.get("levels"):
            pairs += [f'        {rf["levels"]["enumName"]}.{lv["id"].upper()} : "{lv["id"]}"'
                      for lv in rf["levels"]["items"]]
    L.append(",\n".join(pairs))
    L.append("    };")
    L.append("")

    L.append('/** Palette colors as 8-bit sRGB, keyed "family.tint" or "family.tint.level". */')
    L.append("export const RENDER_PALETTE = {")
    pal = model["palette"]
    for i, p in enumerate(pal):
        r, g, b = p["rgb"]
        L.append(f'        "{p["key"]}" : [{r}, {g}, {b}]' + ("," if i < len(pal) - 1 else ""))
    L.append("    };")
    L.append("")

    swatch_rows = fs_swatch_rows(model, tint_enum_of, level_enum_of)

    L.append("/**")
    L.append(' * Display names for feature names, keyed like RENDER_PALETTE ("family.tint[.level]"), plus the bare')
    L.append(" * family id for families that keep the part's own color. Example: \"Aluminum, anodized red\".")
    L.append(" */")
    L.append("export const RENDER_DISPLAY_NAMES = {")
    names = [(sw["key"], sw["displayName"]) for row in swatch_rows for sw in row["swatches"]]
    for i, (key, name) in enumerate(names):
        L.append(f'        "{key}" : {json.dumps(name)}' + ("," if i < len(names) - 1 else ""))
    L.append("    };")
    L.append("")

    L.append("/**")
    L.append(" * One row per family in library order, one swatch per tint (times level), for SwatchBoard.fs.")
    L.append(" * Each swatch's definition holds the Render Material parameters that pick it; add \"parts\".")
    L.append(" */")
    L.append("export const RENDER_SWATCH_ROWS = [")
    for i, row in enumerate(swatch_rows):
        L.append("        {")
        L.append(f'            "family" : "{row["family"]}",')
        L.append(f'            "label" : {json.dumps(row["label"])},')
        L.append('            "swatches" : [')
        sws = row["swatches"]
        for j, sw in enumerate(sws):
            defn = ", ".join(f'"{k}" : {v}' for k, v in sw["definition"])
            L.append(f'                {{ "key" : "{sw["key"]}", "definition" : {{ {defn} }} }}'
                     + ("," if j < len(sws) - 1 else ""))
        L.append("            ]")
        L.append("        }" + ("," if i < len(swatch_rows) - 1 else ""))
    L.append("    ];")
    L.append("")
    return "\n".join(L)


def fs_param_name(enum_name: str) -> str:
    """Render Material parameter name for a tint or level enum: PrintColor -> printColor."""
    return enum_name[0].lower() + enum_name[1:]


FS_RESERVED_PARAMS = {"parts", "family", "setMaterial"}


def fs_display_name(fam: Dict[str, Any], tint: Optional[Dict[str, Any]], level: Optional[Dict[str, Any]]) -> str:
    """"Aluminum, anodized red"; a single-tint family is just its label; levels add ", medium"."""
    if tint is None or (len(fam["tints"]) == 1 and not fam["levels"]):
        return str(fam["label"])
    name = f'{fam["label"]} {tint["label"].lower()}'
    if level is not None:
        name += f', {level["label"].lower()}'
    return name


def fs_swatch_rows(
    model: Dict[str, Any], tint_enum_of: Dict[str, Optional[str]], level_enum_of: Dict[str, Optional[str]]
) -> List[Dict[str, Any]]:
    """Every family/tint(/level) choice Render Material can make, with the FeatureScript parameters for it."""
    palette_keys = {p["key"] for p in model["palette"]}
    rows: List[Dict[str, Any]] = []
    for fam in model["families"]:
        fid = fam["id"]
        tenum, lenum = tint_enum_of[fid], level_enum_of[fid]
        for enum_name in (tenum, lenum):
            if enum_name and fs_param_name(enum_name) in FS_RESERVED_PARAMS:
                raise LibraryError(f"enum name {enum_name} collides with a Render Material parameter")
        base: List[Tuple[str, str]] = [("family", f"RenderFamily.{fid.upper()}")]
        swatches: List[Dict[str, Any]] = []
        if fam["tintMode"] == "partColor":
            swatches.append({"key": fid, "displayName": fs_display_name(fam, None, None), "definition": base})
        else:
            for tint in fam["tints"]:
                for level in fam["levels"] or [None]:
                    defn = list(base)
                    key = f"{fid}.{tint['id']}"
                    if tenum:
                        defn.append((fs_param_name(tenum), f"{tenum}.{tint['id'].upper()}"))
                    if level is not None:
                        if not lenum:
                            raise LibraryError(f"family {fid} has levels but no level enum")
                        defn.append((fs_param_name(lenum), f"{lenum}.{level['id'].upper()}"))
                        key += f".{level['id']}"
                    if key not in palette_keys:
                        raise LibraryError(f"swatch {key} has no palette entry")
                    swatches.append({"key": key, "displayName": fs_display_name(fam, tint, level), "definition": defn})
        rows.append({"family": fid, "label": fam["label"], "swatches": swatches})
    return rows


TS_TYPES = """\
export type Rgb = readonly [number, number, number];
/** How a glTF baseColorFactor is read: shared/resolver/RESOLVER.md, "Color encoding". */
export type ColorEncoding = 'linear' | 'srgb-in-linear';

export interface Pbr {
  readonly metalness: number;
  readonly roughness: number;
  readonly clearcoat: number;
  readonly clearcoatRoughness: number;
  readonly anisotropy: number;
  readonly transmission: number;
  readonly ior: number;
  readonly sheen: number;
  readonly sheenRoughness: number;
}

export interface Tint {
  readonly id: string;
  readonly label: string;
  readonly rgb: Rgb;
}

export interface Level {
  readonly id: string;
  readonly label: string;
  readonly emissiveStrength: number;
}

export interface Family {
  readonly id: string;
  readonly label: string;
  readonly onshapeMaterial: { readonly name: string; readonly densityGPerCm3: number; readonly verified: boolean };
  readonly pbr: Pbr;
  readonly texture: string | null;
  readonly viewportAlpha: number;
  readonly tintMode: 'palette' | 'partColor';
  readonly tintSet: string | null;
  readonly tints: readonly Tint[];
  readonly levels: readonly Level[] | null;
}

export interface PaletteEntry {
  readonly key: string;
  readonly family: string;
  readonly tint: string;
  readonly level: string | null;
  readonly rgb: Rgb;
  readonly nominal: Rgb;
}

export interface CotsColor {
  readonly vendor: string;
  readonly label: string;
  readonly rgb: Rgb;
  readonly family: string;
  readonly tint: string | null;
}

export interface PaletteRules {
  readonly matchTolerance: number;
  readonly minSeparation: number;
  readonly channelMin: number;
  readonly channelMax: number;
  readonly maxNudge: number;
  readonly colorEncoding: ColorEncoding;
}

export interface MaterialLibrary {
  readonly schemaVersion: number;
  readonly sha256: string;
  readonly paletteRules: PaletteRules;
  readonly families: readonly Family[];
  readonly palette: readonly PaletteEntry[];
  readonly onshapeMaterialAliases: Readonly<Record<string, string>>;
  readonly knownCotsColors: readonly CotsColor[];
  readonly reservedColors: readonly { readonly label: string; readonly rgb: Rgb }[];
  readonly fallback: { readonly family: string; readonly transparentFamily: string };
}
"""


def public_model(model: Dict[str, Any]) -> Dict[str, Any]:
    return {k: v for k, v in model.items() if not k.startswith("_")}


def emit_ts(model: Dict[str, Any], digest: str) -> str:
    L = ["// " + h for h in header_lines(digest)]
    L.append("/* eslint-disable */")
    L.append("")
    L.append(TS_TYPES)
    L.append(f"export const MATERIALS_SHA256 = '{digest}';")
    L.append("")
    L.append("export const LIBRARY: MaterialLibrary = " + compact_json(public_model(model)) + ";")
    L.append("")
    L.append("export const PALETTE: readonly PaletteEntry[] = LIBRARY.palette;")
    L.append("")
    return "\n".join(L)


def py_literal(value: Any, indent: int = 0) -> str:
    pad = " " * indent
    inner = " " * (indent + 4)
    if value is None:
        return "None"
    if value is True:
        return "True"
    if value is False:
        return "False"
    if isinstance(value, (int, float)):
        return repr(value)
    if isinstance(value, str):
        return json.dumps(value, ensure_ascii=False)
    if isinstance(value, list):
        if not value:
            return "[]"
        if all(isinstance(v, (int, float)) and not isinstance(v, bool) for v in value):
            return "[" + ", ".join(repr(v) for v in value) + "]"
        return "[\n" + "".join(f"{inner}{py_literal(v, indent + 4)},\n" for v in value) + pad + "]"
    if isinstance(value, dict):
        if not value:
            return "{}"
        return "{\n" + "".join(
            f"{inner}{json.dumps(k)}: {py_literal(v, indent + 4)},\n" for k, v in value.items()
        ) + pad + "}"
    raise TypeError(type(value))


PY_TYPES = '''\
ColorEncoding = Literal["linear", "srgb-in-linear"]
"""How a glTF baseColorFactor is read: shared/resolver/RESOLVER.md, "Color encoding"."""


class Pbr(TypedDict):
    metalness: float
    roughness: float
    clearcoat: float
    clearcoatRoughness: float
    anisotropy: float
    transmission: float
    ior: float
    sheen: float
    sheenRoughness: float


class Tint(TypedDict):
    id: str
    label: str
    rgb: list[int]


class Level(TypedDict):
    id: str
    label: str
    emissiveStrength: float


class OnshapeMaterial(TypedDict):
    name: str
    densityGPerCm3: float
    verified: bool


class Family(TypedDict):
    id: str
    label: str
    onshapeMaterial: OnshapeMaterial
    pbr: Pbr
    texture: str | None
    viewportAlpha: float
    tintMode: str
    tintSet: str | None
    tints: list[Tint]
    levels: list[Level] | None


class PaletteEntry(TypedDict):
    key: str
    family: str
    tint: str
    level: str | None
    rgb: list[int]
    nominal: list[int]


class CotsColor(TypedDict):
    vendor: str
    label: str
    rgb: list[int]
    family: str
    tint: str | None


class ReservedColor(TypedDict):
    label: str
    rgb: list[int]


class PaletteRules(TypedDict):
    matchTolerance: int
    minSeparation: int
    channelMin: int
    channelMax: int
    maxNudge: int
    colorEncoding: ColorEncoding


class Fallback(TypedDict):
    family: str
    transparentFamily: str


class MaterialLibrary(TypedDict):
    schemaVersion: int
    sha256: str
    paletteRules: PaletteRules
    families: list[Family]
    palette: list[PaletteEntry]
    onshapeMaterialAliases: dict[str, str]
    knownCotsColors: list[CotsColor]
    reservedColors: list[ReservedColor]
    fallback: Fallback
'''


def emit_py(model: Dict[str, Any], digest: str) -> str:
    L = ["# " + h for h in header_lines(digest)]
    L.append('"""Material library constants for renderq. Generated; do not edit."""')
    L.append("")
    L.append("from __future__ import annotations")
    L.append("")
    L.append("from typing import Final, Literal, TypedDict")
    L.append("")
    L.append("")
    L.append(PY_TYPES)
    L.append("")
    L.append(f'MATERIALS_SHA256: Final = "{digest}"')
    L.append("")
    L.append("LIBRARY: Final[MaterialLibrary] = " + py_literal(public_model(model)))
    L.append("")
    L.append('PALETTE: Final[list[PaletteEntry]] = LIBRARY["palette"]')
    L.append("")
    return "\n".join(L)


def hexcode(rgb: Sequence[int]) -> str:
    return "#{:02X}{:02X}{:02X}".format(*rgb)


def emit_md(model: Dict[str, Any], digest: str) -> str:
    L = ["<!-- " + h + " -->" for h in header_lines(digest)]
    L.append("")
    L.append("# Render Kit palette")
    L.append("")
    L.append("Each family and tint pair has its own exact color. Render Material sets that color on the part,")
    L.append("and both renderers recognize the material from it. The swatch sheet is `palette.svg`.")
    L.append("")
    rules = model["paletteRules"]
    L.append(f"Rules: every color is at least {rules['minSeparation']} apart in some channel from every other,")
    L.append(f"channels stay within {rules['channelMin']} to {rules['channelMax']}, the resolver matches within")
    L.append(f"±{rules['matchTolerance']} per channel, and no color moves more than {rules['maxNudge']} from its nominal tint.")
    L.append("")
    labels = {f["id"]: f for f in model["families"]}
    L.append("| Key | Family | Tint | Level | Palette RGB | Hex | Nominal RGB |")
    L.append("| --- | --- | --- | --- | --- | --- | --- |")
    for p in model["palette"]:
        fam = labels[p["family"]]
        tint = next(t for t in fam["tints"] if t["id"] == p["tint"])
        level = ""
        if p["level"] and fam["levels"]:
            level = next(lv["label"] for lv in fam["levels"] if lv["id"] == p["level"])
        L.append(
            f"| `{p['key']}` | {fam['label']} | {tint['label']} | {level} | "
            f"{', '.join(map(str, p['rgb']))} | `{hexcode(p['rgb'])}` | {', '.join(map(str, p['nominal']))} |"
        )
    L.append("")
    satin = [f for f in model["families"] if f["tintMode"] == "partColor"]
    for f in satin:
        L.append(f"{f['label']} (`{f['id']}`) takes the part's own color and has no palette entries.")
    L.append("")
    return "\n".join(L)


def emit_svg(model: Dict[str, Any], digest: str) -> str:
    sw, gap, label_w, row_h, pad = 44, 6, 230, 70, 20
    rows: List[Tuple[Dict[str, Any], List[Dict[str, Any]]]] = []
    for f in model["families"]:
        entries = [p for p in model["palette"] if p["family"] == f["id"]]
        rows.append((f, entries))
    max_cols = max(len(e) for _, e in rows) or 1
    width = pad * 2 + label_w + max_cols * (sw + gap)
    height = pad * 2 + 40 + len(rows) * row_h
    out = ["<!-- " + h + " -->" for h in header_lines(digest)]
    out.append(
        f'<svg xmlns="http://www.w3.org/2000/svg" width="{width}" height="{height}" '
        f'viewBox="0 0 {width} {height}" font-family="Helvetica, Arial, sans-serif">'
    )
    out.append(f'  <rect width="{width}" height="{height}" fill="#ffffff"/>')
    out.append(f'  <text x="{pad}" y="{pad + 20}" font-size="20" font-weight="bold">Render Kit palette</text>')
    y = pad + 40
    for f, entries in rows:
        out.append(f'  <text x="{pad}" y="{y + 26}" font-size="13" font-weight="bold">{escape(f["label"])}</text>')
        out.append(f'  <text x="{pad}" y="{y + 42}" font-size="10" fill="#555555">{escape(f["id"])}</text>')
        if not entries:
            out.append(
                f'  <text x="{pad + label_w}" y="{y + 26}" font-size="11" fill="#555555">'
                "Takes the part's own color</text>"
            )
        tint_labels = {t["id"]: t["label"] for t in f["tints"]}
        for i, p in enumerate(entries):
            x = pad + label_w + i * (sw + gap)
            out.append(
                f'  <rect x="{x}" y="{y + 4}" width="{sw}" height="{sw}" rx="4" fill="{hexcode(p["rgb"])}" '
                f'stroke="#999999" stroke-width="0.5"><title>{escape(p["key"])} {hexcode(p["rgb"])}</title></rect>'
            )
            short = tint_labels[p["tint"]]
            if p["level"]:
                short = short + " " + p["level"][0].upper()
            out.append(
                f'  <text x="{x + sw / 2}" y="{y + sw + 16}" font-size="8" text-anchor="middle">{escape(short[:12])}</text>'
            )
        y += row_h
    out.append("</svg>")
    out.append("")
    return "\n".join(out)


# --------------------------------------------------------------------------- main


# --------------------------------------------------------------------------- pins


def effective_pins(lib: Dict[str, Any]) -> Dict[str, Rgb]:
    """Every pinned palette color, by key, whichever way it was pinned."""
    return {slot_key(f, t, lv): pin for f, t, lv, pin in palette_slots(lib) if pin is not None}


def check_pins(old_lib: Dict[str, Any], new_lib: Dict[str, Any]) -> List[str]:
    """Problems if any color pinned in old_lib moved or disappeared in new_lib. Pins are a promise to
    students: their parts and GLBs already carry these exact colors."""
    old, new = effective_pins(old_lib), effective_pins(new_lib)
    errs = []
    for k, rgb in sorted(old.items()):
        if k not in new:
            errs.append(f"{k}: was pinned to {list(rgb)} and is no longer pinned")
        elif new[k] != rgb:
            errs.append(f"{k}: pinned color changed from {list(rgb)} to {list(new[k])}")
    return errs


def pins_block(pins: Dict[str, Rgb], indent: str = "  ") -> str:
    """The "palettePins" member, one key per line, in the house style of materials.json."""
    lines = [f'{indent}"palettePins": {{']
    items = list(pins.items())
    for i, (k, rgb) in enumerate(items):
        comma = "," if i < len(items) - 1 else ""
        lines.append(f'{indent}  "{k}": [{rgb[0]}, {rgb[1]}, {rgb[2]}]{comma}')
    lines.append(f"{indent}}}")
    return "\n".join(lines)


def pin_all(path: Path = MATERIALS) -> Tuple[int, int]:
    """Write every current palette color into materials.json "palettePins". Edits the text so the
    rest of the file keeps its hand formatting. Returns (newly pinned, total pinned)."""
    lib = load_library(path)
    validate_schema(lib)
    validate_semantics(lib)
    palette = assign_palette(lib)
    check_palette(lib, palette)
    already = effective_pins(lib)
    tint_pinned = {k for k in already if k not in lib.get("palettePins", {})}
    # Library order; slots pinned on the tint itself stay there.
    pins: Dict[str, Rgb] = {p.key: p.rgb for p in palette if p.key not in tint_pinned}
    text = path.read_text(encoding="utf-8")
    block = pins_block(pins)
    m = re.search(r'^(\s*)"palettePins"\s*:\s*\{[^{}]*\}', text, flags=re.M)
    if m:
        text = text[: m.start()] + block + text[m.end():]
    else:
        end = text.rstrip().rfind("}")
        body = text[:end].rstrip()
        text = body + ",\n" + block + "\n}\n"
    reparsed = json.loads(text)
    if {k: tuple(v) for k, v in reparsed["palettePins"].items()} != pins:
        raise LibraryError("pin_all: rewritten materials.json did not round-trip")
    path.write_text(text, encoding="utf-8")
    return len(pins) + len(tint_pinned) - len(already), len(pins) + len(tint_pinned)


def build(path: Path = MATERIALS) -> Dict[Path, str]:
    lib = load_library(path)
    validate_schema(lib)
    validate_semantics(lib)
    palette = assign_palette(lib)
    check_palette(lib, palette)
    digest = sha256_of(path)
    model = normalized(lib, palette, digest)
    model["_raw"] = lib
    return {
        OUT_FS: emit_fs(model, digest),
        OUT_TS: emit_ts(model, digest),
        OUT_PY: emit_py(model, digest),
        OUT_MD: emit_md(model, digest),
        OUT_SVG: emit_svg(model, digest),
    }


def main(argv: Optional[List[str]] = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--check", action="store_true", help="fail if any generated file is stale")
    ap.add_argument("--pin-all", action="store_true",
                    help="freeze every current palette color in materials.json, then regenerate")
    ap.add_argument("--check-pins", metavar="OLD_JSON", type=Path,
                    help="fail if a color pinned in OLD_JSON (an earlier materials.json) moved or vanished")
    args = ap.parse_args(argv)
    if args.check_pins is not None:
        try:
            old_lib = json.loads(args.check_pins.read_text(encoding="utf-8"))
            problems = check_pins(old_lib, load_library())
        except (OSError, ValueError, LibraryError) as e:
            print(f"gen.py --check-pins: {e}", file=sys.stderr)
            return 2
        if problems:
            print("gen.py --check-pins: pinned palette colors changed. Students' parts already carry", file=sys.stderr)
            print("these colors; add a new tint instead of moving a pinned one.", file=sys.stderr)
            for p in problems:
                print(f"  {p}", file=sys.stderr)
            return 1
        print(f"gen.py --check-pins: {len(effective_pins(old_lib))} pinned color(s) unchanged")
        return 0
    if args.pin_all:
        try:
            added, total = pin_all()
        except LibraryError as e:
            print(f"gen.py: {e}", file=sys.stderr)
            return 2
        print(f"pinned {added} new palette color(s); {total} pinned in all")
    try:
        files = build()
    except LibraryError as e:
        print(f"gen.py: {e}", file=sys.stderr)
        return 2
    stale = []
    for path, text in files.items():
        rel = path.relative_to(ROOT)
        current = path.read_text(encoding="utf-8") if path.exists() else None
        if current == text:
            continue
        if args.check:
            stale.append(str(rel))
        else:
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(text, encoding="utf-8")
            print(f"wrote {rel}")
    if stale:
        print("gen.py --check: stale generated files (run python shared/codegen/gen.py):", file=sys.stderr)
        for s in stale:
            print(f"  {s}", file=sys.stderr)
        return 1
    if args.check:
        print("gen.py --check: generated files are up to date")
    return 0


if __name__ == "__main__":
    sys.exit(main())
