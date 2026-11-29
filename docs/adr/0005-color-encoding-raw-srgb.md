# ADR 0005: Read Onshape colors as raw 8-bit sRGB

Date: 2026-11-28. Status: accepted (Bill).

## Context

glTF defines `baseColorFactor` as linear, so a spec-following reader converts it to sRGB before
matching it against the palette. The IKEA Skadis board (spike S1) hinted that Onshape doesn't: its
factor was exactly 240/255, 223/255, 173/255. PR #39 made the reading a single switch,
`paletteRules.colorEncoding`, with both settings implemented and tested in both resolvers.

Bill's RK-01 and RK-02 exports (2026-11-28) settled it. Read raw (factor × 255), RK-01's red and
all seven RK-02 swatches with known values come back exactly, at every resolution and both up-axis
settings, including S4 and S5, one unit apart. Read as linear, every one is 30 to 70 steps off and
none matches a palette entry. The material name repeats the same three floats.

## Decision

1. `paletteRules.colorEncoding` is **`srgb-in-linear`**: both resolvers read `baseColorFactor` × 255,
   rounded, with no sRGB curve.
2. Onshape's default part color, **157, 207, 237** (RK-02's S8, read raw), goes in
   `reservedColors`. No palette color had to move.
3. Test GLB writers (`synth.py`, `glbgen.py`, `robotgen.py`, `booth/e2e/make-glb.ts`) write colors
   with `srgb8_to_factor` / `srgb8ToFactor`, so they follow the setting.
4. RK-02's S1 swatch was built as 255, 250, 248; the drawing and the tools now say the same.

## Consequences

- Render Prep's palette colors will match in the booth and the queue as designed. Under the old
  reading, none of the 90 would have matched its own entry.
- Fallback parts render in the color the student picked in Onshape, not a washed-out version.
- Opacity exports as `alpha` with `BLEND` in 8-bit steps, and as the material name's fifth float
  (transparency, 1 − alpha).
- Matching tolerance (2) and separation (5) are unchanged.
- If a future Onshape release starts following the spec, flip the line back and rerun codegen and
  `palette_vectors.py`. RK-02's committed exports are the check.
