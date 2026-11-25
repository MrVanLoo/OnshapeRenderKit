# Render Booth

Static web app that path traces Onshape GLBs on the student's own GPU (docs/plan.md, Component B).
It makes no network requests after the page loads, and the browser enforces that with a CSP
`connect-src 'none'`.

Stack: Vite 8, strict TypeScript, Preact, three.js 0.187.0 (the version three-gpu-pathtracer
0.0.28 declares as its floor), `WebGLPathTracer` from three-gpu-pathtracer. Every dependency is
pinned to an exact version.

## Commands

```bash
pnpm -C booth install
pnpm -C booth dev            # http://localhost:5173, relaxed CSP so HMR works
pnpm -C booth test           # Vitest: resolver vectors, framing, materials, PNG chunks, setup files
pnpm -C booth typecheck
pnpm -C booth build          # dist/, strict CSP, deploys to GitHub Pages or billvanloo.com
pnpm -C booth build:single   # dist-single/booth.html, everything inline, checked under 15 MB
pnpm -C booth check-size     # just the size and inline check
pnpm -C booth exec playwright install chromium   # once
pnpm -C booth test:e2e       # Playwright smoke tests against both builds
```

`src/generated/materials.ts` is written by `shared/codegen/gen.py`. Don't edit it.

## HDRIs

HDRIs are never committed. Run `python shared/assets/fetch_assets.py` to download them into
`assets-cache/booth/`, then build. The build embeds every HDRI it finds there into the bundle
(as base64), because `connect-src 'none'` blocks `fetch()` of any URL, same-origin included.
Missing HDRIs are normal (fresh clone, CI): the booth uses a neutral gradient environment, marks
the environment "(neutral)" in the menu, and records `"hdri": "fallback"` in PNG provenance.

- `BOOTH_ASSETS_DIR=/path` reads HDRIs from another folder.
- `BOOTH_EMBED_HDRI=0` leaves them out, for a small build.
- `BOOTH_DEV_STRICT_CSP=1 pnpm -C booth dev` serves dev with the build's strict CSP. The app
  runs, but the CSP blocks Vite's HMR websocket and the inline `<style>` tags Vite uses for CSS
  in dev, so the page is unstyled and doesn't hot-reload. That's why dev gets a
  relaxed policy (`connect-src 'self' ws: wss:`, `style-src 'unsafe-inline'`) and builds don't.

Four 1K `.hdr` files add roughly 8 to 10 MB to the single-file build; `check-size` fails it if
the total goes over 15 MB.

## Wood textures

`shared/materials/WOOD.md` is the spec. `scripts/wood-plugin.ts` reads the Color, Roughness and
NormalGL JPGs out of the 1K zips in `assets-cache/booth/` (never the bundled `.blend`), downscales
them to 512 px with macOS `sips`, and embeds them as `virtual:booth-wood`. Without the zips, or
without `sips`, the build embeds none and wood parts render in their flat tint. At load time every
part gets box-projected wood coordinates (`src/uv/`), so any part can be switched to a wood.

Single-file sizes measured 2026-11-25: no wood 8.73 MB; 512 px with normal maps 10.16 MB (the
default); 1024 px 16.59 MB, over the limit.

- `BOOTH_EMBED_WOOD=0` leaves the wood maps out.
- `BOOTH_WOOD_SIZE=1024` changes the size (`0` embeds the 1K originals as they are, no `sips`).
- `BOOTH_WOOD_QUALITY=80` sets the JPEG quality of the downscaled maps.
- `BOOTH_WOOD_NORMALS=0` leaves out the normal maps.

## What's provisional until spike S1

S1 hasn't run, so nothing here knows how Onshape writes GLBs yet. `shared/glb/GLB.md` will hold
the rules. Until then:

- `src/glb/normalize.ts` applies glTF defaults (Y up, meters), then puts the model on the floor and
  centers it. The UI says the rules are provisional.
- `src/glb/merge.ts` is a pass-through. It will merge Onshape's per-face primitives into one mesh
  per part and material.
- Parts are the glTF nodes that own meshes (`src/model/load.ts`).
- Wood families render in their tint color without a texture (box-projected UVs wait for S1).

## Layout

| Path | What |
| --- | --- |
| `src/resolver/` | Material resolver, spec `shared/resolver/RESOLVER.md` |
| `src/framing/` | Camera placement from `shared/presets/PRESETS.md`, pure and tested |
| `src/materials/` | Library lookups and `MeshPhysicalMaterial` specs |
| `src/model/` | GLB loading, parts, part keys, override layering |
| `src/setup/` | `.renderbooth.json` read, write, and reapply |
| `src/png/` | PNG `tEXt` chunk writer |
| `src/render/` | The `WebGLPathTracer` wrapper and progress math |
| `src/scene/` | Environments, backdrop sweep |
| `src/app/` | Preact UI and PNG provenance |
| `e2e/` | Playwright smoke tests; GLBs are generated at test time with `@gltf-transform/core` |

## Materials

- Palette families render their **nominal** tint color, not the nudged palette color (ADR 0001).
- Shadow catcher: three-gpu-pathtracer 0.0.28's `matte` flag is a holdout (alpha 0, no shadow),
  so for now the catcher is a visible ground plane in the environment's backdrop color.
- Anodized and painted metal get a clearcoat from the library's PBR values.
- Acrylic and polycarbonate transmit; the tint becomes the attenuation color.
- Light parts are emissive, with the per-level strength from the library.
- Anisotropy is off. `?anisotropy=1` turns it on for spike S8; three-gpu-pathtracer 0.0.28's
  WebGL tracer ignores it either way.

## BVH builds

The path tracer's BVH is built on the main thread for now (Bill's call, pending spike S8). Every
build goes through `buildPathTracerScene()` in `src/render/bvh.ts`, so a worker can replace it
there alone. Before a build the booth shows "Preparing model…" and waits for one paint. Builds
happen when a model loads and when the backdrop or shadow catcher changes or turns with the camera.

## Rendering and saving

The canvas drawing buffer is the chosen output's size (1920×1080 for a slide); CSS scales it to
the window. Before you press Render, the booth previews at 35% size and stops at 32 samples.
Render samples at full size up to the quality preset from `shared/presets/outputs.json`
(Draft 64, Good 256, Final 1024). Save PNG calls `canvas.toBlob()` right after `renderSample()`
in the same animation frame, then inserts a `tEXt` chunk with keyword `RenderKit` holding JSON:
booth version, materials hash, output, quality and samples, camera, environment, look, and each
part's resolver result and rendered material. The GLB's file name is left out on purpose.

## `.renderbooth.json`

```json
{
  "format": "renderbooth",
  "schemaVersion": 1,
  "boothVersion": "0.1.0",
  "savedAt": "2026-11-24T12:00:00.000Z",
  "overrides": { "Base plate": { "family": "al_anodized", "tint": "blue", "level": null } },
  "colorOverrides": { "#7b2d43": { "family": "plastic_matte", "tint": "red", "level": null } },
  "camera": { "view": "hero", "azimuthDeg": 35, "elevationDeg": 20, "focalLengthMm": 50, "margin": 0.08 },
  "environment": { "id": "studio_soft", "rotationDeg": 0, "backdrop": { "enabled": true, "rgb": [240, 240, 240] }, "shadowCatcher": false },
  "output": { "id": "slide_16x9", "quality": "good" }
}
```

Part keys are the glTF node name exactly as written, which is what the render queue reads, or
`h:<8 hex>` (FNV-1a of triangle count and the bounding box at 0.1 mm) for unnamed parts. Parts
that share a name share a key. This matches the queue's provisional sidecar shape; the booth adds
`format`, `boothVersion`, `savedAt`, and `colorOverrides`, which the queue ignores, and reads
files without `format`. Precedence: part override, then
color override ("All this color"), then the resolver. Open the GLB and the setup file together
(multi-select or drop both); the booth reports overrides that no longer match a part. Unknown
materials, views, and environments are dropped with a warning instead of failing the load.
