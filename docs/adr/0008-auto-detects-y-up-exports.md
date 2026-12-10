# ADR 0008: Auto detects Y-up exports

Date: 2026-12-10. Status: accepted (Bill). Amends [ADR 0004](0004-auto-up-axis-z.md), point 1.

## Context

ADR 0004 made Auto mean Z up, because Onshape writes its own Z-up coordinates into the GLB when
"Export models oriented Y axis up" is off, and asked students to leave that box unchecked. On
2026-12-10 Bill's first end-to-end test, a walnut box with a brass pull, was exported with the box
**checked**. The queue rendered it lying on its back: the lid seam and the pull faced away from
every camera, so the pull looked missing. Onshape's export dialog appears to remember the box, so
students will hit this too.

Nothing in the file records the option (`PTC_onshape_metadata` holds only `entity_type`), but
the geometry does, for most student models. With the option on, Onshape writes its (x, y, z) as
glTF (x, z, -y). A part drawn from the origin into Onshape's +Y, which is how sketches usually get
drawn, then lies entirely at glTF z <= 0 with its back face on z = 0. It also sits mostly above
glTF y = 0, which is Onshape's Top plane.

Every real export on hand fits this (the boxes are in `render-queue/tests/test_normalize_vectors.py`,
`REAL_EXPORTS`):

| Export | Y axis up | Auto picks |
| --- | --- | --- |
| RK-01, RK-03, RK-04 Part Studio, RK-04 assembly, Medium | on | +Y |
| The same four | off | +Z |
| IKEA Skadis board (S1) | off | +Z |
| Walnut Box Test | on | +Y |
| RK-02, built about the origin | on and off | +Z (nothing to detect) |

The RK-04 assembly's screws reach 5.2 mm below the Top plane, so "mostly above y = 0" is used
instead of "starts at y = 0".

## Decision

1. **Auto picks +Y or +Z from the model's box**, measured in glTF's own frame before any turn.
   It picks +Y when both hold, each within 1% of the largest extent:
   - the model lies entirely at z <= 0 and touches z = 0;
   - its top is above y = 0, and higher above it than its bottom is below.

   Otherwise auto is +Z, as before. The rule is `autoUpAxis` in `booth/src/glb/up-axis.ts` and
   `auto_up_axis` in `render-queue/blender/render_job.py`. student-blender vendors `render_job.py`,
   so it follows.
2. The pick is reported: the booth's `NormalizeResult.upAxisUsed`, the queue's
   `blender_info.json` `normalize.upAxisUsed` (and so `provenance.json`). When auto picks +Y, the
   booth shows a note and the queue prints one, each saying how to undo it (Up axis → Z up, or
   `--up-axis +Z`).
3. `shared/glb/vectors/up_axis.json` adds auto cases with `expected.upAxisUsed`: a walnut-box-like
   Y-up export, an RK-04-assembly-like one with a screw below the floor, a centered model, and the
   known misread below.
4. The student handout still says to leave the box unchecked. That stays the most reliable
   setting, and checked now usually works too.

## Consequences

- **Known misread:** a part drawn into Onshape's +Y and extruded *down* from the Top plane,
  exported Z up, looks the same as a Y-up export, so auto stands it Y up. The note says how to fix
  it, and `up_axis.json` pins the case so a later rule change shows up.
- A model built about the origin (like RK-02) gives no signal either way and stays Z up. A Y-up
  export of one still needs Up axis → Y up.
- A setup file or queued job saved with `auto` before this change can render a Y-up-looking model
  differently when re-run. No student has used the booth yet.
- The queue measures the imported scene's box one extra time when the job's up axis is auto.
