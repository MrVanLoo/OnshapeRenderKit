# Build progress (local M5 sessions)

Updated 2026-11-24 (second session, run by the `renderkit-resume-build` scheduled task).

## Done

- Repo skeleton, git init on `main` (commit 9b7b84f).
- **Phase 1 shared core**, all local commits, nothing pushed:
  - `shared/materials/materials.schema.json` and `materials.json`: all 23 v1 families, the shared
    `print_colors` set (PLA, PETG, TPU), Light with 6 colors × 3 levels, densities from the plan.
    Onshape material names are guesses marked `"verified": false` until spike S5.
  - `shared/codegen/gen.py` (stdlib + jsonschema, runs on Python 3.9+): validates, assigns 90
    palette colors under the rules, writes `RenderKitMaterials.fs`, `materials.ts`,
    `materials.py`, `palette.md`, `palette.svg`, each with the materials.json SHA-256. `--check`
    works. Tests in `shared/codegen/test_gen.py`.
  - `shared/resolver/RESOLVER.md` plus 7 vector files (139 cases), including
    `palette_roundtrip.json` written by `shared/resolver/tools/palette_vectors.py`.
  - TypeScript resolver `booth/src/resolver/` (Vitest, `tsc` strict): all vectors pass.
  - Python resolver `render-queue/src/renderq/resolver.py`: all vectors pass; ruff and
    `mypy --strict` clean.
  - `shared/presets/` (environments, views, outputs incl. `ci` and provisional `turntable`, look)
    with `PRESETS.md` holding the coordinate and framing math.
  - `shared/assets/manifest.json` + `fetch_assets.py` (host allowlist, CC0 check, SHA-256
    verification, `--record`). Nothing downloaded.
  - `shared/tests/test_shared_data.py` checks presets, manifest, and cross-references.
  - `.github/workflows/ci.yml`: codegen `--check` + diff, palette-vector freshness, shared tests,
    booth typecheck + tests, render-queue ruff + mypy + pytest. Not yet run on GitHub.
  - `docs/adr/0001-palette-assignment.md`.

## How it was checked locally

- `python3 shared/codegen/gen.py --check` (system Python 3.9.6 with jsonschema).
- `python3 -m unittest discover -s shared/codegen` and `-s shared/tests`.
- `PYTHONPATH=src python3 -m unittest discover -s tests` in `render-queue/`.
- ruff, mypy, and pytest from a throwaway venv in the session scratchpad (not installed globally).
- `npx pnpm@9.15.0 install|test|typecheck` in `booth/`. This wrote `booth/pnpm-lock.yaml`.

## Next

1. Bill pushes to GitHub so CI runs once for real. Fix anything CI finds.
2. Phase 0 spikes S1, S2, S8 (need Bill's fixture GLBs). S1 fills `reservedColors` and writes
   `shared/glb/GLB.md`; rerun `gen.py` and `palette_vectors.py` after.
3. Phase 3 booth MVP (Vite, Preact, three.js, three-gpu-pathtracer) on top of the resolver.

## Decisions made without Bill (review please)

- **Palette separation is 5, not 4** (ADR 0001): with ±2 matching, 4 apart lets one color match
  two entries. Channels stay in 3 to 252.
- Renderers show the **nominal** tint color; the nudged palette color is only an identifier.
- Fallback for transparent parts is `acrylic` in the part's own color ("tinted clear plastic").
- Unverified starting colors, PBR values, and Light emissive strengths (2 / 10 / 40) are mine.
- `studio_night` reuses the dark studio HDRI at −4 EV instead of a separate night HDRI.
- HDRI names are Poly Haven candidates (`studio_small_09`, `studio_small_03`,
  `industrial_workshop_foundry`, `kloofendal_overcast_puresky`) and texture URLs are empty.
  Verify on polyhaven.com / ambientcg.com, then run `fetch_assets.py --record`.
- `FS_STD_VERSION` in `gen.py` is `"0"` on purpose so the FeatureScript paste fails loudly until
  Phase 2 pins the real std version in an ADR.
- Booth dev deps are pinned to TypeScript 5.7, Vitest 2.1, pnpm 9.15 (known-good, not the newest).
  Phase 3 can bump them alongside Vite.

## Questions for Bill

- CLAUDE.md lists `uv run --project render-queue pytest`. From the repo root that runs pytest
  with the root as its directory. CI uses `working-directory: render-queue` instead. Change the
  CLAUDE.md command to `uv run --directory render-queue pytest`?
- OK to pin every palette color at the first Render Prep release (ADR 0001)?

## Needs Bill

- Create the `onshape-render-kit` GitHub repo, push `main`, protect it.
- Dev tools installed on the M5 with `scripts/setup-m5.sh` (uv, Python 3.12, pnpm; rerun it any time). Python dependencies are pinned in `render-queue/uv.lock`, booth dependencies in `booth/pnpm-lock.yaml`. (Blender 5.3.0 installed 2026-11-24 at /Applications/Blender.app; headless Cycles sees the Metal GPU. Confirm it is the LTS line the plan wants before Phase 4 pins it in config.)
- Build fixtures RK-01 to RK-06 and export GLBs for spikes S1, S2, S8. Once palette colors are
  final, swap RK-01's stand-in red 168, 34, 41 for `al_anodized.red` from `palette.md`
  (it's the same value today).
