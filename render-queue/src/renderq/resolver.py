"""Material resolver. Spec: shared/resolver/RESOLVER.md. Must pass shared/resolver/vectors/."""

from __future__ import annotations

import math
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any, Literal, get_args

from renderq.generated.materials import (
    LIBRARY,
    ColorEncoding,
    CotsColor,
    Family,
    MaterialLibrary,
    PaletteEntry,
)

Step = Literal["render_tag", "palette", "material_alias", "cots_color", "fallback"]
Rgb = tuple[int, int, int]

COLOR_ENCODINGS: tuple[ColorEncoding, ...] = get_args(ColorEncoding)


@dataclass(frozen=True)
class RenderTag:
    family: str
    tint: str | None = None
    level: str | None = None


@dataclass(frozen=True)
class ResolverInput:
    base_color_factor: Sequence[float] = (1.0, 1.0, 1.0, 1.0)
    render_tag: RenderTag | None = None
    onshape_material: str | None = None


@dataclass(frozen=True)
class Resolution:
    family: str
    tint: str | None
    level: str | None
    step: Step
    palette_key: str | None
    rgb: Rgb
    alpha: float
    notes: tuple[str, ...] = field(default=())


def linear_to_srgb8(value: float) -> int:
    lin = min(1.0, max(0.0, value))
    s = 12.92 * lin if lin <= 0.0031308 else 1.055 * math.pow(lin, 1.0 / 2.4) - 0.055
    return min(255, max(0, math.floor(s * 255.0 + 0.5)))


def to_srgb8(linear: Sequence[float]) -> Rgb:
    return (linear_to_srgb8(linear[0]), linear_to_srgb8(linear[1]), linear_to_srgb8(linear[2]))


def unit_to_8bit(value: float) -> int:
    """A float that is already sRGB / 255: clamp, scale, round half up. No curve."""
    return min(255, max(0, math.floor(min(1.0, max(0.0, value)) * 255.0 + 0.5)))


def part_color(base_color_factor: Sequence[float], encoding: ColorEncoding) -> Rgb:
    """The part's 8-bit sRGB color from baseColorFactor, read per paletteRules.colorEncoding.

    "linear" follows the glTF spec (linear floats, converted). "srgb-in-linear" reads the floats as
    8-bit sRGB / 255, which is what Onshape may write (docs/spikes/S1.md, Skadis board).
    """
    bcf = base_color_factor
    if encoding == "linear":
        return to_srgb8(bcf)
    if encoding == "srgb-in-linear":
        return (unit_to_8bit(bcf[0]), unit_to_8bit(bcf[1]), unit_to_8bit(bcf[2]))
    raise ValueError(f"unknown colorEncoding {encoding!r}, expected one of {COLOR_ENCODINGS}")


def srgb8_to_factor(value: int, encoding: ColorEncoding | None = None) -> float:
    """Inverse of part_color for one channel: the baseColorFactor float an export carries for 8-bit
    ``value`` (linear, or value / 255 for "srgb-in-linear"). Defaults to the library's encoding, so
    test GLBs follow paletteRules.colorEncoding."""
    enc = encoding if encoding is not None else LIBRARY["paletteRules"]["colorEncoding"]
    if enc == "srgb-in-linear":
        return value / 255.0
    if enc == "linear":
        s = value / 255.0
        return s / 12.92 if s <= 0.04045 else ((s + 0.055) / 1.055) ** 2.4
    raise ValueError(f"unknown colorEncoding {enc!r}, expected one of {COLOR_ENCODINGS}")


def is_transparent(alpha: float) -> bool:
    return math.floor(alpha * 255.0 + 0.5) < 255


def dist(a: Sequence[int], b: Sequence[int]) -> int:
    return max(abs(a[0] - b[0]), abs(a[1] - b[1]), abs(a[2] - b[2]))


def _rgb(values: Sequence[int]) -> Rgb:
    return (int(values[0]), int(values[1]), int(values[2]))


class Resolver:
    def __init__(self, library: MaterialLibrary = LIBRARY, color_encoding: ColorEncoding | None = None) -> None:
        self.lib = library
        self.families: dict[str, Family] = {f["id"]: f for f in library["families"]}
        self.tolerance = library["paletteRules"]["matchTolerance"]
        self.color_encoding: ColorEncoding = (
            color_encoding if color_encoding is not None else library["paletteRules"]["colorEncoding"]
        )
        if self.color_encoding not in COLOR_ENCODINGS:
            raise ValueError(f"unknown colorEncoding {self.color_encoding!r}, expected one of {COLOR_ENCODINGS}")

    def part_color(self, base_color_factor: Sequence[float]) -> Rgb:
        return part_color(base_color_factor, self.color_encoding)

    @classmethod
    def with_overrides(cls, overrides: Mapping[str, Any], color_encoding: ColorEncoding | None = None) -> Resolver:
        allowed = {"onshapeMaterialAliases", "knownCotsColors"}
        bad = set(overrides) - allowed
        if bad:
            raise ValueError(f"libraryOverrides may only hold {sorted(allowed)}, got {sorted(bad)}")
        lib: dict[str, Any] = dict(LIBRARY)
        lib.update(overrides)
        return cls(lib, color_encoding)  # type: ignore[arg-type]

    def _palette_entry(self, family: str, tint: str, level: str | None) -> PaletteEntry | None:
        for p in self.lib["palette"]:
            if p["family"] == family and p["tint"] == tint and p["level"] == level:
                return p
        return None

    def _only_tint(self, fam: Family) -> str | None:
        return fam["tints"][0]["id"] if len(fam["tints"]) == 1 else None

    def _from_tag(self, tag: RenderTag, part: Rgb, alpha: float) -> Resolution | None:
        fam = self.families.get(tag.family)
        if fam is None:
            return None
        if fam["tintMode"] == "partColor":
            return Resolution(fam["id"], None, None, "render_tag", None, part, alpha)
        tint_id = tag.tint if tag.tint is not None else self._only_tint(fam)
        tint = next((t for t in fam["tints"] if t["id"] == tint_id), None)
        if tint is None:
            return None
        level: str | None = None
        if fam["levels"]:
            if tag.level not in [lv["id"] for lv in fam["levels"]]:
                return None
            level = tag.level
        entry = self._palette_entry(fam["id"], tint["id"], level)
        return Resolution(
            fam["id"],
            tint["id"],
            level,
            "render_tag",
            entry["key"] if entry else None,
            _rgb(tint["rgb"]),
            alpha,
        )

    def _closest(self, part: Rgb, entries: Sequence[Any]) -> Any | None:
        best: Any | None = None
        best_d = self.tolerance + 1
        for e in entries:
            d = dist(part, e["rgb"])
            if d < best_d:
                best, best_d = e, d
        return best

    def resolve(self, inp: ResolverInput) -> Resolution:
        bcf = inp.base_color_factor
        part = self.part_color(bcf)
        alpha = float(bcf[3]) if len(bcf) > 3 else 1.0
        notes: list[str] = []

        if inp.render_tag is not None:
            r = self._from_tag(inp.render_tag, part, alpha)
            if r is not None:
                return r
            notes.append("invalid render tag")

        entry: PaletteEntry | None = self._closest(part, self.lib["palette"])
        if entry is not None:
            return Resolution(
                entry["family"],
                entry["tint"],
                entry["level"],
                "palette",
                entry["key"],
                _rgb(entry["nominal"]),
                alpha,
                tuple(notes),
            )

        if inp.onshape_material is not None:
            fid = self.lib["onshapeMaterialAliases"].get(inp.onshape_material)
            if fid is not None and fid in self.families:
                fam = self.families[fid]
                return Resolution(fid, self._only_tint(fam), None, "material_alias", None, part, alpha, tuple(notes))

        cots: CotsColor | None = self._closest(part, self.lib["knownCotsColors"])
        if cots is not None and cots["family"] in self.families:
            fam = self.families[cots["family"]]
            tint = cots.get("tint") or self._only_tint(fam)
            return Resolution(fam["id"], tint, None, "cots_color", None, part, alpha, tuple(notes))

        fb = self.lib["fallback"]
        fid = fb["transparentFamily"] if is_transparent(alpha) else fb["family"]
        return Resolution(fid, None, None, "fallback", None, part, alpha, tuple(notes))


_default: Resolver | None = None


def resolve(inp: ResolverInput) -> Resolution:
    """Resolve one primitive against the committed library, with its paletteRules.colorEncoding."""
    global _default
    if _default is None:
        _default = Resolver()
    return _default.resolve(inp)
