// The path tracer behind the booth (ADR 0007): WebGPU's `WebGPUPathTracer` in Chrome, with the
// WebGL `WebGLPathTracer` as the automatic fallback. Booth (render/booth.ts) talks to this
// interface only, so features like PNG saving and the transparent-background composite work the
// same way on both.
import {
  DoubleSide,
  Mesh,
  MeshBasicMaterial,
  SRGBColorSpace,
  WebGLRenderTarget,
  WebGLRenderer,
  type Camera,
  type Material,
  type Object3D,
  type Scene,
} from 'three';
import { WebGLPathTracer } from 'three-gpu-pathtracer';
import { LOOK, lookToneMapping } from '../presets/presets';

export type RendererKind = 'webgpu' | 'webgl';

/** Linear (working color space) RGBA floats, bottom row first, as WebGL reads them. */
export interface LinearImage {
  readonly data: Float32Array;
  readonly width: number;
  readonly height: number;
}

export interface TracerBackend {
  readonly kind: RendererKind;
  /** Average samples per pixel. WebGPU measures it asynchronously, so it can lag a few frames. */
  readonly samples: number;
  setSize(width: number, height: number): void;
  /** Fraction of the output size the tracer renders at (the preview uses less than 1). */
  setRenderScale(scale: number): void;
  /** Builds the BVH and uploads the scene. Blocks the main thread (render/bvh.ts). */
  setScene(scene: Scene, camera: Camera): void;
  /**
   * Builds the mesh BVHs in background workers, then uploads the scene, so the page stays
   * responsive. Only the WebGPU backend has it (render/bvh-worker.ts); `onProgress` gets 0..1.
   */
  setSceneAsync?(scene: Scene, camera: Camera, onProgress: (fraction: number) => void): Promise<void>;
  updateMaterials(): void;
  updateEnvironment(): void;
  /** Re-reads the scene's lights (the key light) after one was added, removed or changed. */
  updateLights(): void;
  updateCamera(): void;
  reset(): void;
  /** Accumulates one round of samples (unless paused) and presents the image to the canvas. */
  renderSample(pause: boolean): void;
  /** The traced image before tone mapping, for the transparent-background composite. */
  readLinear(): Promise<LinearImage>;
  /**
   * Rasterizes `scene` with plain unlit materials into an RGBA8 image of the given size, bottom
   * row first. `paint` swaps the materials in and returns a function that puts them back.
   */
  rasterize(scene: Scene, camera: Camera, width: number, height: number, paint: () => () => void): Promise<Uint8Array>;
  dispose(): void;
}

export interface WebGPUProbe {
  readonly available: boolean;
  readonly reason: string;
}

interface GpuLike {
  requestAdapter(o?: { powerPreference?: string }): Promise<unknown>;
}

/** Checks for a WebGPU adapter without touching the canvas. Never throws. */
export async function probeWebGPU(): Promise<WebGPUProbe> {
  const gpu = (navigator as Navigator & { gpu?: GpuLike }).gpu;
  if (!gpu) return { available: false, reason: 'this browser has no WebGPU (navigator.gpu is missing)' };
  try {
    const adapter = await gpu.requestAdapter({ powerPreference: 'high-performance' });
    return adapter ? { available: true, reason: 'ok' } : { available: false, reason: 'no WebGPU adapter (requestAdapter returned null)' };
  } catch (e) {
    return { available: false, reason: `requestAdapter failed: ${String(e)}` };
  }
}

/** The WebGL fallback: the booth's original renderer. */
export class WebGLBackend implements TracerBackend {
  readonly kind = 'webgl' as const;
  readonly renderer: WebGLRenderer;
  private readonly tracer: WebGLPathTracer;

  constructor(canvas: HTMLCanvasElement) {
    // alpha: true so a transparent background reaches the PNG. With a sweep or an environment
    // background every pixel is opaque anyway.
    this.renderer = new WebGLRenderer({ canvas, antialias: false, alpha: true, premultipliedAlpha: true, powerPreference: 'high-performance' });
    this.renderer.setClearColor(0x000000, 0);
    this.renderer.setPixelRatio(1);
    this.renderer.toneMapping = lookToneMapping(); // look.json, the same in both renderers
    this.renderer.toneMappingExposure = 2 ** LOOK.exposureEv;
    this.renderer.outputColorSpace = SRGBColorSpace;
    this.tracer = new WebGLPathTracer(this.renderer);
    this.tracer.tiles.set(2, 2);
    this.tracer.minSamples = 1;
    this.tracer.fadeDuration = 0;
    this.tracer.renderDelay = 0;
    this.tracer.dynamicLowRes = false;
    this.tracer.rasterizeScene = true;
  }

  get samples(): number {
    return this.tracer.samples;
  }

  setSize(width: number, height: number): void {
    this.renderer.setSize(width, height, false);
  }

  setRenderScale(scale: number): void {
    this.tracer.renderScale = scale;
  }

  setScene(scene: Scene, camera: Camera): void {
    this.tracer.setScene(scene, camera);
  }

  updateMaterials(): void {
    this.tracer.updateMaterials();
  }

  updateEnvironment(): void {
    this.tracer.updateEnvironment();
  }

  updateLights(): void {
    this.tracer.updateLights();
  }

  updateCamera(): void {
    this.tracer.updateCamera();
  }

  reset(): void {
    this.tracer.reset();
  }

  renderSample(pause: boolean): void {
    this.tracer.pausePathTracing = pause;
    this.tracer.renderSample();
  }

  readLinear(): Promise<LinearImage> {
    const t = this.tracer.target;
    const data = new Float32Array(t.width * t.height * 4);
    this.renderer.readRenderTargetPixels(t, 0, 0, t.width, t.height, data);
    return Promise.resolve({ data, width: t.width, height: t.height });
  }

  rasterize(scene: Scene, camera: Camera, width: number, height: number, paint: () => () => void): Promise<Uint8Array> {
    const rt = new WebGLRenderTarget(width, height);
    const out = new Uint8Array(width * height * 4);
    const restore = paint();
    try {
      this.renderer.setRenderTarget(rt);
      this.renderer.setClearColor(0x000000, 0);
      this.renderer.clear();
      this.renderer.render(scene, camera);
      this.renderer.readRenderTargetPixels(rt, 0, 0, width, height, out);
    } finally {
      this.renderer.setRenderTarget(null);
      restore();
      rt.dispose();
    }
    return Promise.resolve(out);
  }

  dispose(): void {
    this.tracer.dispose();
    this.renderer.dispose();
  }
}

/** Flips an image's rows in place (top row first <-> bottom row first). */
export function flipRows<T extends Float32Array | Uint8Array>(data: T, width: number, height: number): T {
  const row = width * 4;
  const tmp = data.slice(0, row) as T;
  for (let y = 0; y < height >> 1; y++) {
    const a = y * row;
    const b = (height - 1 - y) * row;
    tmp.set(data.subarray(a, a + row));
    data.copyWithin(a, b, b + row);
    data.set(tmp, b);
  }
  return data;
}

/**
 * Swaps every mesh under `roots` to the given material and returns a function that puts the
 * originals back. For the model/ground mask (red model, green ground).
 */
export function swapMaterials(pairs: ReadonlyArray<readonly [Object3D | null, Material]>): () => void {
  const swapped: Array<[Mesh, Material | Material[]]> = [];
  for (const [root, m] of pairs) {
    root?.traverse((o) => {
      if (!(o instanceof Mesh)) return;
      swapped.push([o, o.material as Material | Material[]]);
      o.material = m;
    });
  }
  return () => {
    for (const [mesh, m] of swapped) mesh.material = m;
  };
}

/** The mask materials: model red, ground green (both sides, as the ground is a plane). */
export function maskMaterials(): { red: MeshBasicMaterial; green: MeshBasicMaterial } {
  return { red: new MeshBasicMaterial({ color: 0xff0000 }), green: new MeshBasicMaterial({ color: 0x00ff00, side: DoubleSide }) };
}
