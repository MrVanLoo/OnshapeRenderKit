# Onshape Render Kit

Three tools that make realistic renders of Onshape CAD for a high school engineering class:

- `featurescript/`: Render Prep, custom features that tag parts with render materials.
- `booth/`: Render Booth, a static web app that path traces in the student's browser.
- `render-queue/`: `renderq`, a Blender render queue on the teacher M5.

They agree only through `shared/` (material library, codegen, resolver spec, presets, assets).
See `docs/plan.md` for the full plan and `CLAUDE.md` for the working rules.
Build progress is tracked in `docs/handoff/PROGRESS.md`.
Tasks that need a person (Onshape UI, Safari, accounts, decisions) are in
`docs/handoff/HUMAN-TODO.md`.
