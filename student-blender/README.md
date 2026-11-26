# student-blender: students render in Blender on their own MacBooks (spike S11 prototype)

**Status: prototype for spike S11 (`docs/spikes/S11.md`). Nothing in `docs/plan.md` depends on it.**

A student who has Blender (installed by school IT) renders their own final images from a GLB they
exported from Onshape, plus the `Name.renderbooth.json` setup file the booth saved beside it. The
render is the queue's own: the same `render-queue/blender/render_job.py`, fed the same `job.json`.

One package, `render_kit/`, ships two ways:

- **Option A, extension zip** (`dist/render_kit-0.1.0.zip`): a Blender 4.2+ extension the student
  installs once from Preferences. A Render Kit panel is then always there.
- **Option B, launcher `.blend`** (`dist/RenderKit.blend`): one file with the package inside it as
  text blocks and packed images. The student opens it and presses Run Script. Nothing is installed.

Why this folder: it is a fourth delivery surface beside `booth/`, `render-queue/` and
`featurescript/`, not part of the queue's Python package. `render-queue/` is a uv project for the
M5 with pydantic, typer and keyring; this folder ships into Blender's own Python, which has none of
them, and only borrows the queue's standard-library modules at build time.

## One source

`build.py` copies, never forks:

| From | Into `render_kit/_vendor/` | Notes |
| --- | --- | --- |
| `render-queue/blender/render_job.py` | `render_job.py` | byte for byte |
| `render-queue/src/renderq/{resolver,shading,glb,pairing,blender}.py`, `generated/materials.py` | `renderq/` | `from renderq.x` rewritten to relative `from .x` |
| `shared/presets/*.json`, `shared/assets/manifest.json` | `presets/`, `manifest.json` | |
| `assets-cache/booth/` (from `fetch_assets.py --consumer booth`) | `assets/booth/` | wood zips cut to their three JPG maps |

To make those modules vendorable, this change moved `find_sidecar` out of `renderq/cli.py` into
`renderq/pairing.py` (stdlib only; `cli.py` imports it from there), made shading's
`MaterialOverride` import type-only, and gave `renderq.blender.blender_command` a `render_job`
argument. The build imports the vendored package with pydantic, typer, keyring, PIL and bpy
blocked, so a new non-stdlib import in those modules fails the build.

The pydantic job building (`renderq.models.Sidecar`, `renderq.cli.spec_for_glb`,
`renderq.presets`, `renderq.scene.build_blender_job`) can't run in Blender, so `render_kit/core.py`
is a small stdlib port of exactly those steps. `tests/test_student_job_parity.py` (in the root
`pytest.ini`, so CI runs it) builds the job both ways for 21 setup files × 3 sets of choices and
compares the JSON byte for byte; `tests/test_student_build.py` runs the vendored package end to end
(pairing a browser-renamed `Name (1).renderbooth.json`, reading the GLB, resolving, writing
`job.json`) in a Python where pydantic can't be imported. A change to the queue's job format fails
CI until `core.py` follows.

## Build

```sh
python shared/assets/fetch_assets.py --consumer booth      # once: the booth-sized HDRIs and wood (46 MB)
uv run --project render-queue python student-blender/build.py
```

`build.py` writes `render_kit/_vendor/`, `dist/render_kit-<version>.zip`, and, if it finds a
Blender (`--blender PATH`, default the oldest `/Applications/Blender*.app`), `dist/RenderKit.blend`.
Build the `.blend` with the oldest Blender students run: a newer Blender's file makes an older one
warn "File written by newer Blender binary". All three are build outputs, ignored by git; never
commit them. Without the asset cache the build still works, and renders fall back to gray lighting
and flat wood (the panel says so).

| Output | Size |
| --- | --- |
| `render_kit-0.1.0.zip` (Option A) | 25.1 MB (assets 25.1 MB, code under 0.1 MB) |
| `RenderKit.blend` (Option B, built with 5.2.5) | 24.0 MB |

The assets are the booth variants: four 1K `.hdr` HDRIs (6.2 MB) and seven wood sets at 1K (three
JPGs each, 19 MB). The queue's variants (4K EXRs, 2K wood) would be about 360 MB.

## Install and use: Option A (extension)

Once per Blender version:

1. Download `render_kit-0.1.0.zip` (Schoology).
2. In Blender: Edit → Preferences → Get Extensions.
3. The ⌄ menu at the top right → Install from Disk… → pick the zip → Install from Disk.

Each render:

1. Open Blender. The Render Kit panel is at the top of Properties → Render (the camera-back icon),
   and in the 3D Viewport sidebar (press N) under the Render Kit tab.
2. Click the folder button and pick the GLB. The panel shows the setup file it paired
   ("Setup file: Name.renderbooth.json") and takes the setup file's output and quality.
3. Check Output, Quality and Views (all six standard views are on by default; the first one uses the
   booth camera from the setup file). "Quick test size" renders a 640 px version first.
4. Press Render. A progress bar shows each view; Stop cancels. Blender stays usable.
5. Open Renders Folder. The PNGs are in `Name renders/` next to the GLB, with `blender_info.json`
   (Blender version, device, per-view seconds).

Testing it without touching your own Blender settings:

```sh
export BLENDER_USER_RESOURCES=/tmp/rk-blender-user   # a throwaway user folder
blender -b --command extension install-file -r user_default -e student-blender/dist/render_kit-0.1.0.zip
blender                                              # same env: the panel is there
```

## Install and use: Option B (launcher .blend)

Each session:

1. Open `RenderKit.blend` (Schoology; keep the downloaded copy). It opens with the launcher text
   filling the big area and Properties on the Render tab.
2. Press Run Script (▶ in the Text Editor header, or Alt+P with the mouse over the text).
3. A file picker opens: pick the GLB.
4. Steps 3 to 5 of Option A, in the Render Kit panel in Properties → Render.

The first Run Script copies the package (about 25 MB) to
`~/Library/Application Support/RenderKit/student-blender/launcher/<build id>/`; later runs reuse it.
If the extension is also installed, the launcher steps aside and says so.

## How rendering runs

Render starts a second, background Blender: `bpy.app.binary_path -b --factory-startup
--python-exit-code 1 -P render_job.py -- job.json`, the queue's command line from
`renderq.blender.blender_command`, under `caffeinate -i`. A modal timer polls its `RENDERQ_MARK`
lines every half second for the progress bar.

Why not render inside the student's session: `render_job.py` deletes every object in the scene it
runs in, and each `bpy.ops.render.render()` from a script blocks the window until that view is
done (about a minute per Good view on an M4). A modal per-view loop would still freeze the window
for each view and would need `render_job.py` split into steps, a fork. The subprocess keeps the
window responsive, runs exactly the queue's code with factory settings (the student's add-ons and
preferences can't change the result), survives a crash in the render, and Stop simply ends it. The
cost: a second Blender process (the S9 Skadis run peaked at 3 to 4 GB) and a fresh GLB import per
job.

Job files and logs go to `~/Library/Application Support/RenderKit/student-blender/jobs/<name>-<hash>/`
(the hash is of the GLB's folder, so two `Model.glb` files never share a job; set
`RENDERKIT_STUDENT_HOME` to move it all); wood maps are unpacked once to `.../textures/`. Render
clears only this job's `<view>.png` files (and a stopped render's `<view>.png.part.png` and the
last `blender_info.json`) first, because `render_job.py` skips views whose PNG exists (the queue's
resume).

## Failure handling

What happens when something goes wrong, and the test that checks it.
`tests/test_student_runner.py` drives `app.py` and `runner.py` with a fake Blender (under the real
`caffeinate` on macOS) and runs in CI; `tests/test_student_blender_failures.py` registers the add-on
in a real `blender -b --factory-startup`, calls the operators, and renders with the real background
Blender. It is marked `blender` and skips when no Blender is installed; it uses the pinned LTS
(`Blender5.2 LTS.app`), or `RENDERKIT_TEST_BLENDER=/Applications/Blender.app/Contents/MacOS/Blender`
for IT's 5.3. Both pass on 5.2.5 and 5.3.0 on Bill's M5.

| Situation | What the student sees | What Render Kit does |
| --- | --- | --- |
| Stop pressed | "Stopped after 2 of 6 views. The 2 finished view(s) are in the folder." | SIGTERM to the render's process group (Blender and `caffeinate`), returning at once; SIGKILL after 3 s if anything is left. Half-written `*.part.png` removed; finished PNGs kept. Real Blender stops in about 0.03 s. |
| Render pressed twice, or the same GLB in a second Blender | Render is greyed out while rendering; otherwise "Another render is already saving into Name renders." | An `flock` per output folder (in `.../locks/`), released when Blender ends; the OS drops it if Blender crashes. |
| No GLB, GLB moved, a folder, not `.glb`, not a GLB inside, unreadable, macOS privacy block (Downloads, Desktop, Documents) | One sentence saying which and what to do | Checked before Blender starts; nothing is written. A GLB that is cut short passes these checks and fails in Blender as "Blender couldn't load the model … Try exporting the GLB from Onshape again." |
| Renders folder can't be made or written, a file in its place, disk full or nearly full | One sentence | A test write and a free-space check (8 bytes per pixel per view + 100 MB) before Blender starts |
| Blender moved or updated while open | "quit Blender and open it again" | `bpy.app.binary_path` is used as is: any app name or path (spaces, "Blender5.2 LTS.app") works; a missing binary is refused rather than swapped for another Blender. |
| The background Blender crashes, is killed (memory), or exits early | "Blender stopped while rendering iso: it was killed (signal 9); the Mac may have run out of memory …" plus the last Blender message and the log path | Exit code, signal, or a missing `all-done` or PNG is a failure; `*.part.png` removed. |
| Add-on disabled, Run Script pressed again, Blender quit | (the render stops) | `unregister()` and `atexit` stop every render this Blender started. |
| Blender crashes or is force-quit | (the render stops) | A small `/bin/sh` watchdog, in its own session, sees the student's Blender gone within a second and ends the render's group. |
| Blender prints a lot while the log can't be written (disk full) | the render finishes | The reader thread keeps draining Blender's output, so Blender never blocks on a full pipe. |

The panel's timer calls `RenderRun.progress()`, which never waits: under 1 ms per poll with the
real Blender, and it no longer joins the reader thread (that cost up to 5 s per poll when a
leftover process held the pipe). Stop no longer blocks the window either (it could for 10 s).

Still needs a person: the modal timer and progress bar in the real window, clicking Stop, a real
double-click, disabling the add-on from Preferences mid-render (Blender may not like a modal
operator whose class is unregistered), opening another `.blend` mid-render (Blender cancels modal
operators on file load, which stops the render), closing the lid or sleeping on battery during a
render (`caffeinate -i` prevents idle sleep only), and all of it on an M4 Air.

## Limits (prototype)

- Stills only. No turntable (it needs ffmpeg), no contact sheet or material legend (they need PIL);
  the queue's `post.py` does both. `blender_info.json` is the only provenance written.
- The setup file has one camera. The student picks views; the first view takes the booth camera, as
  in the queue. `colorOverrides` in the setup file are ignored, as in the queue.
- Tested headless only (`smoke.py`, and the failure tests above). The file picker, the panel
  layout, the progress bar, Stop, and the window staying responsive during a render need a person
  at the GUI.
- macOS (the work folder and `caffeinate`); `platforms = ["macos-arm64"]` in the manifest.
- Option A is per Blender version: see `docs/spikes/S11.md`, "Prototypes".
- Option B teaches students to press Run Script in a downloaded file. That is safe for this file
  and a bad habit in general.

## Smoke test

```sh
python student-blender/smoke.py --scratch /tmp/rk-smoke \
  --blender "/Applications/Blender5.2 LTS.app/Contents/MacOS/Blender" \
  --blender /Applications/Blender.app/Contents/MacOS/Blender \
  --model path/to/Model.glb=path/to/Model.renderbooth.json --model path/to/Other.glb \
  --version-change "/Applications/Blender5.2 LTS.app/Contents/MacOS/Blender"
```

For each Blender it installs the extension into a throwaway user folder and renders each model
through the operator, does the same through the launcher `.blend`, and checks that a broken GLB
gives a message rather than a traceback. GLBs are copied into the scratch folder first, so renders
never land next to the originals. Draft quality, 640 px, views hero and iso.
