# ADR 0007: The booth renders with WebGPU

Date: 2026-11-28. Status: accepted (Bill).

## Context

`three-gpu-pathtracer@0.0.28` ships two path tracers: `WebGLPathTracer` and, under
`three-gpu-pathtracer/webgpu`, `WebGPUPathTracer`. The plan defaulted to WebGL for v1 unless spike
S8 showed WebGPU was stable in both Safari and Chrome. ADR 0006 then dropped Safari, so the
question became WebGL or WebGPU in Chrome on a student M4 MacBook Air.

S8 was run in Chrome 158 on Bill's M5 MacBook Air (8-core GPU, 16 GB, macOS 27.2.1, plugged in,
tab in front) on 2026-11-28, and converted to an M4 with S8's factors (GPU × 1.4, CPU × 1.15,
20% pass margin). The full tables are in `docs/spikes/S8.md`, "Chrome results and M4 estimates".

## The evidence

| Measure (Chrome, 1920×1080) | WebGL | WebGPU | Favors |
| --- | --- | --- | --- |
| Frame time while rendering, p95 (UI target under 100 ms) | 300 to 620 ms (M4: 345 to 715) | 18 ms (M4: 21) | **WebGPU, decisively** |
| Samples/s, swatch board (91 meshes, 271k tris) | 4.82 | 3.05 | WebGL (WebGPU 37% slower) |
| Samples/s, heavy 1M tris / 2,000 meshes | 2.07 | 2.71 | WebGPU (31% faster) |
| Good (256) at 1080p, 1M tris, M4 estimate (target 3 min, 2.4 with margin) | 2.9 min, fails the margin | 2.2 min, passes | WebGPU |
| Good (256) at 1080p, swatch board, M4 estimate | 73 s | 2.0 min | both pass; WebGL faster |
| Load + BVH, 1M tris (target 10 s) | 1.4 s (M4: 1.6) | 1.9 s, 4.7 s once (M4: 2.2 to 5.4) | both pass; WebGL faster |
| Anisotropy (brushed `al_machined`) | ignored (diff 2.57 vs noise 2.89) | honored (4.46 vs 0.12) | WebGPU |
| Clearcoat | honored (13.5 vs 2.0) | honored (1.35 vs 0.32) | tie |
| Transmission | honored (19.6 vs 2.4) | honored (7.7 vs 0.01) | tie |
| Transparent-background PNG | pass | pass | tie |
| Ultra HDR environment | works | works | tie |
| Light parts at Medium, fireflies at 256 | 0 | 0 (2 on a rerun) | tie |
| Errors or crashes in the run | none | none | tie |

Why the UI number decides it: the WebGL tracer renders one full 1080p sample per animation frame,
so while it renders the page answers clicks only every 0.3 to 0.6 seconds. Students change
materials, lighting and camera while the image refines, so that lag is what they'd feel most.
WebGPU sizes its own work per frame and keeps the page at about 55 frames a second. WebGL's
"tiles" setting might reduce the lag by splitting a sample across frames, at some cost in speed;
it wasn't tested.

## Decision

1. The booth renders with **`WebGPUPathTracer`** in Chrome.
2. **WebGL stays as the fallback**, used automatically when `navigator.gpu` or a WebGPU adapter is
   missing, or when the WebGPU tracer fails to set up. The booth shows which renderer it's using.
3. Anisotropy becomes available for `al_machined` (brushed look) under WebGPU. Under the WebGL
   fallback it stays roughness only, as the plan already says.

## Consequences

- The booth's renderer code (`booth/src/render/booth.ts`, `bvh.ts`) moves to the WebGPU tracer,
  keeping the WebGL path for the fallback. That's its own pull request, tested in Chrome by hand,
  since CI's headless Chromium has no real GPU.
- Light scenes (few triangles) render about a third slower than they would with WebGL; big
  student assemblies render faster. Most real student models are in between.
- `WebGPUPathTracer.setSceneAsync` needs a BVH worker. The booth can adopt it, which also helps
  the separate "BVH on the main thread or a worker" decision.
- The WebGPU tracer is newer and less used than the WebGL one, so expect more library churn.
  Keep three, three-gpu-pathtracer and three-mesh-bvh pinned and updated together
  (`docs/dependencies.md`).

## Revisit if

- Chrome's WebGPU regresses on the student Macs, or IT changes Chrome's GPU settings.
- Safari support comes back (ADR 0006); Safari's WebGPU was never measured.
- A real student M4 or RK-02 / RK-05 run disagrees with the M5 estimates. One Chrome run of the
  RK-02 fixture with both renderers would settle it.
- A three-gpu-pathtracer release makes the WebGL tracer interactive (for example, tiles by
  default) or drops WebGPU features.
- WebGL's "tiles" setting turns out to fix the UI lag at a small speed cost. That would remove
  WebGPU's main advantage, leaving anisotropy and speed on big models.
