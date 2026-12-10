# Build progress (local M5 sessions)

Updated 2026-11-26. Repo: `MrVanLoo/OnshapeRenderKit` (private).
Everything below was built without the fixture models. Students use Chrome only for now (ADR 0006,
2026-11-28). Zero Onshape API or MCP calls so far. The one real Onshape GLB seen so far is
Bill's IKEA Skadis board (S1 early evidence, not committed). Bill's to-dos are in [HUMAN-TODO.md](HUMAN-TODO.md).

## On `main` (PRs #2, #4, #6–#26, #28–#46)

- **Shared core (Phase 1):** material library and schema; codegen for FeatureScript, TypeScript
  and Python; resolver spec, vectors and both implementations; presets and framing math; asset
  manifest and fetch script; palette pins (ADR 0001); one root `pytest.ini`.
- **Shared normalizer vectors (#19):** `shared/glb/vectors/` holds the provisional rules, including
  nested and rotated meshes, and the booth and the queue both pass them. This fixed the queue's
  oversized box for rotated parts.
- **Render Prep FeatureScript drafts (#2, #25):** Material, Request and Check, plus the RK-02
  fixture features. The std version is pinned at 3132 (ADR 0002). Tested through the FeatureScript MCP
  on 2026-12-09: everything compiles and runs, one Render Request bug fixed; the UI checks are left.
- **Render queue (#4, #8, #10, #11, #13, #15, #16, #20, #21, #23):**
  - the GLB road, plus OnshapeClient with the API ledger and cap
  - Blender 5.2 LTS pin (ADR 0003) and a Linux CPU smoke test in CI
  - S9 timing harness and estimates
  - textured wood with box-projected UVs
  - transparent background, ground shadow and depth of field from the booth's setup file
  - setup files pair with GLBs by name, ignoring a browser's " (1)" suffix
  - `renderq add <url>` and `add-batch` validate links and queue them at 0 calls ("needs fetch",
    Phase 5b)
- **Render Booth (#6, #11, #14, #16, #18, #21, #23):**
  - app shell, materials, framing, PNG provenance, setup files, no-network single-file build
    (9.98 MB of 15 MB)
  - Ultra HDR environments and 1024 px wood
  - transparent PNG with a ground shadow (`environment.groundShadow`, separate from the sweep's
    `shadowCatcher`)
  - depth of field with click-to-focus, f/2.8 default
  - the setup file is named after the loaded GLB
  - Playwright e2e in Chromium and WebKit, locally and in CI (WebKit is not real Safari)
- **Release and rollout (#17):** `scripts/release-booth.sh` builds the official zip on the M5 with
  assets (14.1 MB). `release.yml` builds an asset-less fallback on `booth-v*` tags. Also adds the
  student handout and the render-day runbook.
- **Spikes:**
  - S1 and S2 inspection tools (#9)
  - S4 and S5 scripts, dry run by default with `--live` to spend calls (#20)
  - the S8 page, run on Bill's M5 and converted to M4 estimates (#26)
  - the S9 harness and results (#10)
- **Assets (#7):** verified CC0 Poly Haven HDRIs and ambientCG wood. The files (405 MB) are in
  `assets-cache/` in the main checkout, gitignored; `fetch_assets.py` re-downloads them.
- **CI (#22, #29):** GitHub Actions on current Node 24 majors, plus Dependabot and a dependency
  audit job (npm and Python). `main` is protected by the "Protect main" ruleset, which requires a
  PR and the four always-run checks. The dependency audit isn't required yet.
- **Group 1, 2026-11-25 (#28–#33):**
  - #28: housekeeping (S8 build warning, HUMAN-TODO link)
  - #29: Dependabot and the dependency audit
  - #30: the booth published to GitHub Pages for development; it's live at
    https://mrvanloo.github.io/OnshapeRenderKit/booth.html. That build has no HDRIs or textures.
  - #31: the queue run end to end on synthetic RK stand-ins
  - #32: booth acceptance tests on the stand-ins
  - #33: a WCAG 2.1 AA pass with axe-core e2e
- **S1 early evidence (#35):** Bill's Skadis export: one node per part, one primitive per face,
  material named after its color floats, UVs 0–1 per face, meters. It raised two questions: the
  up axis, and whether baseColorFactor holds raw sRGB.
- **Spike S11, students rendering in Blender on their own MacBooks (#36–#38):**
  - the spike doc
  - Blender 5.3 measured on the M5: no `render_job.py` changes, 2–4% slower than 5.2, and a
    six-view Good set estimated at about 4 min on an M4
  - `student-blender/`: an extension zip (option A) and a launcher `.blend` (option B), with a
    byte-for-byte job parity test against renderq

## Commands

```bash
uv run --project render-queue pytest                                  # every Python test (root pytest.ini)
uv run --project render-queue python shared/codegen/gen.py --check    # generated files current
pnpm -C booth test && pnpm -C booth build:single && pnpm -C booth test:e2e
pnpm -C spikes/s8 build                                               # S8 page -> dist-single/s8.html
bash scripts/where.sh                                                 # environment, incl. Blender pin
```

## Decided by Bill

- **BVH builds in background workers under WebGPU** (2026-11-29; S8.md): about half the page freeze
  on big models, same load time. The WebGL fallback builds on the main thread.

- **The booth renders with WebGPU**, WebGL as the fallback (ADR 0007, 2026-11-28), from S8's
  Chrome run: a responsive page while rendering, faster on big models, anisotropy.

- **Chrome only, for now** (ADR 0006, 2026-11-28): students use Chrome by default; Safari is dropped.

- **Colors are read raw** (`colorEncoding: srgb-in-linear`, ADR 0005, 2026-11-28): Onshape writes
  8-bit sRGB into `baseColorFactor`. Onshape's default part color 157, 207, 237 is reserved.

- **Auto up axis is Z up** (ADR 0004, 2026-11-27), from the Skadis export with "Y axis up" off.
  Students leave that option unchecked.

- **Auto detects Y-up exports** (ADR 0008, 2026-12-10), after the Walnut Box Test rendered on its
  back: a model lying entirely at glTF z <= 0 against z = 0, and mostly above y = 0, stands Y up,
  with a note saying how to undo it. Known misread: a Z-up part extruded down from the Top plane.

- Pin every palette color at the first Render Prep release (`gen.py --pin-all`, ADR 0001).
- One Python test command, run from the repo root (`pytest.ini`).
- Blender **5.2 LTS** (ADR 0003). 5.2.5 is installed at `/Applications/Blender5.2 LTS.app`.
  `renderq doctor` fails on any other version. `/Applications/Blender.app` is IT's managed 5.3:
  leave it alone. S11 uses it only for student-side measurements.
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

## Merged 2026-11-26 and 27

- **#34, Dependabot:** Preact 11, TypeScript 7 and @types/node 26. Two type fixes. E2e passed in
  Chromium and WebKit, and the single file grew by 77 bytes. Check in Chrome that switching
  models still frees the renderer, because Preact 11 defers effect cleanup.
- **#39, S1 color encoding:** one switch, `paletteRules.colorEncoding` in `materials.json`
  (`linear` today, `srgb-in-linear` if Onshape writes raw sRGB). Both resolvers are tested in
  both modes, and `inspect_glb.py` shows both readings. The flip steps are in
  `shared/resolver/RESOLVER.md`. Neither reading of the Skadis color matches the palette, so
  RK-02's swatches will settle it.
- **#40, S11 failure paths:** 9 bugs fixed in the student-blender runner, including Stop freezing
  the window, a hang on a full disk, and an orphaned render when Blender quits or crashes. 39 new
  tests; the ones needing Blender passed on 5.2.5 and 5.3.0 (headless).
- **#41, up-axis override:** a booth "Up axis" select (Auto, ±X, ±Y, ±Z), saved in
  `.renderbooth.json` schema 2 as `model.upAxis`, and honored by the queue (`job.json` `upAxis`,
  `add-glb --up-axis`) and by student-blender. Shared vectors keep both in parity. A booth from
  before this change refuses schema 2 setup files.

- **#42:** this log, caught up.
- **#43, #44, CI speed:** the booth check runs as a unit/build job plus six parallel e2e jobs
  (each Chromium project in two shards). A run takes about 13 minutes instead of 25–58. The
  required check name is unchanged.
- **#45, #46, up axis:** the Skadis export had "Y axis up" off and came out Z up, so Auto now
  reads a GLB as Z up in the booth and the queue (ADR 0004). Students leave the option unchecked.

## Waiting on Bill

The full human-only checklist, with links, is in [HUMAN-TODO.md](HUMAN-TODO.md).

- **Spike S8 decisions:** the renderer is decided (WebGPU, ADR 0007). Still Bill's: the
  targets, material features and glow-only Light parts, from S8.md. (BVH in workers under
  WebGPU: decided 2026-11-29.)
- **FeatureScript:** paste and test on any part per `featurescript/README.md`. The std version is
  pinned at 3132 (ADR 0002, 2026-11-25).
- **API key:** store it on the M5 with `renderq keys set`. S7 is answered: the key is on Bill's account and
  draws from the organization pool, and the cycle starts Aug 21.
- **RK-01 to RK-06:** RK-01 and RK-02 exported and inspected (2026-11-28), RK-03 and RK-04 (2026-12-09, RK-04 as built, not as drawn); RK-05 and RK-06 to go.
- **IT on student MacBooks (HUMAN-TODO 17)** for S11, and a person trying the student-blender
  GUI, on battery, with the lid closed, and on a real M4.
- **Fixtures RK-01 to RK-06** and their GLB exports. They unblock:
  - S1 and S2: `reservedColors`, `shared/glb/GLB.md`, final normalizer rules (start with new
    vectors in `shared/glb/vectors/`), and the per-part mesh merge
  - S4 (about 31 of 40 calls) and S5 (about 5 of 10 calls), which need Bill's go-ahead
  - the S9 rerun on RK-05

## Open decisions (details in each PR)

- **#21 back-compat:** an old *sweep* file gets `groundShadow = true` rather than
  `shadowCatcher ?? true`, because in a sweep file `shadowCatcher` never meant the ground shadow.
- **#20:** `add-batch` no longer asks before queuing, because queuing spends no calls; the fetch
  will ask. The call plan for each link (4 for a workspace link, 3 for a version) stays a
  placeholder until S4.
- **FeatureScript:** four Feature Studios instead of one; `level` and `key` added to the tag; the
  name template wording; Plastic, satin still sets the ABS material.
- **Assets:** the workshop HDRI swap to `university_workshop`; wood picks chosen by eye.
- **Queue:** purge keeps the ledger; doctor treats a missing key or HDRI as a warning.
- **Still open from the plan:** Onshape delivery (S6), purge retention days, student-facing names,
  and the billvanloo.com booth URL (done 2026-12-10: https://billvanloo.com/util/renderkit/booth/).

## Earlier decisions made without Bill (review please)

- Palette separation is 5, not 4 (ADR 0001). Channels stay in 3 to 252.
- Renderers draw the nominal tint color; the nudged palette color is only an identifier.
- Transparent parts with no palette match fall back to `acrylic` in the part's own color.
- Starting colors, PBR values, and Light emissive strengths (2 / 10 / 40) are placeholders.
- `studio_night` reuses the dark studio HDRI at −4 EV.
- three-mesh-bvh stays pinned to 0.9.18 until three-gpu-pathtracer supports 0.10.
