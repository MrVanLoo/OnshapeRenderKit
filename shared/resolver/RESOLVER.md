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
| `baseColorFactor` | `[r, g, b, a]`, linear floats | glTF `pbrMetallicRoughness.baseColorFactor` | Missing means `[1, 1, 1, 1]`, the glTF default |
| `renderTag` | `{ family, tint?, level? }` or null | FeatureScript evaluation | Queue only. The booth always passes null |
| `onshapeMaterial` | string or null | FeatureScript evaluation | Queue only. The booth always passes null |

## Color conversion

The part's 8-bit sRGB color comes from the first three channels of `baseColorFactor`:

1. Clamp the linear value `l` to [0, 1].
2. `s = 12.92 * l` if `l <= 0.0031308`, else `s = 1.055 * l^(1/2.4) - 0.055`.
3. `v = floor(s * 255 + 0.5)`, clamped to [0, 255]. Round half up, written out, because Python's
   `round()` rounds half to even and JavaScript's `Math.round` does not.

Alpha stays a float. A primitive is **transparent** when `floor(a * 255 + 0.5) < 255`.

`partColor` below means this converted color.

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
  "libraryOverrides": { "onshapeMaterialAliases": {}, "knownCotsColors": [] },
  "cases": [
    { "name": "...", "input": { "baseColorFactor": [0.4, 0.1, 0.1, 1] }, "expected": { "...": "..." } }
  ]
}
```

- `kind` is `resolve` or `srgb`. An `srgb` case is `{ name, linear: [r, g, b], srgb8: [r, g, b] }`
  and tests the color conversion alone.
- `libraryOverrides` is optional. It replaces whole top-level library fields for that file only,
  and may hold only `onshapeMaterialAliases` and `knownCotsColors`. It lets vectors test steps 3
  and 4 before the real lists are filled in.
- In a `resolve` case, `input` fields that are left out are null (or the glTF default for
  `baseColorFactor`). `expected` lists every output field except `notes`, which is compared only
  when the case gives it.
- `palette_roundtrip.json` is written by `tools/palette_vectors.py` from the current palette:
  `python shared/resolver/tools/palette_vectors.py`. Rerun it after a palette change and review
  the diff. Every other file is hand-written.
