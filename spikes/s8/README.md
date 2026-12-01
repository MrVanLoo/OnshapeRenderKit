# Spike S8: path tracing on a student M4 MacBook Air

**Safari is dropped for now (ADR 0006): students use Chrome.** The Chrome run is done
(docs/spikes/S8.md). The Safari steps below are kept in case Safari support comes back.

A throwaway prototype page that measures how fast `three-gpu-pathtracer` runs in Safari and
Chrome on a student M4 MacBook Air, before the real fixture models exist. Results go into
[`docs/spikes/S8.md`](../../docs/spikes/S8.md). Nothing here ships in the booth.

No student M4 is available, so the run happens on Bill's M5 MacBook Air (also fanless, 8-core GPU,
16 GB). Record the raw M5 numbers; S8.md's "Running on the M5 instead of a student M4" section
gives the factors that convert them to M4 estimates.

The page makes no network requests after it loads (a CSP meta tag enforces it). Every scene and
environment map is generated in code. You can drop your own `.glb`, Ultra HDR `.jpg`, or `.hdr`
file onto the page; it is read locally and never uploaded.

## Versions

| Package | Version | Why |
| --- | --- | --- |
| three | 0.187.0 | `three-gpu-pathtracer@0.0.28` requires `three >= 0.187.0` |
| three-gpu-pathtracer | 0.0.28 | Latest. Ships `WebGLPathTracer` and, under `three-gpu-pathtracer/webgpu`, `WebGPUPathTracer` |
| three-mesh-bvh | 0.9.18 | **Not 0.10.0.** The peer range is `>=0.9.17`, but 0.10.0 (released 2026-11-24) dropped an export the WebGPU tracer imports, and the build fails. The tracer itself is developed against `^0.9.17`. |

All versions are pinned exactly in `package.json` and `pnpm-lock.yaml`.

## Build (on the M5)

```sh
pnpm -C spikes/s8 install
pnpm -C spikes/s8 test        # Vitest: scene counts, framing, measurement math, Ultra HDR writer
pnpm -C spikes/s8 build       # typecheck, then dist/ and dist-single/s8.html
```

- `dist-single/s8.html` is one self-contained file (about 2 MB). Copy it to a USB stick, AirDrop
  it, or put it in a shared Drive folder. It opens straight from disk (`file://`).
- `dist/` is a normal multi-file build. `pnpm -C spikes/s8 preview` serves it on localhost.
- `pnpm -C spikes/s8 dev` runs the dev server while editing.

## Before you start on the student Mac

1. Plug in the charger. Turn **Low Power Mode off** (System Settings, Battery). Write down the
   macOS version and whether it is plugged in.
2. Quit other apps. Close other browser tabs.
3. Let the Mac sit idle for 5 minutes so it starts cool. The sustained test is about heat.
4. Keep the S8 tab **in front and visible for every run.** A hidden or background tab throttles
   animation frames to about 1 per second, and every number will be wrong. Don't switch tabs or
   minimize the window while a run is going. Make the window wide (full screen is fine).

## Steps, in Safari (do this first: Safari is the student default)

Open `s8.html` by double-clicking it (Safari opens it if it is the default browser), or in
Safari use File, Open File. Then:

1. **Check the machine panel.** Scroll to "This machine". Note the WebGL `renderer` string and
   whether the WebGPU line at the top left says "adapter found" or "unavailable" (with the
   reason). Safari reports the GPU as "Apple GPU"; that's normal.
2. Leave **Renderer** on WebGL and **Output size** on *Slide 16:9 1920×1080* for every run
   below unless a step says otherwise.
3. **Swatch board.** Scene *a. Swatch board*. Press **Run to 1024 samples**. Wait for it to
   finish (the HUD shows "to 1024"). About 1 to 5 minutes.
4. **Heavy scenes.** Scene *b. Heavy*. Run each of these combinations. For each, press **Stop**
   once the HUD shows a time for "to 256" (you don't need 1024 here):
   - 100k triangles, 100 meshes
   - 500k triangles, 500 meshes
   - 1M triangles, 2,000 meshes (this is the "1M-triangle model" target: load plus BVH under 10 s)
   - 2M triangles, 5,000 meshes
   While the 1M run is rendering, click the Environment dropdown a few times and note whether it
   opens immediately or lags. That's the "UI response under 100 ms" check; the JSON also records
   frame times.
5. **Light test.** Scene *c. Light test* (the environment switches to Studio, night). LED color
   *Warm white*. Run to 1024 at each level: *Low*, *Medium*, *High*. The page counts sparkle
   (fireflies) at 256 samples automatically. For the *Medium* run, press **Stop** as soon as "to
   256" shows, then **Save PNG of current image** so you can judge the sparkle by eye.
6. **Materials.** Scene *d. Materials*. Run, Stop after "to 256", then **Save PNG**. The legend
   under the image lists the spheres row by row. Look at the three brushed-aluminum spheres in the
   back row: if they look identical, anisotropy is ignored.
7. **Feature checks.** Press each button in section 3 and wait for its row in the "Feature
   checks" table: **Transparent PNG**, **Ultra HDR env**, **Anisotropy A/B**, **Clearcoat A/B**,
   **Transmission A/B**. Each takes under a minute. The transparent PNG and the generated Ultra
   HDR JPEG appear as download links above the Log; save the PNG and open it in Preview to confirm
   the background is see-through.
8. **WebGPU.** If WebGPU was "adapter found", switch **Renderer** to WebGPU and repeat steps 3,
   4 (1M / 2,000 only), 5 (*Medium* only), 6 and 7. If any run shows an error in the "note"
   column, that's a result too: write it down.
9. **Sustained 10 minutes.** Renderer WebGL, scene *b. Heavy*, 1M / 2,000. Press **Sustained 10
   min** and leave the Mac alone, lid open, for the full 10 minutes. The "Sustained run, per
   minute" table fills in; the run row shows the drop from minute 1 to minute 10. If WebGPU worked
   and was faster, do a second sustained run with WebGPU after the Mac cools for 10 minutes.
10. **Download results JSON** (section 4). The file lands in Downloads as
    `s8-results-safari-<date>.json`. Keep it with the PNGs.

## Steps, in Chrome

Let the Mac cool for 10 minutes. Open Chrome, then File, Open File, and pick `s8.html` (or drag
the file into a Chrome window). Repeat steps 1 to 10. The JSON is named `s8-results-chrome-…`.
Chrome also reports the JS heap size; Safari does not.

## Later, with the real fixtures

When RK-02 and RK-05 GLBs exist (spike S1), drop each `.glb` onto the page (scene switches to
*Dropped GLB*; leave "GLB is Y up" checked unless the model comes in lying on its back) and run
to 1024 in both browsers, WebGL and WebGPU. RK-02 at 256 samples is the "Good quality under 3
minutes" target. Put RK-02 in Studio, night for the Light disc check.

## What to send back

- Both JSON files and the PNGs.
- Fill in the tables in `docs/spikes/S8.md` (or hand the JSON to Claude Code and ask it to).
- Notes: macOS version, Safari and Chrome versions, plugged in or not, anything that lagged,
  froze, or crashed the tab.

## What the numbers mean

| Field | Meaning |
| --- | --- |
| build ms | Time to generate the scene in JavaScript (or parse the dropped GLB). |
| BVH ms | `setScene()`: builds the BVH and uploads geometry and materials. The page is frozen during it (no worker). |
| 1st sample s | From the start of rendering until the tracer reports a sample. Mostly shader compile, so it is only large on the first run with each renderer after the page loads. Reload the page if you want to measure a cold start again. |
| to 64 / 256 / 1024 s | Time from the start of rendering to Draft, Good, and Final quality. Includes the first-sample time. |
| samples/s | Steady rate after the first sample, at the chosen output size. |
| frame p95 / max frame ms | Time between animation frames while rendering. Over 100 ms means the page feels laggy. |
| fireflies | Light test only: pixels much brighter than all 8 neighbors, at 256 samples. |
| throttle drop | Sustained runs: 1 − (minute 10 rate ÷ minute 1 rate). 0.2 means 20% slower when hot. |

The WebGL tracer renders one full sample per frame with the default "1 tile". If samples/s sits
at exactly 60 (the display refresh rate), the GPU is waiting on the display, not working flat
out: open Advanced and set renderSample() calls per frame to 2, then rerun. The WebGPU tracer
sizes its own work per frame.

## Known limits

- Wood families show flat colors; S8 doesn't load textures.
- BVH builds on the main thread in both tracers, so the page freezes during "BVH ms". The booth
  could move this to a worker; S8 measures the worst case.
- The anisotropy, clearcoat, and transmission A/B checks compare one sphere with the feature on
  and off against a noise floor (the same render twice). "ignored" means the image did not change
  beyond noise.
- The Ultra HDR check writes an Ultra HDR JPEG in the browser from the generated studio, reads it
  back with three's `UltraHDRLoader`, and lights the materials scene with it. Dropping a real
  Ultra HDR `.jpg` repeats the load half of the test on a real file.
