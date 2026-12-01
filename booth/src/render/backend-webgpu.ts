// The WebGPU path tracer (ADR 0007). Imported statically, not on demand: the booth makes no network
// requests after the page loads, and a dynamic import would fetch a chunk from the multi-file build.
// The scene itself stays plain `three` objects: `three/webgpu` shares three's core
// (build/three.core.js), so meshes, materials and textures are the same classes in both renderers.
import { AgXToneMapping, SRGBColorSpace, type Camera, type Scene, type Texture } from 'three';
import { RenderTarget, WebGPURenderer } from 'three/webgpu';
import { WebGPUPathTracer } from 'three-gpu-pathtracer/webgpu';
import { LOOK } from '../presets/presets';
import { flipRows, type LinearImage, type TracerBackend } from './backend';
import { InlineBVHWorker } from './bvh-worker';

interface ReadableTarget {
  readonly textures: readonly Texture[];
}

/** How often the average sample count is measured (it's a GPU readback). */
const POLL_MS = 200;

export async function createWebGPUBackend(canvas: HTMLCanvasElement): Promise<TracerBackend> {
  const renderer = new WebGPURenderer({ canvas, antialias: false, alpha: true });
  await renderer.init();
  const backend = (renderer as unknown as { backend: { isWebGPUBackend?: boolean } }).backend;
  if (!backend.isWebGPUBackend) {
    renderer.dispose();
    throw new Error('WebGPURenderer fell back to WebGL 2, so WebGPU is not usable here');
  }
  renderer.setPixelRatio(1);
  renderer.setClearColor(0x000000, 0);
  renderer.toneMapping = AgXToneMapping; // look.json: AgX in both renderers
  renderer.toneMappingExposure = 2 ** LOOK.exposureEv;
  renderer.outputColorSpace = SRGBColorSpace;

  const pt = new WebGPUPathTracer(renderer);
  pt.renderDelay = 0;
  pt.fadeDuration = 0;
  pt.minSamples = 1;
  pt.dynamicLowRes = false;
  pt.renderScale = 1;
  // ?bvhworker=0 builds the BVH on the main thread instead (for comparing the freeze).
  const useWorker = new URLSearchParams(location.search).get('bvhworker') !== '0';
  if (useWorker) pt.setBVHWorker(InlineBVHWorker);
  let onBuildProgress: ((fraction: number) => void) | null = null;
  pt.addEventListener('progress', (e) => {
    if (e.stage === 'building' && typeof e.progress === 'number') onBuildProgress?.(e.progress);
  });

  let samples = 0;
  let generation = 0;
  let polling = false;
  let lastPoll = 0;
  let disposed = false;

  const poll = (): void => {
    const now = performance.now();
    if (polling || disposed || now - lastPoll < POLL_MS) return;
    polling = true;
    lastPoll = now;
    const gen = generation;
    void pt
      .getSampleCountsAsync()
      .then((c) => {
        // A reset since the request started makes the count stale.
        if (gen === generation) samples = c.avg;
      })
      .catch(() => undefined)
      .finally(() => {
        polling = false;
      });
  };

  return {
    kind: 'webgpu',
    get samples() {
      return samples;
    },
    setSize(width, height) {
      renderer.setSize(width, height, false);
    },
    setRenderScale(scale) {
      pt.renderScale = scale;
    },
    setScene(scene: Scene, camera: Camera) {
      pt.setScene(scene, camera);
      generation++;
      samples = 0;
    },
    ...(useWorker
      ? {
          async setSceneAsync(scene: Scene, camera: Camera, onProgress: (fraction: number) => void) {
            onBuildProgress = onProgress;
            try {
              await pt.setSceneAsync(scene, camera);
            } finally {
              onBuildProgress = null;
            }
            generation++;
            samples = 0;
          },
        }
      : {}),
    updateMaterials() {
      pt.updateMaterials();
    },
    updateEnvironment() {
      pt.updateEnvironment();
    },
    updateCamera() {
      pt.updateCamera();
    },
    reset() {
      pt.reset();
      generation++;
      samples = 0;
    },
    renderSample(pause) {
      pt.pause = pause;
      pt.renderSample();
      poll();
    },
    async readLinear(): Promise<LinearImage> {
      const target = pt.target;
      if (!target) throw new Error('the WebGPU tracer has no image yet');
      const { width, height } = target.image as { width: number; height: number };
      const raw = await renderer.readRenderTargetPixelsAsync({ textures: [target] } as unknown as ReadableTarget as never, 0, 0, width, height);
      const data = flipRows(new Float32Array((raw as Float32Array).buffer.slice(0)), width, height);
      return { data, width, height };
    },
    async rasterize(scene, camera, width, height, paint) {
      const rt = new RenderTarget(width, height);
      // Put the materials back as soon as the draw is queued, before awaiting the readback, so the
      // render loop never sees the mask materials.
      const restore = paint();
      try {
        renderer.setRenderTarget(rt);
        renderer.setClearColor(0x000000, 0);
        renderer.clear();
        renderer.render(scene, camera);
      } finally {
        renderer.setRenderTarget(null);
        restore();
      }
      try {
        const raw = await renderer.readRenderTargetPixelsAsync(rt, 0, 0, width, height);
        return flipRows(new Uint8Array((raw as Uint8Array).buffer.slice(0)), width, height);
      } finally {
        rt.dispose();
      }
    },
    dispose() {
      disposed = true;
      pt.dispose();
      renderer.dispose();
    },
  };
}
