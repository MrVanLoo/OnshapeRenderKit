# ADR 0004: Auto reads a GLB as Z up

Date: 2026-11-27. Status: accepted (Bill). Point 1 amended by [ADR 0008](0008-auto-detects-y-up-exports.md):
auto still falls back to Z up, but picks Y up when the model's box shows a Y-up export.

## Context

glTF defines +Y as up, and the booth's and queue's provisional normalizer followed that. But
Onshape's GLB export has an option, "Export models oriented Y axis up", and nothing in the file
says which way it was set (`PTC_onshape_metadata` holds only `entity_type`).

Bill's IKEA Skadis board export (spike S1, early evidence) was made with the option **off**. Its
5 mm thickness runs along glTF Y and its 562 mm height along glTF Z: with the option off, Onshape
writes its own Z-up coordinates into the glTF unchanged. The booth's Y-up rule laid the board
flat. The Up axis override (#41) can fix any one file, but students shouldn't have to adjust
every export.

## Decision

1. **Auto means Z up**, in both the booth (`PROVISIONAL_RULES.upAxis = 'Z'` in
   `booth/src/glb/normalize.ts`) and the queue (`render_job.UP_MATRICES["auto"]`, the same turn as
   `+Z`). student-blender vendors `render_job.py`, so it follows.
2. Students leave "Export models oriented Y axis up" **unchecked** (student handout, step 2). A
   file exported with it checked renders correctly with **Up axis → Y up**.
3. `shared/glb/vectors/` are written for `rules.upAxis = "Z"`. Cases that used the old Auto now
   say `"upAxis": "+Y"` and keep their expected values. In `up_axis.json`, the `auto` case has the
   same expected values as its `+Z` twin.
4. The synthetic stand-ins (`synth.py --standins`) are written Z up, like a real Onshape export.
   Other test generators (`render-queue/tests/glbgen.py`, `booth/e2e/make-glb.ts`) still write
   glTF's Y up, and tests that depend on their orientation pick `+Y` explicitly.

## Consequences

- A setup file saved with `auto` before this change renders turned 90 degrees for a Y-up file.
  No student has used the booth yet, so no saved setups exist.
- Jobs already in a queue with `upAxis` `auto` render Z up when re-run.
- Still to confirm with RK-01 (S1): that an export with the option **on** comes out +Y up, the
  same model with Y and Z swapped. If Onshape's default is "on", revisit point 2.
