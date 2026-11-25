# Build progress (local M5 sessions)

Updated 2026-11-25, afternoon. Repo: `MrVanLoo/OnshapeRenderKit` (private).
Everything below was built without the fixture models. Nothing has been tested in Onshape or in
real Safari yet. Zero Onshape API or MCP calls so far.

## Open pull requests (all based on `main`, CI green, not merged)

Each PR is independent of the others, so any merge order works. #18 and #22 both edit
`.github/workflows/ci.yml` (different lines). If the second one conflicts after the first is
merged, it needs a quick rebase.

| PR | What |
| --- | --- |
| #17 | Booth release: `release.yml` (asset-less fallback on `booth-v*` tags), `scripts/release-booth.sh` (official zip, built on the M5 with assets), student handout, render-day runbook |
| #18 | Booth e2e in Playwright WebKit as well as Chromium, locally and in CI. WebKit is not Safari: Bill still checks Safari by hand |
| #19 | Shared normalizer vectors (`shared/glb/vectors/`) run by the booth and the queue. Fixes the queue's oversized box for rotated parts |
| #20 | Link road prep: `renderq add <url>` / `add-batch`, S4 and S5 scripts (dry run by default, `--live` to spend calls), S4.md and S5.md templates |
| #21 | `environment.groundShadow` in `.renderbooth.json`, separate from the sweep `shadowCatcher`, with back-compat for old files |
| #22 | GitHub Actions bumped to current Node 24 majors; this file |

## On `main` (PRs #2, #4, #6–#16)

- **Shared core (Phase 1):** material library and schema; codegen for FeatureScript, TypeScript
  and Python; resolver spec, vectors and both implementations; presets and framing math; asset
  manifest and fetch script; palette pins (ADR 0001); one root `pytest.ini`.
- **Render Prep FeatureScript drafts (#2):** Material, Request and Check, plus the RK-02 fixture
  features. 24 `// VERIFY:` comments mark std-library calls to check.
- **Render queue (#4, #8, #10, #11, #13, #15, #16):**
  - the GLB road, plus OnshapeClient with the API ledger and cap
  - Blender 5.2 LTS pin (ADR 0003) and a Linux CPU smoke test in CI
  - S9 timing harness and estimates
  - textured wood with box-projected UVs
  - transparent background and depth of field from the booth's setup file
- **Render Booth (#6, #11, #14, #16):**
  - app shell, materials, framing, PNG provenance, setup files, no-network single-file build
    (9.98 MB of 15 MB)
  - Ultra HDR environments and 1024 px wood
  - transparent PNG with a ground shadow
  - depth of field with click-to-focus, f/2.8 default
- **Assets (#7):** verified CC0 Poly Haven HDRIs and ambientCG wood. The files (405 MB) are in
  `assets-cache/` in the main checkout, gitignored; `fetch_assets.py` re-downloads them.
- **Spike tools (#9):** GLB inspection and the palette round-trip check for S1 and S2. The S8
  prototype page is in `spikes/s8/`.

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
- One Python test command, run from the repo root (`pytest.ini`).
- Blender **5.2 LTS** (ADR 0003). 5.2.5 is installed at `/Applications/Blender.app`.
  `renderq doctor` fails on any other version.
- The booth's BVH builds on the main thread with a "Preparing model…" status. Spike S8 decides
  whether to move it to a worker.
- Onshape API: the AAPS organization has one 10,000-call yearly pool shared district-wide, with
  the cycle starting Aug 21. Bill's key, on his own account, draws from it (S7). Render Kit's budget inside it is 2,500, and the queue caps at
  2,000.
- Queue estimates come from S9: draft 15 s, good 45 s, final 145 s per 1080p view, and 6 s per
  turntable frame.
- Fixture blue for RK-02 S6 and RK-03 A's top face is 32, 82, 192.
- Booth: Ultra HDR environments are the default, wood is 1024 px, and the transparent-background
  ground shadow ships. The default aperture is f/2.8.
- The queue honors the booth's background and depth-of-field settings.

## Waiting on Bill

The full human-only checklist, with links, is in [HUMAN-TODO.md](HUMAN-TODO.md).

- **Merge the open PRs** above.
- **Spike S8 on Bill's M5** (no student M4 available): open `spikes/s8/dist-single/s8.html`, follow
  `spikes/s8/README.md` in Safari and then Chrome, and record the raw numbers in
  `docs/spikes/S8.md`, which converts them to M4 estimates.
- **FeatureScript:** paste and test on any part per `featurescript/README.md`. The std version is
  pinned at 3132 (ADR 0002, 2026-11-25).
- **API key:** store it with `renderq keys set`. S7 is answered: the key is on Bill's account and
  draws from the organization pool, and the cycle starts Aug 21.
- **Protect `main`** in the GitHub settings.
- **Fixtures RK-01 to RK-06** and their GLB exports. They unblock:
  - S1 and S2: `reservedColors`, `shared/glb/GLB.md`, final normalizer rules (start with new
    vectors in `shared/glb/vectors/`), and the per-part mesh merge
  - S4 (about 31 of 40 calls) and S5 (about 5 of 10 calls), which need Bill's go-ahead
  - the S9 rerun on RK-05

## Open decisions (details in each PR)

- **Setup-file names:** the booth saves `setup-<date>.renderbooth.json`, but the queue pairs a
  setup file with a GLB by name. For now the handout (#17) tells students to rename it. Naming it
  after the loaded GLB would remove that step.
- **#21 back-compat:** an old *sweep* file gets `groundShadow = true` rather than
  `shadowCatcher ?? true`, because in a sweep file `shadowCatcher` never meant the ground shadow.
- **#20:** `add-batch` no longer asks before queuing, because queuing spends no calls; the fetch
  will ask. The call plan for each link (4 for a workspace link, 3 for a version) stays a
  placeholder until S4.
- **FeatureScript:** four Feature Studios instead of one; `level` and `key` added to the tag; the
  name template wording; Plastic, satin still sets the ABS material.
- **Assets:** the workshop HDRI swap to `university_workshop`; wood picks chosen by eye.
- **Queue:** purge keeps the ledger; doctor treats a missing key or HDRI as a warning.
- **Still open from the plan:** Onshape delivery (S6), purge
  retention days, student-facing names, and the billvanloo.com booth URL.

## Earlier decisions made without Bill (review please)

- Palette separation is 5, not 4 (ADR 0001). Channels stay in 3 to 252.
- Renderers draw the nominal tint color; the nudged palette color is only an identifier.
- Transparent parts with no palette match fall back to `acrylic` in the part's own color.
- Starting colors, PBR values, and Light emissive strengths (2 / 10 / 40) are placeholders.
- `studio_night` reuses the dark studio HDRI at −4 EV.
- three-mesh-bvh stays pinned to 0.9.18 until three-gpu-pathtracer supports 0.10.
