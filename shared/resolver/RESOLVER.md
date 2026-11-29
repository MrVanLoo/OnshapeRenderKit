# Material resolver

One algorithm, implemented twice:

- TypeScript, for the booth: `booth/src/resolver/`
- Python, for the queue: `render-queue/src/renderq/resolver.py`

Both read the library from their generated `materials` module and must pass every vector in
`shared/resolver/vectors/`. When a render comes out wrong, the fix starts with a new vector here,
then both implementations.

## Unit of work

The resolver runs once per GLB **primitive**, not per part, because Onshape allows a different
appearance on each face. Grouping primitives back into parts is the normalizer's job
(`shared/glb/GLB.md`, written by spike S1).

## Input

| Field | Type | Source | Notes |
| --- | --- | --- | --- |
| `baseColorFactor` | `[r, g, b, a]`, floats | glTF `pbrMetallicRoughness.baseColorFactor` | Missing means `[1, 1, 1, 1]`, the glTF default. Linear per the glTF spec; see "Color encoding" for how the resolver reads it |
| `renderTag` | `{ family, tint?, level? }` or null | FeatureScript evaluation | Queue only. The booth always passes null |
| `onshapeMaterial` | string or null | FeatureScript evaluation | Queue only. The booth always passes null |

## Color encoding

The part's 8-bit sRGB color comes from the first three channels of `baseColorFactor`. How those
floats are read is one shared setting, `paletteRules.colorEncoding` in
`shared/materials/materials.json`, which codegen copies into both generated libraries:

| `colorEncoding` | Meaning | Per channel `f` |
| --- | --- | --- |
| `"linear"` (today) | The glTF spec: the floats are linear and get the sRGB curve | 1. Clamp `l = f` to [0, 1]. 2. `s = 12.92 * l` if `l <= 0.0031308`, else `s = 1.055 * l^(1/2.4) - 0.055`. 3. `v = floor(s * 255 + 0.5)`, clamped to [0, 255] |
| `"srgb-in-linear"` | Onshape writes its 8-bit sRGB color divided by 255 straight into the "linear" field | `v = floor(clamp(f, 0, 1) * 255 + 0.5)`. No curve |

Both round half up, written out, because Python's `round()` rounds half to even and JavaScript's
`Math.round` does not. Code: `part_color(bcf, encoding)` in Python, `partColor(bcf, encoding)` in
TypeScript; a `Resolver` takes the library's setting unless one is passed in (the vector runners
do that).

Alpha is read the same way under both settings: it stays a float, and a primitive is
**transparent** when `floor(a * 255 + 0.5) < 255`.

`partColor` below means the color read with the library's `colorEncoding`.

### The question, and how it was answered (ADR 0005)

S1's first real export (the IKEA Skadis board) had `baseColorFactor` = 240/255, 223/255, 173/255
exactly, which reads as sRGB 248, 240, 215 if linear, or 240, 223, 173 if raw. RK-02's swatches
settled it on 2026-11-28: read raw, all seven known colors come back exactly (S4 and S5 one unit
apart included); read as linear, every one is 30 to 70 steps off. So Onshape writes 8-bit sRGB
straight into the linear field, and `paletteRules.colorEncoding` is **`srgb-in-linear`**.

The flip was one line in `shared/materials/materials.json`, then `python shared/codegen/gen.py`
and `python shared/resolver/tools/palette_vectors.py` (the round-trip vectors record the
`materials.json` hash, and CI checks both). Flipping back works the same way.

Every vector file declares its own encoding, so no vector changes when the line flips; both
encodings are already tested in both implementations. What else changes with the flip:

- **Every color the resolver sees.** Today, if Onshape writes raw sRGB, none of the 90 palette
  colors matches its own entry (one matches a wrong entry), so every Render Prep part falls back.
  The flip fixes that; `palette_roundtrip_srgb_in_linear.json` proves every palette color matches
  under the raw reading. The reverse is also true: flipping when Onshape is actually linear breaks
  matching the same way. Fallback parts change color too: `rgb` is `partColor`, so the Skadis
  board renders 240, 223, 173 instead of the washed-out 248, 240, 215.
- **Match tolerance and separation.** `matchTolerance` (2) and `minSeparation` (5) are in 8-bit
  sRGB steps under both settings, so neither needs to change. The raw reading is the safer one:
  `v / 255` survives float32 and six-decimal rounding exactly, while the linear reading's
  steps vary in size (about 0.45 sRGB steps per raw step near white and over 4 near black), which
  is why a raw export misread as linear collapses bright palette neighbors and scatters dark ones.
  The tolerance stays for float drift and hand-typed near misses.
- **`reservedColors` and `knownCotsColors`.** Both hold 8-bit sRGB as Onshape shows it, and are
  compared with `partColor`. Both are empty today. Anything pasted from `inspect_glb.py --colors`
  before the flip was in the linear reading; rerun the tool after the flip (it prints both
  readings and uses the library's setting for the snippet) and re-paste. Codegen keeps palette
  colors away from reserved colors, so a changed reserved color can nudge unpinned palette colors.
- **What doesn't change.** The palette itself, pins, `render_tag` and `material_alias` steps,
  alpha, and the FeatureScript (only its embedded `materials.json` hash changes). The queue's
  `color_key` (`renderq/shading.py`, `render_job.py`) uses the linear conversion on both sides as a
  lookup key only, so it stays consistent either way.
- **Test GLBs follow the setting.** `shared/glb/tools/synth.py`, `render-queue/tests/glbgen.py`
  and `spikes/s9/robotgen.py` write palette colors with `srgb8_to_factor` (Python) and the booth
  has `srgb8ToFactor`, the inverse of `partColor` in the library's encoding, so synthetic exports
  and stand-ins carry colors the way the resolver expects. With the line flipped, the whole Python
  suite passes unchanged (checked when this switch was added).
- **Booth code outside the resolver follows the setting too:** `booth/src/model/load.ts` stores
  `partColor(bcf, LIBRARY.paletteRules.colorEncoding)` for display, and
  `booth/src/materials/physical.test.ts` and the e2e writer `booth/e2e/make-glb.ts` build colors
  with `srgb8ToFactor`. Renderers take their color from the resolver's `rgb`, not from
  `baseColorFactor`.

## Distance

`dist(a, b)` is the largest per-channel difference (Chebyshev distance). A color **matches** a
target when `dist <= paletteRules.matchTolerance` (2 today). Codegen keeps palette colors at least
`paletteRules.minSeparation` (5) apart, which is more than twice the tolerance, so no color can
match two palette entries. Implementations still break ties: smallest distance first, then the
entry that comes first in the list.

## Steps

Try each step in order and stop at the first that produces a result.

### 1. `render_tag` (queue only)

Use the tag if it is valid:

- `family` names a library family.
- For a `palette` family: `tint` names one of its tints. If the family has exactly one tint,
  `tint` may be omitted. If the family has levels, `level` must name one of them.
- For a `partColor` family, `tint` and `level` are ignored.

Result color: the tint's nominal `rgb` for palette families, `partColor` for partColor families.
`paletteKey` is the matching palette key, or null for partColor families.

An invalid tag is skipped. Add a note `"invalid render tag"` and continue to step 2.

### 2. `palette`

Find palette entries whose `rgb` matches `partColor`. Take the closest (ties: palette order).
Result: that entry's family, tint, and level. Color: the entry's nominal tint `rgb`, so a
renderer shows the intended tint even though the part carries the slightly nudged palette color.

Alpha plays no part in matching. Render Material sets alpha 0.5 on transmission families.

### 3. `material_alias` (queue only)

If `onshapeMaterial` is a key in `onshapeMaterialAliases`, use that family. Tint: the family's
only tint if it has exactly one, else null. Color: `partColor`. Codegen forbids alias targets
with levels.

### 4. `cots_color`

Find `knownCotsColors` entries whose `rgb` matches `partColor`. Take the closest (ties: list
order). Tint: the entry's `tint`, else the family's only tint, else null. Color: `partColor`.
Codegen forbids COTS targets with levels.

### 5. `fallback`

Transparent primitives become `fallback.transparentFamily` (tinted clear plastic, acrylic today).
Everything else becomes `fallback.family` (satin plastic). Tint and level are null. Color:
`partColor`.

## Output

| Field | Type | Notes |
| --- | --- | --- |
| `family` | string | Family id |
| `tint` | string or null | Tint id |
| `level` | string or null | Level id, only for families with levels |
| `step` | `render_tag`, `palette`, `material_alias`, `cots_color`, or `fallback` | Shown to students as the reason a part looks the way it does |
| `paletteKey` | string or null | Set for steps 1 and 2 on palette families |
| `rgb` | `[r, g, b]`, 8-bit sRGB | The base color to render |
| `alpha` | float | The input alpha, unchanged |
| `notes` | list of strings | Empty unless something was skipped |

Renderers take PBR values, texture, and emissive strength from the family (and level) in the
library. The resolver doesn't copy them.

## Vectors

Each file in `vectors/` is one JSON object:

```json
{
  "description": "What this file covers",
  "kind": "resolve",
  "colorEncoding": "linear",
  "libraryOverrides": { "onshapeMaterialAliases": {}, "knownCotsColors": [] },
  "cases": [
    { "name": "...", "input": { "baseColorFactor": [0.4, 0.1, 0.1, 1] }, "expected": { "...": "..." } }
  ]
}
```

- `kind` is `resolve` or `srgb`. An `srgb` case is `{ name, linear: [r, g, b], srgb8: [r, g, b] }`
  and tests the color conversion alone (`linear` is the `baseColorFactor` as written, whatever its
  encoding).
- `colorEncoding` is optional, `"linear"` when left out. The runners resolve every case in the
  file with that encoding, not the library's, so flipping `paletteRules.colorEncoding` never
  invalidates a vector. Both runners check that each encoding has vectors. Files today:
  `srgb.json` and `srgb_in_linear.json` (conversion), `color_encoding_linear.json` and
  `color_encoding_srgb_in_linear.json` (the Skadis color and palette colors read both ways),
  `color_encoding_cots.json` (a COTS entry at the Skadis color, raw reading).
- `libraryOverrides` is optional. It replaces whole top-level library fields for that file only,
  and may hold only `onshapeMaterialAliases` and `knownCotsColors`. It lets vectors test steps 3
  and 4 before the real lists are filled in.
- In a `resolve` case, `input` fields that are left out are null (or the glTF default for
  `baseColorFactor`). `expected` lists every output field except `notes`, which is compared only
  when the case gives it.
- `palette_roundtrip.json` (linear) and `palette_roundtrip_srgb_in_linear.json` (raw sRGB / 255)
  are written by `tools/palette_vectors.py` from the current palette:
  `python shared/resolver/tools/palette_vectors.py`. Rerun it after a palette change and review
  the diff (CI checks they are current). Every other file is hand-written.
