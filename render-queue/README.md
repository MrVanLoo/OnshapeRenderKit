# renderq

The Render Kit render queue (docs/plan.md, Component C). It turns GLB files into a standard image
set rendered by Blender Cycles on the M5's Metal GPU, with a contact sheet, a provenance JSON, and
an optional turntable MP4, delivered to a local outbox.

From the repo root:

```bash
uv run --directory render-queue renderq doctor
uv run --directory render-queue renderq add-glb ~/Downloads/submissions --class "Period 3"
uv run --directory render-queue renderq run            # prints an estimate first
uv run --directory render-queue renderq status --all
```

Development checks, also from the repo root:

```bash
uv run --project render-queue pytest        # every Python test in the repo (root pytest.ini)
uv run --directory render-queue pytest      # only render-queue/tests, with this folder's settings
uv run --directory render-queue ruff check .
uv run --directory render-queue mypy
```

## Commands

| Command | What it does |
| --- | --- |
| `doctor` | Checks Blender and its version, the Metal device (headless probe, macOS only), ffmpeg with libx264, the Onshape key's presence in the Keychain (never its value), fetched HDRIs, and the API budget |
| `add-glb <file or folder>` | Queues GLBs, zero API calls. Flags: `-v/--view` (repeat), `--env`, `--output`, `--quality`, `--turntable`, `--class`, `--student`, `--background sweep\|transparent`, `--ground-shadow/--no-ground-shadow`, `--fstop N`, `--up-axis auto\|+Z\|...` (below) |
| `add <url> [--student S] [--class C] [--dry-run] [--deliver]` | Parses and validates an Onshape link (below), prints the calls the Phase 5b fetch would spend through the client's dry-run path, refuses if that passes the cap, and queues a `link` job with status `needs fetch (Phase 5b)`. Zero API calls. `run` skips these jobs and `retry` refuses them until Phase 5b |
| `add-batch <urls.txt> [--class C] [--dry-run] [--deliver]` | The same for a file of `<link> [student name]` lines (blank lines and `#` comments skipped). One bad line queues nothing; a link already waiting is not queued twice |
| `run [--max N] [--dry-run] [--preset ci\|tiny] [--yes]` | Renders queued jobs one at a time. Prints a render-time estimate first (per job: views, and turntable frames with their time; then the total) and asks before a batch with turntables or longer than `confirm_over_minutes`. `--preset ci` renders the hero only at 320×180, 8 CPU samples, no turntable (the CI smoke render). `--preset tiny` renders every requested view and the turntable at 128×72, 4 samples, no denoise, at most 8 turntable frames: a quick check that a batch goes all the way through |
| `status [--all]`, `retry <id>` | Report on jobs; queue a failed job again, resuming at its first unfinished stage |
| `budget` | Onshape API calls this budget year against the cap, by endpoint and by month |
| `keys set [--profile P]`, `keys delete` | Store or remove the Onshape API key in the Keychain from hidden prompts |
| `purge --older-than 120d [--yes]` | Deletes old job folders, copied GLBs, renders, and their outbox folders |

Links: `https://cad.onshape.com/documents/<did>/<w|v|m>/<id>/e/<eid>`, with or without a query string
or fragment, with or without the scheme or host (`documents/...` alone uses `[api] base_url`), and
on an enterprise subdomain (`https://<name>.onshape.com/...`, which needs a matching `base_url`).
Ids are 24 hex characters. Whether the element is a Part Studio or an assembly is left to the fetch.
The call estimate is a placeholder until spike S4 (`docs/spikes/S4.md`) picks the export method.

Defaults: views `hero`, `front`, `iso`; the presets' default environment and output; quality
`good`. Precedence is flags, then the `.renderbooth.json` sidecar, then the presets.

### `.renderbooth.json` sidecar

Looked up next to each GLB as `<name>.renderbooth.json` or `<name>.glb.renderbooth.json` (or the
only `*.renderbooth.json` in a folder holding one GLB). The booth writes it
(`booth/src/setup/renderbooth.ts`, example in `booth/README.md`); the queue reads this much of it
and ignores every other key (`format`, `boothVersion`, `savedAt`, `colorOverrides`, ...):

```json
{
  "schemaVersion": 2,
  "overrides": { "<part key = glTF node name>": { "family": "al_anodized", "tint": "red", "level": null } },
  "camera": {
    "view": "hero", "azimuthDeg": 40, "elevationDeg": 20, "focalLengthMm": 50, "margin": 0.08,
    "dof": { "enabled": true, "fStop": 2.8, "focusDistanceM": 0.412, "focusPoint": [0.01, -0.02, 0.03] }
  },
  "environment": {
    "id": "studio_soft", "rotationDeg": 0, "backdrop": { "enabled": true, "rgb": [240, 240, 240] },
    "intensityEv": -0.5, "keyLight": { "enabled": true, "strength": 3, "azimuthDeg": 315, "elevationDeg": 35 },
    "shadowCatcher": true, "groundShadow": true, "background": "transparent"
  },
  "output": { "id": "slide_16x9", "quality": "good" },
  "model": { "upAxis": "+Z" }
}
```

| Booth field | Queue | Missing or invalid |
| --- | --- | --- |
| `overrides` | Material per part key | none |
| `camera.view`, `azimuthDeg`, `elevationDeg`, `focalLengthMm`, `margin` | Replace the first view (usually hero) | the view preset |
| `camera.dof.enabled` | Depth of field for every still view; only `true` turns it on | off |
| `camera.dof.fStop` | Blender `aperture_fstop`, round bokeh (`aperture_blades` 0) | f/2.8 (the booth's default) |
| `camera.dof.focusPoint` | The point kept in focus in every view: presets frame (Z up, meters, after the normalizer: centered on x/y, floor at z = 0) | the model center (bounding-box center, the framing target) |
| `camera.dof.focusDistanceM` | Informational only, ignored: the booth's distance for its own camera. The queue focuses on `focusPoint` | |
| `environment.id`, `rotationDeg`, `backdrop` | Environment preset and its overrides | the preset |
| `environment.intensityEv` | Environment light in stops on top of the preset's `exposureEv`: the world's Background Strength is 2^(exposureEv + intensityEv). Clamped to the booth's range (`environments.json` `lighting`) | 0 |
| `environment.keyLight` | A sun lamp (`RK_Key`, angle 0, so shadows are sharp like the booth's). `strength` is the sun's Strength; `azimuthDeg` is relative to each view's camera (0 = from the camera, 90 = its right), `elevationDeg` above the floor. Re-aimed for every still view and once for the turntable, which turns the model under it. `blender_info.json` records `keyLight` and each view's direction | each field: the environment preset's `keyLight` (ADR 0009) |
| `environment.background` | `"sweep"`, `"transparent"` or `"white"` (unknown values: sweep, as in the booth). White renders like transparent, then lays the image over white with the ground shadow at `shadowOpacity` (ADR 0009) | the environment preset's (`studio_white`: white; the others: sweep) |
| `environment.shadowCatcher` | Sweep: catcher floor when the backdrop is off | the preset |
| `environment.groundShadow` | Transparent: "Keep the ground shadow" (a floor marked `is_shadow_catcher`) | see below; usually on |
| `output.id`, `output.quality` | Output size and samples | presets' default, `good` |
| `model.upAxis` (schema version 2) | Which GLB axis points up: `auto`, `+Y`, `+Z`, `-Y`, `-Z`, `+X`, `-X`. `job.json` `upAxis`; `render_job.import_and_normalize` turns the imported scene by `UP_MATRICES` before measuring it, so framing, the floor, the sweep and the shadow catcher follow | `auto` (version 1 files; unknown values too) |

Older sidecars have no `groundShadow` and used `shadowCatcher` for both jobs. Without
`groundShadow`, a sidecar saved with `"background": "transparent"` reads as
`groundShadow = shadowCatcher ?? true` with the preset's sweep catcher; any other sidecar keeps
`shadowCatcher` as the sweep catcher, with `groundShadow` on. The booth reads them the same way
(cases in `shared/sidecar/vectors/shadows.json`, run by both test suites). `job.json` still has one
`environment.shadowCatcher`: `groundShadow` for a transparent job, `shadowCatcher` for a sweep job.

Precedence is flags, then the sidecar, then the presets:

- `--background transparent|sweep` replaces `environment.background`. Switching to transparent
  with the flag uses the sidecar's `groundShadow` (on when absent, as when a student picks
  Transparent in the booth). `--ground-shadow`/`--no-ground-shadow` set `groundShadow`; they
  change only transparent stills, never the sweep catcher.
- `--fstop N` turns depth of field on at f/N (or changes the sidecar's f-stop), focused on the
  sidecar's `focusPoint` if it has one, else the model center. `--fstop 0` turns it off.
- `--up-axis AXIS` replaces `model.upAxis`, for a GLB that loads lying flat or on its side
  (shared/glb/vectors/up_axis.json pins what each choice does, for the booth and the queue).
  `auto` is Z up, or Y up when the model's box shows Onshape's "Y axis up" export (ADR 0008).
  When it picks Y up, `run` prints a note, and `blender_info.json` records `normalize.upAxisUsed`.

### Transparent background

Stills: Cycles film transparent, the sweep hidden, the HDRI still lighting the model and showing
in reflections, and with the ground shadow on a floor plane marked `is_shadow_catcher`, so the
PNG keeps the shadow as partly transparent black. Stills are RGBA PNGs with straight alpha.

- **Turntables stay opaque.** An H.264 `yuv420p` MP4 has no alpha, so turntable frames render
  with the sweep (or, for an environment without a backdrop, the HDRI plus the shadow catcher, as
  in a sweep job). `renderq run` prints a note, the Blender log says so, and provenance records
  `background.turntable: "sweep"` with a `note`.
- **Contact sheet.** Transparent stills are composited over white on the sheet; the full PNGs in
  the outbox keep their alpha.
- **Provenance.** `background: {mode, groundShadow: "shadowCatcher"|"none"|null, turntable}`;
  `blender_info.json` has `background: {stills, shadowCatcher}` and `turntable.background`.

### Depth of field

One focus point (from the sidecar, or the model center) is used for every still view. Each
view's camera gets `dof.focus_distance` = the depth of that point along the camera's view axis
(Cycles' thin lens focuses on a plane perpendicular to the axis, so this, not the straight-line
distance, keeps the point sharp). `view_focus_distances()` in `blender/render_job.py` computes it
and is tested without Blender. Turntables render without depth of field: a spinning model moves
through a fixed focal plane. Provenance has `depthOfField: {fStop, focusPoint, focus:
"point"|"modelCenter", focusDistances, turntable: "off"|null}`; `blender_info.json` has `dof`.

## Runtime data

Everything lives in `~/Library/Application Support/RenderKit/` (or `$RENDERKIT_HOME`; tests always
set it to a temp folder):

```
config.toml          blender_path, blender_version, ffmpeg_path, device, [api], [estimate], [timeouts]
queue.sqlite         the job queue (stdlib sqlite3)
api-ledger.sqlite    every counted Onshape response
cache/onshape/       permanent cache of version/microversion responses
jobs/00042/          fetch/ resolve/ scene/ render/ post/ deliver/ logs/   (one .done marker per stage)
Outbox/<class>/<student>/<date>-job00042/   hero.png ... contact_sheet.png provenance.json turntable.mp4
```

A failed job keeps its files and resumes at its first unfinished stage. The scene stage always
reruns (it is cheap); if the settings hash changed (for example `--preset ci` then a normal run)
the render starts over. Blender's output goes to `logs/blender-<n>.log`.

## Pipeline

1. **fetch** copies the GLB (and sidecar).
2. **resolve** reads the GLB's JSON chunk (generic glTF, no Onshape layout rules yet) and resolves
   each distinct base color with `renderq.resolver`, plus sidecar overrides by part key, into
   `resolved.json`.
3. **scene** writes `scene/job.json` for Blender from the presets in `shared/presets/`.
4. **render** runs `blender -b --factory-startup --python-exit-code 1 -P blender/render_job.py -- job.json`,
   wrapped in `caffeinate -i` on macOS, with a watchdog: `scene_seconds` until the scene is
   built, then `view_seconds` per view or turntable frame.
5. **post** makes the contact sheet (views, student, date, material legend) with Pillow, encodes
   the turntable with ffmpeg (H.264, yuv420p, `+faststart`; frames deleted after a good encode),
   and writes `provenance.json`. The legend has one swatch per material that rendered (Blender
   reports the resolved.json keys it used as `materialKeys` in `blender_info.json`). One label in
   several colors, such as the fallback plastic, gets one swatch per color with the hex added
   ("Plastic, satin #C8A03C"); colors within 2 sRGB steps merge. Text that would run off the sheet
   is shortened with "...". `provenance.json` has the sheet's layout as `contactSheet`: each
   drawn item's role (`student`, `subtitle` with the date, `view`, `viewLabel`, `legendHeading`,
   `swatch`, `legendText`), pixel box, text, and swatch color.
6. **deliver** copies everything to the outbox.

`blender/render_job.py` imports only `bpy` and the standard library. It imports the GLB, runs a
placeholder normalizer (center on x/y, floor at z = 0; TODO for `shared/glb/GLB.md` after spike
S1; its math is the pure `normalize_frame` and `mesh_world_box`, tested against
`shared/glb/vectors/` like the booth's, and the box is of world-space vertices), builds Principled BSDF materials (emission for Light), a sweep backdrop or shadow catcher,
the HDRI world (neutral gray if the HDRI isn't in `assets-cache/`), cameras from the framing math
in `shared/presets/PRESETS.md`, then renders with Cycles on Metal (CPU fallback), OpenImageDenoise,
and the Khronos PBR Neutral view transform (`look.json`, ADR 0009). A `white` background renders
like transparent, then `flatten_on_white` lays each still and turntable frame over white with the
ground shadow at the environment's `shadowOpacity`. Turntables spin the model, not the camera, stop one step short of 360°, and use
persistent data (`blender_info.json` `turntable.anglesDeg` lists each frame's angle). `blender_info.json` records per-view and per-frame seconds, scene-build timings,
and the process's peak RSS. Two optional job keys exist only for spike S9 (`spikes/s9/`):
`joinPerPart` (a provisional join of per-face meshes per part) and `sustain` (render the first view
back to back for N seconds); the scene stage never writes them.

Render-time estimates use `[estimate]` in config.toml. The defaults come from spike S9 on the M5 (`docs/spikes/S9.md`): sustained numbers on a 350-part, 1M-triangle model, plus 10%. An existing config.toml keeps its old values until you edit it.
The estimate prices the same plan the scene stage gives Blender (`scene.render_plan`), so
`--preset ci` and `tiny` are priced as rendered. A turntable costs `turntable_frame_seconds` per
frame, scaled by its pixels and samples against the `turntable` output preset.

## Onshape client and API ledger

`src/renderq/onshape/client.py` (`OnshapeClient`) is the only code allowed to talk to Onshape.

- **Ledger.** `api-ledger.sqlite` gets one row per 2xx or 3xx response: time, day, method,
  endpoint with ids templated (`/api/partstudios/d/{did}/v/{vid}/e/{eid}/gltf`), host, status,
  hop, and job id. 4xx and 5xx responses don't count, as on Onshape's side.
- **Cap.** `[api]` in config.toml: `annual_allocation = 2500` is Render Kit's own yearly budget,
  inside the AAPS organization's shared pool (`org_allocation = 10000`, informational: other
  district users spend from it too, and only Onshape's usage page shows the total).
  `cap_fraction = 0.8` (or an explicit `cap`) gives the default cap of 2,000. `year_start = "08-21"`
  is the organization's billing-cycle start (UTC). A call that would pass the cap raises
  `BudgetExceeded` before anything is sent; an export reserves both hops. An HTTP 402 (the whole
  organization's pool is spent) raises `AllocationExhausted`.
- **Redirects.** Exports answer 307. The client follows redirects by hand, records each hop, and
  only sends credentials to the configured Onshape host.
- **Cache.** GETs addressed by a version or microversion (`/v/<id>` or `/m/<id>`), and
  FeatureScript evaluations against them, are cached forever in `cache/onshape/`. Cache hits make
  no call and skip the cap.
- **Polling.** `poll_translation` sleeps 5, 10, 20, 40, 40… seconds before each poll, up to
  `max_polls` (default 8); every poll counts.
- **Estimates.** `OnshapeClient(dry_run=True)` records planned calls instead of sending them;
  `estimate()` compares them to the remaining budget. `plan_link_job()` holds the placeholder
  per-link plan (3 to 4 calls, 6 with delivery) until spike S4 picks the export method.
- **Auth.** HMAC-SHA256 API-key signing by default (`auth = "basic"` also works). The transport
  is injectable (`httpx.MockTransport` in tests).

### Key storage

Keyring service `renderkit-onshape`, username = profile (`api.key_profile`, default `default`;
spike S7 may add one profile per classroom), password = one JSON object:

```json
{"accessKey": "...", "secretKey": "...", "baseUrl": "https://cad.onshape.com"}
```

`renderq keys set` writes it from hidden prompts. `renderq doctor` checks only that it exists.
Keys load lazily on the first real call, are masked in reprs, and never appear in logs, errors,
the ledger, or the cache.

## Development

```bash
uv run --directory render-queue pytest
uv run --directory render-queue ruff check .
uv run --directory render-queue ruff format --check .
uv run --directory render-queue mypy
```

Tests use a temporary `RENDERKIT_HOME`, an in-memory keyring, a fake Blender and ffmpeg (see
`tests/conftest.py`), and a guard that fails any test opening a network socket.
Onshape tests replay the hand-written, clearly synthetic cassettes in
`fixtures/cassettes/synthetic/` through `httpx.MockTransport` (`tests/cassette.py`) and never read
the real Keychain.
`tests/test_real_blender.py` renders synthetic GLBs (written by `tests/glbgen.py`) with the real
Blender; it skips when Blender isn't found (set `RENDERQ_TEST_BLENDER` to point at one). Besides
the full job, it renders a tiny transparent still with the ground shadow (RGBA, alpha 0 in the
corner, 255 on the model, partial in the shadow; the turntable frames are RGB) and a pair of
f/1.4 stills (the in-focus cube keeps its edges, the one 0.3 m behind it goes soft). They need no
fetched assets and take a few seconds.

Tests marked `@pytest.mark.slow` (registered in the root `pytest.ini` and in `pyproject.toml`)
run the real Blender many times. A plain `pytest` skips them; they run with `RENDERQ_SLOW=1`, and
in the CI Blender job, which sets `RENDERQ_TEST_BLENDER` (`tests/conftest.py`):

```bash
RENDERQ_SLOW=1 uv run --project render-queue pytest render-queue/tests/test_real_blender.py -k e2e -s
```

### Acceptance criteria on the synthetic stand-ins

`test_real_blender_queue_e2e_standins` (slow) writes the RK-01, RK-02, RK-03, RK-04, and RK-06
look-alikes from `shared/glb/tools/synth.py` (Z up, like an Onshape export), queues them with `renderq add-glb` (RK-04
with `--turntable`), and runs `renderq run --preset tiny` through the CLI with the real Blender
and ffmpeg. About 30 s on the M5. Fast tests with the fake Blender are in
`tests/test_sheet_and_estimate.py`. Coverage of docs/plan.md, Component C:

| Criterion | Covered on the stand-ins by | Still needs |
| --- | --- | --- |
| `add-glb` on RK-01 through RK-06 gives hero, front, iso, and a contact sheet with no manual steps | The e2e test: every job done, three 128×72 views that aren't blank, a contact sheet, in the outbox | RK-05 (no stand-in; it is the 1M-triangle timing model) and the real Onshape exports of RK-01 to RK-06, with their real part names, node layout, and colors (spike S1). Full-size renders at Good quality |
| Every contact sheet shows the student's name, the date, and the material legend | The e2e test reads `contactSheet` in provenance: the student name, the date from the job's creation, the three view cells holding renders, one swatch per rendered material (counts per stand-in), every rendered label, swatch pixels matching their colors, nothing off the sheet. `test_sheet_and_estimate.py` covers the legend rules and long names | A look at sheets from real student exports |
| `--turntable` on RK-04 gives an MP4 that loops cleanly and plays in QuickTime and Safari | The e2e test: angles 0 to 315° in 45° steps (the next would be 360°), `moov` before `mdat`, and with ffprobe: h264 `avc1`, `yuv420p`, 24 fps, exactly 8 frames, 8/24 s. Decoded back, the last-to-first step is an ordinary step and no two neighbors repeat | Playing the real RK-04 turntable (96 frames, 1280×720) in QuickTime and Safari on a Mac, by eye |
| Before a run, the queue prints an estimated render time that includes any turntables | `test_run_prints_estimate_with_turntables_before_asking` (exact lines and total, before the prompt; nothing rendered on "no"), `test_estimate_includes_the_turntable`, and the e2e test's printed output | Estimate accuracy against real jobs on the M5 (S9 set the per-view and per-frame seconds on RK-05) |

Not covered here: `renderq doctor` on the M5, the `add` link road (Phase 5b), re-render on a
bumped request number, and the 1920×1080 Good hero time (S9).

`src/renderq/generated/materials.py` is written by `shared/codegen/gen.py`. Don't edit it.

## Blender CI job

The `blender` job in `.github/workflows/ci.yml` renders with the real Blender 5.2 LTS on a Linux
runner, on the CPU. It runs on every push to `main` and on pull requests whose diff against the
base branch touches `render-queue/`, `shared/`, or the workflow file (a small `changes` job does
the `git diff --name-only`; on other pull requests `blender` shows as skipped).

What it checks:

1. **Blender pin.** `ci/blender-linux.env` holds the exact build (`BLENDER_VERSION`, now 5.2.5)
   and its SHA-256. The job fails if that version isn't in the `PINNED_BLENDER_VERSION` line from
   `src/renderq/config.py` (ADR 0003), or if the unpacked binary reports another version.
2. **Real-Blender test.** `tests/test_real_blender.py` with `RENDERQ_TEST_BLENDER` pointing at the
   downloaded binary (two views, contact sheet, material overrides, a 4-frame turntable through
   apt's ffmpeg; a transparent still with a shadow catcher; depth of field). Setting
   `RENDERQ_TEST_BLENDER` also runs the slow tests, so this step includes the CLI run on the five
   RK stand-ins with `--preset tiny` and the RK-04 turntable checked with ffprobe, on the CPU.
3. **CLI smoke render.** `ci/blender_smoke.py prepare` writes a synthetic GLB (`tests/glbgen.py`),
   a config.toml with `blender_path` set to the download and `device = "cpu"` under a temporary
   `RENDERKIT_HOME`. Then `renderq add-glb` and `renderq run --preset ci --yes` (hero only,
   320×180, 8 samples, no denoise), and `ci/blender_smoke.py check` fails unless the job is done,
   `hero.png` exists at 320×180 and isn't blank, and `blender_info.json` shows the CPU and the HDRI
   world. The PNG, `blender_info.json`, `resolved.json`, and the Blender logs are uploaded as the
   `blender-ci-render` artifact.
4. **HDRI.** `fetch_assets.py --consumer booth --only hdri_studio_soft` fetches the smallest
   studio_soft variant (the 1K .hdr, about 1.6 MB, SHA-256 checked against the manifest). The smoke
   step points the queue at it through a temporary copy of `shared/` whose manifest uses the
   booth variant for the queue, so CI never downloads the 4K EXR. The repo's manifest is untouched.

TODO (RK-01): the plan's version renders `fixtures/glb/RK-01.glb` and compares `resolved.json` with
`fixtures/expected/`. Switch to that once the RK-01 fixture exists (marked in the workflow and in
`ci/blender_smoke.py`).

**Where Blender comes from.** `ci/fetch_blender.sh` tries `download.blender.org` first, then the
official Blender mirrors `ftp.nluug.nl` and `mirror.clarkson.edu`, which serve the same
`release/` tree. download.blender.org sits behind Cloudflare and answers some automated requests
with a challenge (HTTP 403); the script doesn't try to get around that, it moves on to the next
source. Whatever the source, two checks must pass: the published checksum file
`blender-<version>.sha256` (from the first source that serves it, logged in the job output) must
list the hash committed in `ci/blender-linux.env`, and the downloaded archive must match that
hash. The committed hash was taken from the published checksum file on two independent mirrors,
which agreed (download.blender.org itself returned 403 to plain curl from the M5), and the first
CI run confirmed it: GitHub's runner got both files from download.blender.org, and the official
checksum file listed the same hash. A tampered
mirror would have to forge both the archive and the checksum file to the committed value, which
it can't.

**Cache.** The unpacked Blender is cached with `actions/cache`, keyed by version and SHA-256, so
only the first run after a bump downloads it (about 350 MB). The HDRI is cached keyed by the
manifest's hash. ffmpeg and Blender's X11/GL libraries come from apt each run.

**Bumping Blender** (a patch inside 5.2, for example 5.2.6):

1. Get the linux-x64 line from `release/Blender5.2/blender-5.2.6.sha256` on download.blender.org
   or a mirror (check two sources agree).
2. Set `BLENDER_VERSION` and `BLENDER_SHA256` in `ci/blender-linux.env` and open a pull request.
   The new cache key makes the job download and verify the new build.

Moving to a new LTS line also changes `PINNED_BLENDER_VERSION` and needs the steps in ADR 0003.

To run the same checks on a Linux machine: `render-queue/ci/fetch_blender.sh ~/blender-5.2.5`,
then the commands in the workflow's `blender` job.
