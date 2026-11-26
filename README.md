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

## Dependency updates

Dependabot opens weekly grouped pull requests for GitHub Actions, the booth and S8 npm
packages, and the render queue's `uv.lock`. They run the same CI checks as any pull request
and must pass them, and Bill merges them. three, three-gpu-pathtracer and three-mesh-bvh 0.10+ are pinned
and updated by hand, as is Blender (ADR 0003). CI also audits dependencies and fails on high or
critical advisories. Details: `docs/dependencies.md`.
