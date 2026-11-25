// Thin adapters so the page drives the WebGL and WebGPU path tracers the same way.
import { AgXToneMapping, type PerspectiveCamera, type Scene, SRGBColorSpace, WebGLRenderer } from 'three';
import { WebGLPathTracer } from 'three-gpu-pathtracer';

export type TracerKind = 'webgl' | 'webgpu';

export interface TracerSettings {
  /** WebGL only: tiles per side. One sample takes tiles² renderSample calls. */
  tiles: number;
  bounces: number;
}

export interface Tracer {
  readonly kind: TracerKind;
  readonly canvas: HTMLCanvasElement;
  readonly info: Record<string, unknown>;
  setSize(w: number, h: number): void;
  /** Builds BVH and uploads the scene. Returns wall time in ms (main thread is blocked). */
  setScene(scene: Scene, camera: PerspectiveCamera): Promise<number>;
  updateEnvironment(): void;
  updateMaterials(): void;
  reset(): void;
  renderSample(): void;
  /** Latest known samples per pixel (WebGPU: polled asynchronously, see poll()). */
  samples(): number;
  poll(): Promise<void>;
  settingsSnapshot(): Record<string, unknown>;
  dispose(): void;
}

function newCanvas(): HTMLCanvasElement {
  const c = document.createElement('canvas');
  c.className = 'render';
  return c;
}

export function webglInfo(gl: WebGL2RenderingContext | WebGLRenderingContext): Record<string, unknown> {
  const ext = gl.getExtension('WEBGL_debug_renderer_info');
  return {
    vendor: ext ? gl.getParameter(ext.UNMASKED_VENDOR_WEBGL) : gl.getParameter(gl.VENDOR),
    renderer: ext ? gl.getParameter(ext.UNMASKED_RENDERER_WEBGL) : gl.getParameter(gl.RENDERER),
    version: gl.getParameter(gl.VERSION),
    maxTextureSize: gl.getParameter(gl.MAX_TEXTURE_SIZE),
    floatBlend: !!gl.getExtension('EXT_float_blend'),
  };
}

export class WebGLTracer implements Tracer {
  readonly kind = 'webgl' as const;
  readonly canvas = newCanvas();
  readonly renderer: WebGLRenderer;
  readonly pt: WebGLPathTracer;
  readonly info: Record<string, unknown>;

  constructor(private settings: TracerSettings) {
    this.renderer = new WebGLRenderer({
      canvas: this.canvas,
      antialias: false,
      alpha: true,
      premultipliedAlpha: true,
      preserveDrawingBuffer: false,
      powerPreference: 'high-performance',
    });
    this.renderer.setPixelRatio(1);
    this.renderer.toneMapping = AgXToneMapping;
    this.renderer.outputColorSpace = SRGBColorSpace;
    this.renderer.setClearColor(0x000000, 0);
    this.pt = new WebGLPathTracer(this.renderer);
    this.pt.renderDelay = 0;
    this.pt.minSamples = 0;
    this.pt.fadeDuration = 0;
    this.pt.dynamicLowRes = false;
    this.pt.rasterizeScene = false;
    this.pt.renderScale = 1;
    this.pt.tiles.set(settings.tiles, settings.tiles);
    this.pt.bounces = settings.bounces;
    this.info = webglInfo(this.renderer.getContext());
  }

  setSize(w: number, h: number): void {
    this.renderer.setSize(w, h, false);
  }

  async setScene(scene: Scene, camera: PerspectiveCamera): Promise<number> {
    const t0 = performance.now();
    this.pt.setScene(scene, camera);
    return performance.now() - t0;
  }

  updateEnvironment(): void {
    this.pt.updateEnvironment();
  }

  updateMaterials(): void {
    this.pt.updateMaterials();
  }

  reset(): void {
    this.pt.reset();
  }

  renderSample(): void {
    this.pt.renderSample();
  }

  samples(): number {
    return this.pt.samples;
  }

  async poll(): Promise<void> {}

  settingsSnapshot(): Record<string, unknown> {
    return {
      tiles: this.settings.tiles,
      bounces: this.pt.bounces,
      transmissiveBounces: this.pt.transmissiveBounces,
      filterGlossyFactor: this.pt.filterGlossyFactor,
      multipleImportanceSampling: this.pt.multipleImportanceSampling,
      textureSize: [this.pt.textureSize.x, this.pt.textureSize.y],
      bvh: 'main thread',
    };
  }

  dispose(): void {
    this.pt.dispose();
    this.renderer.dispose();
    this.renderer.forceContextLoss();
  }
}

export interface WebGPUProbe {
  available: boolean;
  reason: string;
  adapterInfo: Record<string, unknown> | null;
}

interface GpuAdapterLike {
  info?: { vendor: string; architecture: string; device: string; description: string };
}
interface GpuLike {
  requestAdapter(o?: { powerPreference?: string }): Promise<GpuAdapterLike | null>;
}

/** Checks for WebGPU without creating a renderer. Never throws. */
export async function probeWebGPU(): Promise<WebGPUProbe> {
  const gpu = (navigator as Navigator & { gpu?: GpuLike }).gpu;
  if (!gpu) return { available: false, reason: 'navigator.gpu is missing (WebGPU off or unsupported)', adapterInfo: null };
  try {
    const adapter = await gpu.requestAdapter({ powerPreference: 'high-performance' });
    if (!adapter) return { available: false, reason: 'requestAdapter() returned null', adapterInfo: null };
    const i = adapter.info;
    return {
      available: true,
      reason: 'ok',
      adapterInfo: i
        ? { vendor: i.vendor, architecture: i.architecture, device: i.device, description: i.description }
        : null,
    };
  } catch (e) {
    return { available: false, reason: `requestAdapter() threw: ${String(e)}`, adapterInfo: null };
  }
}

/** Created through a dynamic import so the WebGL path never loads the WebGPU build of three. */
export async function createWebGPUTracer(settings: TracerSettings): Promise<Tracer> {
  const THREE = await import('three/webgpu');
  const { WebGPUPathTracer } = await import('three-gpu-pathtracer/webgpu');
  const canvas = newCanvas();
  const renderer = new THREE.WebGPURenderer({ canvas, antialias: false, alpha: true });
  await renderer.init();
  const backend = (renderer as unknown as { backend: { isWebGPUBackend?: boolean } }).backend;
  if (!backend.isWebGPUBackend) {
    renderer.dispose();
    throw new Error('WebGPURenderer fell back to its WebGL2 backend, so WebGPU is not usable here');
  }
  renderer.setPixelRatio(1);
  renderer.toneMapping = AgXToneMapping;
  renderer.outputColorSpace = SRGBColorSpace;
  const pt = new WebGPUPathTracer(renderer);
  pt.renderDelay = 0;
  pt.fadeDuration = 0;
  pt.minSamples = 1;
  pt.dynamicLowRes = false;
  pt.renderScale = 1;
  pt.maxBounces = settings.bounces;
  let last = 0;
  let polling = false;
  const probe = await probeWebGPU();

  return {
    kind: 'webgpu',
    canvas,
    info: { adapter: probe.adapterInfo, backend: 'WebGPU' },
    setSize(w, h) {
      renderer.setSize(w, h, false);
    },
    async setScene(scene, camera) {
      const t0 = performance.now();
      pt.setScene(scene, camera);
      return performance.now() - t0;
    },
    updateEnvironment() {
      pt.updateEnvironment();
    },
    updateMaterials() {
      pt.updateMaterials();
    },
    reset() {
      pt.reset();
      last = 0;
    },
    renderSample() {
      pt.renderSample();
    },
    samples() {
      return last;
    },
    async poll() {
      if (polling) return;
      polling = true;
      try {
        const c = await pt.getSampleCountsAsync();
        last = c.avg;
      } finally {
        polling = false;
      }
    },
    settingsSnapshot() {
      return {
        maxBounces: pt.maxBounces,
        adaptiveFrameBudget: pt.adaptiveFrameBudget,
        targetFrameTime: pt.targetFrameTime,
        multipleImportanceSampling: pt.multipleImportanceSampling,
        filterGlossyFactor: pt.filterGlossyFactor,
        bvh: 'main thread',
      };
    },
    dispose() {
      pt.dispose();
      renderer.dispose();
    },
  };
}
