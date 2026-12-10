# Render Booth

Static web app that path traces Onshape GLBs on the student's own GPU (docs/plan.md, Component B).
It makes no network requests after the page loads, and the browser enforces that with a CSP
`connect-src 'none'`.

Stack: Vite 8, strict TypeScript, Preact, three.js 0.187.0 (the version three-gpu-pathtracer
0.0.28 declares as its floor), three-gpu-pathtracer's `WebGPUPathTracer`, with its
`WebGLPathTracer` as the fallback (ADR 0007; "Renderer" below). Every dependency is
pinned to an exact version. `jpeg-js` 0.4.4 (pure JavaScript, no dependencies, BSD-3) is a
build-time dev dependency for the Ultra HDR encoder; it never reaches the page.

## Commands

```bash
pnpm -C booth install
pnpm -C booth dev            # http://localhost:5173, relaxed CSP so HMR works
pnpm -C booth test           # Vitest: resolver vectors, framing, materials, PNG chunks, setup files
pnpm -C booth typecheck
pnpm -C booth build          # dist/, strict CSP, deploys to GitHub Pages or billvanloo.com
pnpm -C booth build:single   # dist-single/booth.html, everything inline, checked under 15 MB
pnpm -C booth check-size     # just the size and inline check
pnpm -C booth exec playwright install chromium webkit   # once
pnpm -C booth test:e2e       # Playwright smoke and feature tests: both builds, Chromium and WebKit
node --experimental-strip-types booth/scripts/ultrahdr-report.ts   # Ultra HDR sizes and error
scripts/release-booth.sh     # on the M5: release zip with HDRIs and wood, written to out/
```

Releases: `scripts/release-booth.sh` builds the official zip (`dist/` plus `booth.html`) with the
assets embedded, checks the 15 MB limit and `connect-src 'none'`, and writes
`out/render-booth-<version>.zip` for Bill to upload to billvanloo.com by hand. Pushing a
`booth-v<version>` tag runs `.github/workflows/release.yml`, which attaches an asset-less fallback
zip (`render-booth-<version>-no-assets.zip`) to a GitHub Release, since CI has no assets-cache.

The student booth lives at https://billvanloo.com/util/renderkit/booth/. Upload the contents of
`dist/` there (`index.html` and `assets/`), not `booth.html`. Keep the folder's `.htaccess`, which
holds `Header set Cache-Control "no-transform"`: without it Cloudflare injects its Web Analytics
beacon into the page. The CSP blocks the beacon, but it still shows as a console error.

`pnpm -C booth test:e2e` takes `BOOTH_E2E_SAMPLES=64` (samples for the transparent and depth-of-field
renders, default 32) and `BOOTH_E2E_OUT=/dir` (copies the saved PNGs there). `e2e/env-compare.spec.ts`
is opt-in; its header has the commands. `BOOTH_E2E_PORT=4391` moves the preview server off 4317, so
two checkouts can run e2e at the same time.

## Development site (GitHub Pages)

`.github/workflows/pages.yml` publishes the booth to <https://mrvanloo.github.io/OnshapeRenderKit/>
on every push to main that changes `booth/`, `shared/` or `pages.yml`, and on demand from the
Actions tab (Run workflow). The site has a landing
page that links to the multi-file build (`dist/`) and the single-file build (`booth.html`).
`scripts/pages-site.mjs` assembles it. Both builds use Vite's relative base (`./`), so they work
under the `/OnshapeRenderKit/` subpath with the same strict CSP (`connect-src 'none'`) as the
billvanloo.com release. It is the asset-less build, because CI has no assets-cache: neutral
environment and flat wood tints.

It's for development only. The school network blocks GitHub Pages for students, so they use the
booth on billvanloo.com. The repo and its Pages site are public. That's acceptable here because the booth holds no student
data: student GLBs open from disk and stay in the browser.

To turn it on (once):

1. On GitHub, open the repo's **Settings → Pages**.
2. Under **Build and deployment**, set **Source** to **GitHub Actions**.
3. Open **Actions → Pages (development site) → Run workflow** on `main`, or wait for the next merge.

Until Pages is on, the workflow still builds the site, then skips the deploy job and leaves a
"GitHub Pages is not enabled" warning on the run with these steps.

## Browsers

Playwright runs the smoke, feature, acceptance and accessibility tests (`e2e/smoke.spec.ts`,
`e2e/features.spec.ts`, `e2e/acceptance.spec.ts`, `e2e/a11y.spec.ts`) in four projects: `dist` and
`single` in Chromium, `webkit-dist` and `webkit-single` in WebKit. Run one
engine with `--project webkit-dist --project webkit-single` (or `--project dist --project single`).
`e2e/env-compare.spec.ts` stays Chromium-only.

Playwright's bundled headless Chromium has no WebGPU adapter, so those four projects (and CI)
test the **WebGL fallback**. A fifth project, `chrome-webgpu`, runs the same tests in Google Chrome
itself, which has WebGPU on the M5: `pnpm test:e2e --project chrome-webgpu`. It's local only (left
out when `CI` is set). The renderer test in `e2e/smoke.spec.ts` checks that it really got WebGPU.

**WebKit is not Safari.** Playwright's WebKit is an open-source WebKit build with Playwright's own
patches, its own release cadence, and a test harness instead of Safari's shell. It catches engine
bugs (JavaScript, DOM, CSS, WebGL 2 API use, CSP, downloads), but it does not share Safari's GPU
process, Metal-backed WebGL, memory limits, power and thermal behavior, or Safari's file and
download handling. On CI it runs on Linux with software WebGL. Safari is dropped for now
(ADR 0006): students use Chrome, and booth acceptance is a by-hand check in Chrome on a Mac. The
WebKit jobs stay as a cheap engine check.

As in Chromium, the tests that need a real GPU (full-size renders, depth of field) skip on CI
(`test.skip(!!process.env.CI, ...)`) and run locally on the M5.

`src/generated/materials.ts` is written by `shared/codegen/gen.py`. Don't edit it.

## Acceptance tests

`e2e/acceptance.spec.ts` checks Component B's acceptance criteria (docs/plan.md) against
**synthetic stand-ins**, not Bill's fixtures. Before every e2e run, `e2e/global-setup.ts` runs
`uv run --project render-queue python shared/glb/tools/synth.py --standins booth/e2e/.standins`
(gitignored), which writes the stand-in GLBs and a `standins.json` manifest of their parts. So
the e2e run needs uv, like the Python tests; CI's booth e2e jobs install it. No GLB is committed.

In CI the four Playwright projects (`dist`, `single`, `webkit-dist`, `webkit-single`) run as
separate jobs side by side, each with `pnpm test:e2e --project <name> --shard <n/m>`. The two
Chromium projects are slow without a GPU, so each is split into two shards; the WebKit ones run
whole. Typecheck, unit tests and builds are one more job. The required check "Booth (unit
tests, builds, Chromium and WebKit smoke tests)" passes only when all of them do.

| Stand-in | Stands in for |
| --- | --- |
| `RK-02-standin.glb` | RK-02's full sampler: one sphere per palette color (90), named by palette key; every other one 1 unit off on a channel, acrylic and polycarbonate at alpha 0.5 |
| `RK-04-standin.glb`, `RK-04-standin-resized.glb` | RK-04's pivot arm assembly, then a re-export after a dimension change: the same part names, the arm 120 → 150 mm |
| `RK-05-lite-standin.glb` | RK-05, scaled down: 300 parts of an FTC-style drivetrain, about 12k triangles, in made-up goBILDA- and REV-ish colors |
| `RK-06-standin.glb` | RK-06: a student model in a made-up default gray and hand-picked colors, none a palette color, one part transparent |

| Acceptance criterion | Test (`e2e/acceptance.spec.ts`) | CI |
| --- | --- | --- |
| RK-02 loads, and every swatch resolves by palette match with no fallbacks | "RK-02 stand-in loads, and every swatch resolves by palette match with no fallbacks": every row's resolver step is "palette match", and each material is the swatch's own palette color | Yes |
| RK-06 loads, and every part shows "fallback" with a working override | "RK-06 stand-in loads, and every part shows "fallback" with a working override": every step is "fallback" (transparent parts to the transparent family), a part override, Reset, and an "All this color" override | Yes; the override steps in WebKit only |
| A saved `.renderbooth.json` reapplies overrides to a re-exported RK-04 after a dimension change | "a saved .renderbooth.json reapplies overrides to the re-exported RK-04 after a dimension change": overrides on RK-04, Save setup, then on a fresh page the setup plus the resized GLB; both overrides reapply and none is unmatched | WebKit only |
| DevTools shows zero network requests after load, in both builds | "zero network requests after load ...": loads, overrides and saves with every stand-in while sampling; Playwright request and WebSocket listeners on the context, plus the page's own Resource Timing entries, must stay empty. Every other acceptance test checks the same | Yes; in Chromium, loading and sampling only |

Each runs in all four projects (both builds, Chromium and WebKit). None needs a full-size render,
and locally every step runs everywhere. On CI, Chromium draws WebGL in software (SwiftShader) and
the preview path tracer keeps the page too busy to answer menus and file drops in time, so there
the Chromium projects check loading, the resolver column and the network, and leave the
interactive steps (overrides, Save setup, the RK-04 reapply) to the WebKit projects, which stay
responsive on CI.
`shared/glb/tools/test_synth_standins.py` checks the stand-ins themselves with the Python resolver
(every RK-02 swatch a palette match, every RK-06 part a fallback, only the RK-04 arm's box changed).

**Still needs the real fixtures.** The stand-ins are guesses at Onshape's GLB layout (one node
per part, one primitive per face, Y up, meters) until spike S1. Once Bill's exports exist, point
the tests at `fixtures/glb/` (or the fixture cache) instead of the stand-ins and rerun:

- RK-02: that Onshape's export keeps every palette color within the match tolerance (spike S2),
  and the full sampler from `SwatchBoard.fs` (Phase 2).
- RK-06: Onshape's real default part colors (the stand-in gray `SYNTH_DEFAULT_RGB` is made up),
  and that none of them lands on a palette color.
- RK-04: that a real re-export keeps part names (instance numbers, sub-assembly nesting, the
  linked part) after a dimension change. The stand-in only changes one box's size.
- RK-05: vendor colors (`knownCotsColors` stays empty until then), and every performance number.
- Not covered here at all: saved PNG size and provenance (`smoke.spec.ts`, GPU only), S8's
  performance targets on an M4 Air, the billvanloo.com release on the school network, the
  `studio_night` Light disc, and the by-hand Chrome check.

## HDRIs

HDRIs are never committed. Run `python shared/assets/fetch_assets.py` to download them into
`assets-cache/booth/`, then build. The build embeds every HDRI it finds there into the bundle
(as base64), because `connect-src 'none'` blocks `fetch()` of any URL, same-origin included.

By default the build re-encodes each 1K `.hdr` as an **Ultra HDR JPEG** (an sRGB JPEG plus a
gain-map JPEG that restores the HDR range; `scripts/ultrahdr.ts`, ported from spike S8's encoder,
with `jpeg-js` for the JPEGs). The page decodes it with three's `UltraHDRLoader` from memory. At
quality 95 with a full-size gain map the four HDRIs shrink from 6.2 MB to 0.95 MB, and the
lighting stays within about 2% (`scripts/ultrahdr-report.ts`: floor irradiance error 0.4% to 2.1%,
median pixel error 0.4% to 1.9%; the brightest softbox pixels are off by up to 10%). Rendered
(`e2e/env-compare.spec.ts`, wood scene, 1920×1080, 64 samples, M5, 2026-11-25), the mean absolute
difference between `.hdr` and Ultra HDR renders is 2.8 to 9.3 of 255 per channel, under the noise
floor of the same build rendered twice (10.1); mean brightness moves by +1.6% (studio_soft),
−6.8% (studio_dark, 29.5 → 27.5 of 255), −2.4% (workshop), and −0.3% (outdoor_overcast). The UI shows
which encoding is in use under the Environment menu, and PNG provenance records it
(`environment.encoding`).
Missing HDRIs are normal (fresh clone, CI): the booth uses a neutral gradient environment, marks
the environment "(neutral)" in the menu, and records `"hdri": "fallback"` in PNG provenance.

- `BOOTH_ASSETS_DIR=/path` reads HDRIs from another folder.
- `BOOTH_EMBED_HDRI=0` leaves them out, for a small build.
- `BOOTH_HDRI_FORMAT=hdr` embeds the original `.hdr` files instead of Ultra HDR (the fallback if
  Ultra HDR ever decodes wrong in a browser; the single file grows by about 6.6 MB).
- `BOOTH_UHDR_QUALITY=95` sets the JPEG quality of both Ultra HDR images.
- `BOOTH_DEV_STRICT_CSP=1 pnpm -C booth dev` serves dev with the build's strict CSP. The app
  runs, but the CSP blocks Vite's HMR websocket and the inline `<style>` tags Vite uses for CSS
  in dev, so the page is unstyled and doesn't hot-reload. That's why dev gets a
  relaxed policy (`connect-src 'self' ws: wss:`, `style-src 'unsafe-inline'`) and builds don't.

Single-file sizes measured 2026-11-25: with 1024 px wood and Ultra HDR (the defaults) 9.98 MB;
with 512 px wood, Ultra HDR 3.54 MB, `.hdr` 10.18 MB, no HDRIs 2.32 MB. `check-size` fails the build over 15 MB.

## Wood textures

`shared/materials/WOOD.md` is the spec. `scripts/wood-plugin.ts` reads the Color, Roughness and
NormalGL JPGs out of the 1K zips in `assets-cache/booth/` (never the bundled `.blend`), downscales
them to 1024 px with macOS `sips` (re-encoding at quality 80), and embeds them as `virtual:booth-wood`. Without the zips, or
without `sips`, the build embeds none and wood parts render in their flat tint. At load time every
part gets box-projected wood coordinates (`src/uv/`), so any part can be switched to a wood.

Single-file sizes measured 2026-11-25 with Ultra HDR environments: 1024 px with normal maps
9.98 MB (the default, Bill's choice); 512 px 3.54 MB; the 1K originals embedded as they are
(`BOOTH_WOOD_SIZE=0`) 26.15 MB, over the limit. `.hdr` environments add about 6.6 MB.

- `BOOTH_EMBED_WOOD=0` leaves the wood maps out.
- `BOOTH_WOOD_SIZE=512` changes the size (`0` embeds the 1K originals as they are, no `sips`, too big
  for the single file).
- `BOOTH_WOOD_QUALITY=80` sets the JPEG quality of the downscaled maps.
- `BOOTH_WOOD_NORMALS=0` leaves out the normal maps.

## What's provisional until spike S1

S1 hasn't run, so nothing here knows how Onshape writes GLBs yet. `shared/glb/GLB.md` will hold
the rules. Until then:

- `src/glb/normalize.ts` reads the GLB as Z up in meters (Onshape's export with "Y axis up" off,
  ADR 0004), or as Y up when the model's box shows that option was on (ADR 0008, `autoUpAxis`), then puts the model on the floor and centers it. The UI says the rules are provisional. It passes `shared/glb/vectors/`, as the
  queue's `render_job.py` does.
- Because the up axis depends on Onshape's "Export models oriented Y axis up" option (S1's Skadis
  board loaded lying flat), **Model → Up axis** lets the student say which GLB axis points up:
  Auto (the rule above: Z up, or Y up with a note saying how to undo it), Z up, Y up, X up, or one of the three upside-down choices. The turn is
  applied in the normalizer, before the box is measured, so framing, the floor, the sweep and the
  ground shadow all follow it. Changing it loads the kept GLB bytes again (`loadGlb(bytes, up)`),
  so part boxes, unnamed-part hash keys and wood coordinates are measured in the turned frame,
  as the queue measures them; `Booth.setModel` then re-frames, rebuilds the BVH and restarts the
  path tracer. A clicked depth-of-field focus point was in the old frame, so focus goes back to
  the model center. The choice is saved as `model.upAxis` and the render queue applies the same
  turn (`render_job.UP_MATRICES`, pinned by `shared/glb/vectors/up_axis.json`). Once S1 decides
  the rule, Auto may change; files that name an axis keep it.
- `src/glb/merge.ts` is a pass-through. It will merge Onshape's per-face primitives into one mesh
  per part and material.
- Parts are the glTF nodes that own meshes (`src/model/load.ts`).
- Wood families render in their tint color without a texture (box-projected UVs wait for S1).

## Layout

| Path | What |
| --- | --- |
| `src/resolver/` | Material resolver, spec `shared/resolver/RESOLVER.md` |
| `src/framing/` | Camera placement from `shared/presets/PRESETS.md` and depth-of-field focus math, pure and tested |
| `src/materials/` | Library lookups and `MeshPhysicalMaterial` specs |
| `src/model/` | GLB loading, parts, part keys, override layering |
| `src/setup/` | `.renderbooth.json` read, write, and reapply |
| `src/png/` | PNG `tEXt` chunk writer, a small PNG decoder for checks |
| `src/render/` | Booth (the renderer), the WebGPU and WebGL tracer backends, progress math, transparent-background composite |
| `src/scene/` | Environments (Ultra HDR or `.hdr`), backdrop sweep |
| `scripts/` | Build plugins: wood maps, Ultra HDR encoder |
| `src/app/` | Preact UI and PNG provenance |
| `e2e/` | Playwright smoke tests (Chromium and WebKit); GLBs are generated at test time with `@gltf-transform/core` |

## Renderer

ADR 0007: the booth renders with three-gpu-pathtracer's `WebGPUPathTracer` in Chrome and falls
back to the `WebGLPathTracer` when the browser has no WebGPU adapter. `src/render/backend.ts`
defines the interface Booth uses and the WebGL backend; `src/render/backend-webgpu.ts` is the
WebGPU one. Both are bundled up front (no dynamic import), so the multi-file build makes no
request after load.

- `Booth.create()` probes `navigator.gpu.requestAdapter()` before touching the canvas. With an
  adapter it starts WebGPU; without one it starts WebGL. If WebGPU fails after claiming the canvas,
  the app remounts the canvas and starts WebGL (`NeedsFreshCanvas`).
- The progress bar shows which renderer is running (`data-testid="renderer"`; its tooltip says
  why WebGL was used). `?renderer=webgl` forces the fallback.
- WebGPU measures samples asynchronously (`getSampleCountsAsync`, every 200 ms), so the sample
  count can lag a few frames, and a render may run a few samples past its target.
- The transparent-background composite reads the tracer's linear image and a rasterized
  model/ground mask through the backend: synchronously on WebGL, asynchronously on WebGPU.
- Anisotropy (brushed `al_machined`) is on under WebGPU and off under WebGL, which ignores it.
  Clearcoat (anodized and painted metal) is on under WebGPU and **off under WebGL** (below).
  `?anisotropy=` and `?clearcoat=0` or `1` override.

### WebGL fallback: black parts on a cold start (2026-11-28)

Under the WebGL fallback, any part with **clearcoat** rendered solid black on the **first booth
page after Chrome started** (Bill's RK-01, anodized red, was the first case found). Later pages in
the same browser rendered it correctly, and WebGPU always does. What was ruled out, testing in real
Chrome on the M5 with fresh browsers:

- not the GLB: normals agree with the winding on every triangle, the layout matches RK-02 and the
  Skadis board, and edited copies (no UVs, no normals, 10× scale, half the faces) behave the same;
- not the environment (Ultra HDR, `.hdr`, or the neutral map), the up-axis turn, tiles, the
  rasterized preview, parallel shader compile, a throwaway WebGL context or tracer first, or
  waiting before loading;
- not a JavaScript race: the booth's calls happen in the same order on cold and warm pages, and
  the shader sources and GPU limits (16 texture units) are byte-identical;
- the S8 page renders RK-01 correctly with its own materials.

Bisecting the booth's `MeshPhysicalMaterial` found the trigger: **clearcoat > 0** goes black on a
cold page; every other property (anisotropy, transmission, attenuation, sheen, emission, wood) is
fine. The defect is inside three-gpu-pathtracer 0.0.28's `WebGLPathTracer` (which the library
itself now marks deprecated) and depends on GPU state, consistent with a read of uninitialized GPU
memory. The fix here: the WebGL fallback renders without clearcoat (`MaterialFlags.clearcoat`).
Anodized and painted metal lose their thin clear layer only in the fallback.

Still open, smaller: on a cold WebGL page, RK-02's small translucent green sphere (acrylic) renders
black, though acrylic on RK-01 and on warm pages is fine. WebGPU renders it correctly.

## Materials

- Palette families render their **nominal** tint color, not the nudged palette color (ADR 0001).
- Shadow catcher: three-gpu-pathtracer 0.0.28's `matte` flag is a holdout (alpha 0, no shadow),
  so with an environment background the catcher is a visible ground plane in the environment's
  backdrop color. A transparent background composites a real one (below).
- Anodized and painted metal get a clearcoat from the library's PBR values.
- Acrylic and polycarbonate transmit; the tint becomes the attenuation color.
- Light parts are emissive, with the per-level strength from the library.
- Anisotropy gives `al_machined` its brushed look under WebGPU; the WebGL fallback ignores it
  ("Renderer" above).

## BVH builds

Every build goes through `buildPathTracerScene()` in `src/render/bvh.ts`. Before a build the booth
shows "Preparing model…" and waits for one paint. Builds happen when a model loads and when the
backdrop or shadow catcher changes or turns with the camera.

- **WebGPU** builds each mesh's BVH in background workers (`src/render/bvh-worker.ts`, through
  the tracer's `setBVHWorker` / `setSceneAsync`), and the note shows a percentage. The worker is
  three-mesh-bvh's own worker script, bundled with Vite's `?worker&inline` and started from a
  `blob:` URL, so the single-file build stays self-contained and the multi-file build makes no
  request after load. The CSP allows `worker-src blob:` for it. `?bvhworker=0` builds on the main
  thread instead, for comparison.
- **WebGL** (the fallback) still builds on the main thread.
- Progress is reported in whole percents at most every 200 ms. Reporting every finished mesh
  re-rendered the app (and its parts list) thousands of times: a 2,000-part model took 126 s to
  prepare instead of 1.3 s.

Measured in Chrome on the M5 with WebGPU (synthetic models, one mesh per part as Onshape exports):

| Model | Main thread: load to ready / longest freeze | Workers: load to ready / longest freeze |
| --- | --- | --- |
| 1M triangles, 2,000 meshes | 1.4 s / 0.77 s | 1.3 s / 0.44 s |
| 2M triangles, 4,000 meshes | 2.8 s / 1.62 s | 2.7 s / 0.86 s |

The freezes left are the glTF parse (about 160 ms per million triangles) and the tracer's scene
upload after the BVHs (about 260 ms), which run on the main thread either way.

### Big models and GPU failures

The WebGPU tracer packs the whole model into storage buffers. With WebGPU's default limits a
binding stops at 128 MiB, and a 3.4 million triangle export needed 192 MB: the GPU rejected it,
reported the error only to the console, and the booth drew nothing (2026-12-10). The booth now asks
the adapter for its own `maxStorageBufferBindingSize` and `maxBufferSize` (`bufferLimits()` in
`src/render/backend-webgpu.ts`), which is 4 GiB on Apple silicon. Measured in Chrome on the M5:

| Synthetic model | Default limits | Adapter limits: load to first sample |
| --- | --- | --- |
| 2.66M triangles, 1,300 meshes | renders | — |
| 3.48M triangles, 1,700 meshes | fails (192 MB binding) | 4 s |
| 8.2M triangles, 4,000 meshes | — | 12 s |
| 12.3M triangles, 6,000 meshes | — | 45 s |

The 2 million triangle warning stays: past it, loading and rendering get slow. When rendering does
fail, the student sees why instead of a blank preview (`src/render/failure.ts`):

- A WebGPU error nothing catches (a buffer over a limit, out of memory) or a failed BVH build stops
  tracing, shows "The booth couldn't render this model (N triangles)" with advice to re-export at
  Coarse, and disables Render. Loading another model clears it.
- A lost WebGPU device or WebGL context asks for a reload.

`?gpulimits=default` keeps WebGPU's default limits, to reproduce the failure; the e2e test "a
model too big for the GPU says so" uses it (Chrome with WebGPU only, so not in CI).

## Lighting

Scene panel, **Lighting** (ADR 0009, `src/scene/lighting.ts`):

- **Fill light** (the environment's light), −2 to +2 stops: `environmentIntensity` and `backgroundIntensity` are
  `2^(preset exposureEv + intensityEv)`.
- **Turn environment**: the HDRI's rotation (`rotationDeg`), as before.
- **Background → White, like Onshape** (the default, from `studio_white`): the tracer renders like
  Transparent; Save PNG runs the transparent composite, then `flattenOnWhite` lays it over white with
  the ground shadow at the preset's `shadowOpacity`. The preview shows the gray floor that catches
  the shadow over a white canvas.
- **Key light**: a `DirectionalLight` the path tracer samples (`Booth.applyKeyLight`), with
  strength, direction and height. The direction is relative to the camera, so the booth re-aims it
  (`tracer.updateLights()`) whenever the camera's azimuth changes.

Tone mapping is Khronos PBR Neutral (`NeutralToneMapping`, from `look.json`), as in Blender. The
default `studio_white` uses the dark studio HDRI at −5 stops plus a key light from the upper right,
and matches Onshape's shaded colors (ADR 0009 has the measurements); the setup file saves
`environment.intensityEv` and `environment.keyLight`, and the queue renders them the same way
(`shared/presets/PRESETS.md`, Lighting). The Render panel's **Turning it in** note tells students
that the setup file plus the GLB is what the render queue uses.

## Transparent background

Scene > Background: **Sweep or environment** (the default) or **Transparent (PNG)**. Transparent
hides the sweep and the environment behind the model (`scene.background = null`, so camera rays
that miss write alpha 0); the environment still lights the model and shows in its reflections.
The canvas shows a checkerboard where the PNG will be see-through.

**Keep the ground shadow** (on by default, the `groundShadow` field; the sweep's own **Shadow
catcher** checkbox is the separate `shadowCatcher` field, and each mode keeps its setting when you
switch back and forth) adds a
Lambertian ground plane in the backdrop color and, when the PNG is saved, turns it into a shadow
catcher (`src/render/transparent.ts`): the booth reads the tracer's float accumulation buffer,
rasterizes a 2× supersampled model/ground mask, and compares each ground pixel with the
unshadowed floor brightness, which is known in closed form (albedo × the environment's
irradiance on a level surface ÷ π, integrated from the HDRI's pixels). Ground pixels become black
with alpha = shadow strength; lit floor becomes fully transparent; the model keeps its color at
alpha 255. Shadows under 3% are dropped so sampling noise doesn't haze the floor. Limits: no
reflections of the model in the floor; with depth of field, the blurred rim of an out-of-focus
model over the floor is partly cut away; the preview shows the plain ground (the composite happens
only in the saved PNG). Turning the ground shadow off leaves the model floating with no shadow.

Provenance records `background.mode` and `background.groundShadow` ("composited" or "none").

## Depth of field

Camera > **Depth of field** (off by default) with an aperture from f/1.4 to f/22 (default f/2.8; at student-model scale f/5.6 and up look nearly all sharp).
With it on, a click on the image (a press that moves under 4 px; longer drags still orbit)
raycasts the model and focuses on the point hit; a click that misses says so. The booth keeps
that point in focus as the camera orbits, and "Focus on the model center" clears it. The UI shows
the focus distance and an estimate of the sharp zone. The renderer uses three-gpu-pathtracer's
`PhysicalCamera` with `filmGauge` set to the framing's 36 mm sensor, so its aperture is the real
focal length ÷ f-stop, and round bokeh (`apertureBlades` 0). The focus distance shown and saved is
the straight-line distance from the camera to the clicked point. The tracer's own `focusDistance`
is measured from where its rays start, on the near clip plane, so the booth subtracts that stretch
(`tracerFocusDistance` in `src/framing/focus.ts`).

## Render-time estimates

`src/render/progress.ts`. Each quality button shows how long that render should take ("Good 256 ·
about 1.5 min"), and while rendering the bar and the "time left" follow an estimate, not just the
sample count.

- **Before a render**, from the preview: it's path traced too, so Booth times it once it reaches
  its 32 samples (`previewPixelRate`, pixel-samples per second, so it stays valid when the output
  size changes). WebGPU's speed follows pixel count (the tracer does a fixed amount of work per
  frame): full-size speed = preview pixel speed ÷ output pixels, within about 6% on RK-01, RK-02,
  the Skadis board and a 1M-triangle model. The WebGL preview is held to the display's frame rate
  (15 samples/s), so WebGL estimates use a measured factor of 2.7 and are rougher (about ±30%).
  Time past 3 minutes is stretched by 1.2 for the fanless Airs slowing down when hot (S8).
- **During a render**: the speed over the last 10 seconds (`RateWindow`), blended with the
  pre-render estimate over the first 10 seconds of sampling; start-up before the first sample
  isn't counted. The bar shows estimated time done ÷ total and never moves backward.
- Checked in Chrome on the M5 (Good, 1080p): RK-02 on WebGPU estimated "about 1.5 min", took 90 s,
  and the countdown read 85 s left 3 s in; a 1M-triangle model estimated "about 1.5 min", took
  102 s, and read 98 s left 4 s in; RK-02 on WebGL estimated "about 50 s" and took 62 s, and the
  countdown was right within about 10 s.

## Rendering and saving

The canvas drawing buffer is the chosen output's size (1920×1080 for a slide); CSS scales it to
the window. Before you press Render, the booth previews at 35% size and stops at 32 samples.
Render samples at full size up to the quality preset from `shared/presets/outputs.json`
(Draft 64, Good 256, Final 1024). Save PNG calls `canvas.toBlob()` right after `renderSample()`
in the same animation frame, then inserts a `tEXt` chunk with keyword `RenderKit` holding JSON:
booth version, materials hash, output, quality and samples, camera (with `dof` and the focus
distance used), environment (with `background` and `encoding`: `ultrahdr`, `hdr`, or `fallback`),
`background` (mode and how the ground shadow was made), look, and each part's resolver result and
rendered material. The GLB's file name is left out on purpose.

## `.renderbooth.json`

```json
{
  "format": "renderbooth",
  "schemaVersion": 2,
  "boothVersion": "0.1.0",
  "savedAt": "2026-11-24T12:00:00.000Z",
  "overrides": { "Base plate": { "family": "al_anodized", "tint": "blue", "level": null } },
  "colorOverrides": { "#7b2d43": { "family": "plastic_matte", "tint": "red", "level": null } },
  "camera": {
    "view": "hero", "azimuthDeg": 35, "elevationDeg": 20, "focalLengthMm": 50, "margin": 0.08,
    "dof": { "enabled": true, "fStop": 2.8, "focusDistanceM": 0.412, "focusPoint": [0.01, -0.02, 0.03] }
  },
  "environment": {
    "id": "studio_soft", "rotationDeg": 0, "backdrop": { "enabled": true, "rgb": [240, 240, 240] },
    "shadowCatcher": false, "groundShadow": true, "background": "sweep"
  },
  "output": { "id": "slide_16x9", "quality": "good" },
  "model": { "upAxis": "+Z" }
}
```

`schemaVersion` 2 added `model.upAxis`: which GLB axis points up, one of `"auto"`, `"+Y"`,
`"+Z"`, `"-Y"`, `"-Z"`, `"+X"`, `"-X"`. The booth reads versions 1 and 2 and always writes 2;
a version 1 file (no `model`) means `"auto"`, and an unknown value means `"auto"` with a warning.
The render queue and the student Blender package read it the same way
(`shared/sidecar/vectors/up_axis.json`). A booth from before version 2 refuses a version 2 file
rather than silently ignoring the turn.

`camera.dof`, `environment.background` and `environment.groundShadow` are optional (files
without them load with depth of field off and the sweep background). `focusPoint` is the clicked
point in the presets frame (Z up, meters), or null for the model center; it is what the render
queue focuses on. `focusDistanceM` is the straight-line distance from the booth's camera to that
point in meters, as rendered; it is informational only (the queue ignores it and refocuses every
view on `focusPoint`). `background` is `"sweep"` or `"transparent"`.

`shadowCatcher` and `groundShadow` are two settings. `shadowCatcher` is the sweep mode catcher
floor (used when the backdrop is off; the preset's value unless changed). `groundShadow` is
transparent mode's "Keep the ground shadow" (default `true`). Files saved before `groundShadow`
existed used `shadowCatcher` for both, so a file without `groundShadow` reads as follows: saved
with `"background": "transparent"`, `groundShadow = shadowCatcher ?? true` and the sweep catcher
is the preset's; otherwise `shadowCatcher` is the sweep catcher and `groundShadow` is `true`. The
render queue reads them the same way; both sides run the cases in
`shared/sidecar/vectors/shadows.json`.

Part keys are the glTF node name exactly as written, which is what the render queue reads, or
`h:<8 hex>` (FNV-1a of triangle count and the bounding box at 0.1 mm) for unnamed parts. Parts
that share a name share a key. This matches the queue's provisional sidecar shape; the booth adds
`format`, `boothVersion`, `savedAt`, and `colorOverrides`, which the queue ignores, and reads
files without `format`. Precedence: part override, then
color override ("All this color"), then the resolver. Open the GLB and the setup file together
(multi-select or drop both); the booth reports overrides that no longer match a part. Unknown
materials, views, and environments are dropped with a warning instead of failing the load.

## Accessibility

Target: WCAG 2.1 AA. `e2e/a11y.spec.ts` runs in all four projects (both builds, Chromium and
WebKit) and needs no GPU, so it runs on CI too. It uses `@axe-core/playwright` (a dev dependency
pinned with `axe-core` 4.14.0 through `pnpm.overrides`; it never reaches the page).

What is covered and checked automatically:

- **axe-core** with the `wcag2a`, `wcag2aa`, `wcag21a` and `wcag21aa` rules, in light and dark
  color schemes: on the empty booth, after loading a small GLB, and with depth of field and the
  transparent background on (that last scan is skipped in Chromium on CI, where software WebGL
  keeps the page too busy; WebKit on CI and both engines locally still run it). Any serious or
  critical violation fails the test; the full results are attached to each test and summarized
  in the log.
- **Names.** Every control has a label: selects, checkboxes, sliders (with `aria-valuetext` such as
  "50 mm"), the aperture (f-stop) select, the color input, the progress bar, the file input
  ("Open GLB or setup…"), and the part list's family, tint and brightness selects, which name
  their part ("Tint for Base plate"). "All this color" and "Reset" are described by their part's
  name. The quality and view buttons are labeled groups with `aria-pressed`.
- **Keyboard.** The file input is visually hidden but focusable inside its "Open GLB or setup…"
  label, which shows the focus ring. Before a model is loaded, the drop zone has a "Choose a
  file…" button. The canvas is focusable: arrow keys orbit 15° per press, + and − change the
  margin. Depth of field focuses on the model center by default, so clicking the canvas to focus
  elsewhere is optional; "Focus on the model center" undoes it. Every focusable element gets a
  2 px accent `:focus-visible` ring.
- **Live regions.** Errors sit in a `role="alert"` region; "Loading…", "Preparing model…", the
  load notes and the focus-miss note sit in `role="status"` regions. Render progress is announced
  only when a render starts and when it finishes ("Render done at 64 samples. Save PNG is
  ready."), never per sample: the sample counter and progress bar are not live.
- **Contrast.** Text is at least 4.5:1 and control outlines at least 3:1 against the panel and
  page in both themes (`--control-line`; the dark theme's primary button uses dark text,
  `--on-accent`).
- **Structure.** `lang="en"`, one `h1`, landmarks (header, main with the preview, settings and
  parts), and the parts table has a caption, column headers and a row header per part.
- **Reduced motion.** The booth has no CSS animation; `prefers-reduced-motion: reduce` turns off
  any animation or transition as a guard, and the test checks nothing animates.

Still a human step for Bill (VoiceOver in Chrome on a Mac, Command-F5 to turn it on):

- Tab through the whole page in Chrome and check the order and the focus ring.
- Open a GLB with the keyboard only (Open GLB or setup…, then the file dialog), and check that
  VoiceOver reads "Preparing model…", any notes, and an error for a bad file.
- Start a Draft render and check that VoiceOver says "Rendering" once and the done message once,
  without reading every sample.
- Read the parts table with the VoiceOver table commands (Control-Option-arrows): headers and
  part names should be read with each cell.
- Check that the canvas reads as "Render preview" with its arrow-key hint, and that the arrow keys
  orbit while VoiceOver is on (VoiceOver may need Control-Option-Shift-Down to interact first).
- Check zoom to 200% (Command-+) still leaves every control usable.
