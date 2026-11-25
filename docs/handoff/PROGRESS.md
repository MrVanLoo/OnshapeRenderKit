# Build progress (local M5 sessions)

Updated 2026-11-24, late evening. Repo: `MrVanLoo/OnshapeRenderKit` (private).

## Pull requests (merge in this order)

PRs #2 to #6 are stacked because they all edit `.github/workflows/ci.yml`. Merging one retargets
the next to `main`. #1 is independent.

| PR | What | Phase |
| --- | --- | --- |
| #1 | Verified CC0 assets: Poly Haven HDRIs, ambientCG wood, URLs and SHA-256 | Shared core |
| #2 | Render Prep FeatureScript drafts (Material, Request, Check) and RK-02 fixture features | 2 |
| #3 | Palette pins (`gen.py --pin-all`, CI pin check) and one root `pytest.ini` | 1 |
| #4 | Render queue GLB-road skeleton, OnshapeClient + API ledger, Blender 5.2 LTS pin | 4, 5b |
| #5 | Spike S8 prototype page and M4 run sheet | 0 |
| #6 | Render Booth shell: materials, framing, PNG provenance, setup files, no-network builds | 3 |

## Done

- **Phase 1 shared core** (on `main`): material library and schema, codegen for FeatureScript,
  TypeScript and Python, resolver spec, vectors and both implementations, presets with the
  framing math, asset manifest and fetch script, ADR 0001.
- **Assets**: the verified HDRIs and wood textures (405 MB) are in `assets-cache/` in the main
  checkout, gitignored. `fetch_assets.py` re-downloads them on another machine.
- **Tooling**: `scripts/setup-m5.sh` installs uv, Python 3.12 and pnpm and runs the CI checks.
  Python deps are locked in `render-queue/uv.lock`, booth deps in `booth/pnpm-lock.yaml`.
- **Everything in the PRs above.** Built without the fixture models; nothing tested in Onshape
  or Safari yet. Zero Onshape API or MCP calls so far.

## Commands

```bash
uv run --project render-queue pytest                                  # every Python test (root pytest.ini)
uv run --project render-queue python shared/codegen/gen.py --check    # generated files current
pnpm -C booth test && pnpm -C booth build:single && pnpm -C booth test:e2e
pnpm -C spikes/s8 build                                               # S8 page -> dist-single/s8.html
bash scripts/where.sh                                                 # environment, incl. Blender pin
```

## Decided by Bill

- Pin every palette color at the first Render Prep release (`gen.py --pin-all`, ADR 0001).
- One Python test command from the repo root (`pytest.ini`), documented in CLAUDE.md.
- Blender **5.2 LTS** for the render queue (ADR 0003). The queue finds the matching install among
  `/Applications/Blender*.app`; `renderq doctor` fails on any other version. 5.2.5 LTS is
  installed at `/Applications/Blender.app` (replacing 5.3.0). The real-Blender test passed on it
  with the Metal GPU (about 2 minutes including the first kernel compile), and `renderq doctor`
  passes.
- The booth BVH builds on the main thread with a "Preparing model…" status until spike S8 decides
  whether to move it to a worker (thresholds in `docs/spikes/S8.md`).

- Onshape API: the AAPS organization has one 10,000-call yearly pool shared district-wide, cycle
  starting about Aug 21 (`docs/spikes/S7.md`). Render Kit keeps its own 2,500-call budget inside
  it; the queue caps at 2,000.
- Queue render-time estimates come from spike S9 (`docs/spikes/S9.md`): draft 15 s, good 45 s,
  final 145 s per 1080p view, 6 s per turntable frame.
- Fixture blue for RK-02 S6 and RK-03 A's top face is 32, 82, 192 (was 40, 90, 200, which equaled
  acrylic blue).

## Waiting on Bill

- **Spike S8 on a student M4**: copy `spikes/s8/dist-single/s8.html` over and follow
  `spikes/s8/README.md` in Safari, then Chrome. Fill in `docs/spikes/S8.md`.
- **Fixtures** RK-01 to RK-06 and their GLB exports, for spikes S1 and S2. S1 then fills
  `reservedColors`, writes `shared/glb/GLB.md`, and unblocks the booth normalizer, per-part mesh
  merge, wood UVs, and the queue's normalize step.
- **FeatureScript**: pin the std version (ADR 0002), then paste and test per
  `featurescript/README.md`. 24 `// VERIFY:` comments mark std-library calls to check.
- **Spike S7 (rest)**: check whether Bill's key will count against the organization pool or his own allowance; confirm the cycle start date.
- **Protect `main`** in the GitHub settings.

## Open decisions (details in each PR)

- FeatureScript: four Feature Studios instead of one; `level` and `key` added to the tag; name
  template wording; Plastic, satin still sets the ABS material.
- Assets: the workshop HDRI swap to `university_workshop`; wood picks chosen by eye.
- Queue: API year start (Jan 1 assumed); placeholder call plan (4 / 3 / 6 per link); purge keeps
  the ledger; doctor treats a missing key or HDRI as a warning.
- Booth: HDRIs embedded in the bundle (about 8 to 10 MB of the 15 MB single-file limit); shadow
  catcher is a ground plane for now; preview at 35% up to 32 samples; parts with the same name
  share one override.
- S8 findings so far (Chromium only): the WebGL tracer ignores anisotropy and logs that it is
  deprecated in favor of the WebGPU tracer; clearcoat, transparent PNG and Ultra HDR work.
- Still open from the plan: Onshape delivery (S6), production API key (S7), purge retention days,
  student-facing names.

## Earlier decisions made without Bill (review please)

- Palette separation is 5, not 4 (ADR 0001). Channels stay in 3 to 252.
- Renderers draw the nominal tint color; the nudged palette color is only an identifier.
- Transparent parts with no palette match fall back to `acrylic` in the part's own color.
- Starting colors, PBR values, and Light emissive strengths (2 / 10 / 40) are placeholders.
- `studio_night` reuses the dark studio HDRI at −4 EV.
- Pin three-mesh-bvh to 0.9.18 until three-gpu-pathtracer supports 0.10.
