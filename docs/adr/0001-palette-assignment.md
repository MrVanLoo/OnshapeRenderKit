# ADR 0001: Palette assignment and matching

Date: 2026-11-24. Status: accepted for Phase 1, open to Bill's review.

## Context

The plan gives every family and tint pair an exact palette color that survives GLB export, so a
renderer recognizes the material from the color alone. It asks codegen to keep palette colors at
least 4 apart in some channel, avoid 0 and 255, stay close to the tint, and offset shared print
colors per family. The resolver matches within ±2 per channel.

## Decision

1. **Separation is 5, not 4.** With ±2 matching, two colors 4 apart share a midpoint that
   matches both. At 5 the match windows can't overlap. The numbers live in
   `materials.json` under `paletteRules`, and codegen refuses `minSeparation <= 2 x matchTolerance`.
2. **Channels stay within 3 to 252.** A color at the window's edge still can't clip at 0 or 255.
3. **Assignment is greedy and deterministic.** Codegen walks families, then tints, then levels in
   file order. Each slot starts at its nominal tint color and takes the first free color from a
   fixed list of offsets, smallest first, at most `maxNudge` (16) per channel from nominal.
   Shared print colors get their per-family offsets from this same rule.
4. **Pins freeze shipped colors.** Adding a family or tint at the end of the file never moves an
   earlier color. Inserting one in the middle, or adding a reserved color, can. Before each Render
   Prep release, run `gen.py --pin-all`. It writes every current color into the top-level
   `palettePins` map in `materials.json`, keyed by palette key, which also covers shared tint sets
   like `print_colors` where per-tint pins aren't allowed. CI runs `gen.py --check-pins` against
   the base branch and fails if a pinned color moves or disappears. The committed
   `palette_roundtrip.json` vectors also make any move show up in review.
5. **Renderers draw the nominal tint color**, not the nudged palette color, so PLA red and PETG
   red render the same red.
6. **Reserved colors** (Onshape's default part colors, from spike S1) go in `reservedColors`.
   The list is empty until S1.

## Consequences

Filling `reservedColors` after S1 may move a few palette colors. That's fine before the first
Render Prep release, and it is the last free move. The release order is: S1 fills
`reservedColors`, regenerate, `gen.py --pin-all`, regenerate and commit, then publish Render Prep
v1.0. Decided 2026-11-24 by Bill: pin every palette color at the first release.
