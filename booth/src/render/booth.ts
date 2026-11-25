// The booth's renderer: one WebGLPathTracer drawing into a canvas sized to the chosen output (not
// the window; CSS scales the canvas to fit). Saving calls canvas.toBlob() right after
// renderSample() in the same task, so the drawing buffer still holds the image.
import {
  AgXToneMapping,
  BufferGeometry,
  Color,
  DoubleSide,
  Float32BufferAttribute,
  Group,
  Mesh,
  MeshPhysicalMaterial,
  PerspectiveCamera,
  PlaneGeometry,
  SRGBColorSpace,
  Scene,
  WebGLRenderer,
  type Material,
} from 'three';
import { WebGLPathTracer } from 'three-gpu-pathtracer';
import { afterNextPaint, buildPathTracerScene } from './bvh';
import { placeCamera, presetToThree, type Box3Like, type CameraParams } from '../framing/framing';
import type { Rgb } from '../generated/materials';
import { buildMaterial, type MaterialSpec } from '../materials/physical';
import type { LoadedModel } from '../model/load';
import { LOOK, environment as envPreset } from '../presets/presets';
import { loadEnvironment, type LoadedEnvironment } from '../scene/environment';
import { sweepDims, sweepProfile } from '../scene/sweep';
import { boundingSphere } from '../framing/framing';
import type { EnvironmentState } from '../setup/renderbooth';

const DEG = Math.PI / 180;

export interface BoothStatus {
  readonly samples: number;
  readonly target: number;
  readonly elapsedMs: number;
  readonly rendering: boolean;
  readonly preparing: boolean;
}

export type SaveCallback = (blob: Blob | null, samples: number) => void;

/** While not in a final render, sample at this fraction of the output size and stop early. */
export const PREVIEW_SCALE = 0.35;
export const PREVIEW_SAMPLES = 32;

export class Booth {
  readonly renderer: WebGLRenderer;
  private readonly tracer: WebGLPathTracer;
  private readonly scene = new Scene();
  private readonly camera = new PerspectiveCamera(40, 16 / 9, 0.01, 1000);
  private readonly stage = new Group();
  private model: LoadedModel | null = null;
  private sweep: Mesh | null = null;
  private catcher: Mesh | null = null;
  private sweepYawDeg = 0;
  private box: Box3Like = { min: [-0.05, -0.05, 0], max: [0.05, 0.05, 0.1] };
  private width = 1920;
  private height = 1080;
  private cam: CameraParams = { azimuthDeg: 35, elevationDeg: 20, focalLengthMm: 50, margin: 0.08 };
  private env: EnvironmentState | null = null;
  private envInfo: LoadedEnvironment | null = null;
  private target = PREVIEW_SAMPLES;
  private rendering = false;
  private startedAt = performance.now();
  private buildPending = false;
  private buildRequested = false;
  private pendingSave: SaveCallback | null = null;
  private frame = 0;
  private disposed = false;
  private materialCache = new Map<string, Material>();

  /**
   * @param onPreparing called with true before a BVH build (after which the build waits for one
   *   paint, so a "Preparing model…" message is visible) and with false when it finishes.
   */
  constructor(
    readonly canvas: HTMLCanvasElement,
    private readonly onPreparing: (preparing: boolean) => void = () => undefined,
  ) {
    this.renderer = new WebGLRenderer({ canvas, antialias: false, alpha: false, powerPreference: 'high-performance' });
    this.renderer.setPixelRatio(1);
    this.renderer.toneMapping = AgXToneMapping; // look.json: AgX in both renderers
    this.renderer.toneMappingExposure = 2 ** LOOK.exposureEv;
    this.renderer.outputColorSpace = SRGBColorSpace;
    this.tracer = new WebGLPathTracer(this.renderer);
    this.tracer.tiles.set(2, 2);
    this.tracer.minSamples = 1;
    this.tracer.fadeDuration = 0;
    this.tracer.renderDelay = 0;
    this.tracer.dynamicLowRes = false;
    this.tracer.rasterizeScene = true;
    this.scene.add(this.stage);
    this.setOutputSize(this.width, this.height);
    this.loop();
  }

  /** Size the drawing buffer to the output. updateStyle=false: CSS decides the on-page size. */
  setOutputSize(width: number, height: number): void {
    this.width = width;
    this.height = height;
    this.renderer.setSize(width, height, false);
    this.canvas.style.aspectRatio = `${width} / ${height}`;
    this.updateCamera();
  }

  setModel(model: LoadedModel | null): void {
    if (this.model) this.stage.remove(this.model.root);
    this.model = model;
    if (model) {
      this.stage.add(model.root);
      this.box = model.box;
    }
    this.rebuildStage();
  }

  /** One spec per mesh (LoadedModel.meshes order). */
  setMaterials(specs: readonly MaterialSpec[]): void {
    if (!this.model) return;
    const used = new Map<string, Material>();
    this.model.meshes.forEach((mesh, i) => {
      const spec = specs[i];
      if (!spec) return;
      const key = JSON.stringify(spec);
      const m = used.get(key) ?? this.materialCache.get(key) ?? buildMaterial(spec);
      used.set(key, m);
      mesh.material = m;
    });
    for (const [k, m] of this.materialCache) if (!used.has(k)) m.dispose();
    this.materialCache = used;
    this.tracer.updateMaterials();
    this.restart();
  }

  setEnvironment(state: EnvironmentState): LoadedEnvironment {
    const preset = envPreset(state.id);
    const prev = this.env;
    this.env = state;
    if (!this.envInfo || prev?.id !== state.id) this.envInfo = loadEnvironment(preset.hdri);
    const intensity = 2 ** preset.exposureEv;
    this.scene.environment = this.envInfo.texture;
    this.scene.background = this.envInfo.texture;
    this.scene.environmentIntensity = intensity;
    this.scene.backgroundIntensity = intensity;
    this.scene.environmentRotation.set(0, state.rotationDeg * DEG, 0);
    this.scene.backgroundRotation.set(0, state.rotationDeg * DEG, 0);

    const geometryChanged =
      !prev || prev.backdrop.enabled !== state.backdrop.enabled || prev.shadowCatcher !== state.shadowCatcher;
    if (geometryChanged) {
      this.rebuildStage();
    } else {
      this.applyBackdropLook(state, preset.backdrop.roughness);
      this.tracer.updateMaterials();
    }
    this.tracer.updateEnvironment();
    this.restart();
    return this.envInfo;
  }

  /** Camera change. The sweep follows the camera azimuth only when `commit` is true. */
  setCamera(cam: CameraParams, commit = true): void {
    this.cam = cam;
    this.updateCamera();
    if (commit && Math.abs(cam.azimuthDeg - this.sweepYawDeg) > 0.5 && this.sweep) this.rebuildStage();
    this.tracer.updateCamera();
    this.restart();
  }

  /** Preview at reduced size, or a final render at full output size to `samples`. */
  startRender(samples: number): void {
    this.rendering = true;
    this.target = samples;
    this.tracer.renderScale = 1;
    this.restart();
  }

  stopRender(): void {
    this.rendering = false;
    this.target = PREVIEW_SAMPLES;
    this.tracer.renderScale = PREVIEW_SCALE;
    this.restart();
  }

  /** Save the next frame: toBlob runs in the same task, right after renderSample(). */
  requestSave(cb: SaveCallback): void {
    this.pendingSave = cb;
  }

  status(): BoothStatus {
    return { samples: this.tracer.samples, target: this.target, elapsedMs: performance.now() - this.startedAt, rendering: this.rendering, preparing: this.buildPending };
  }

  environmentInfo(): LoadedEnvironment | null {
    return this.envInfo;
  }

  dispose(): void {
    this.disposed = true;
    cancelAnimationFrame(this.frame);
    this.tracer.dispose();
    this.renderer.dispose();
  }

  private restart(): void {
    if (!this.rendering) this.tracer.renderScale = PREVIEW_SCALE;
    this.tracer.reset();
    this.startedAt = performance.now();
  }

  private updateCamera(): void {
    const p = placeCamera(this.box, this.cam, this.width, this.height);
    this.camera.position.set(...presetToThree(p.position));
    this.camera.up.set(...presetToThree(p.up));
    this.camera.lookAt(...presetToThree(p.target));
    this.camera.fov = p.fovVerticalDeg;
    this.camera.aspect = this.width / this.height;
    this.camera.near = p.near;
    this.camera.far = p.far;
    this.camera.updateProjectionMatrix();
    this.camera.updateMatrixWorld();
  }

  /** Rebuild backdrop and shadow catcher for the current box and camera, then the BVH. */
  private rebuildStage(): void {
    for (const m of [this.sweep, this.catcher]) {
      if (!m) continue;
      this.stage.remove(m);
      m.geometry.dispose();
      (m.material as Material).dispose();
    }
    this.sweep = null;
    this.catcher = null;
    const env = this.env;
    const r = boundingSphere(this.box).radius;
    if (env?.backdrop.enabled) {
      this.sweep = new Mesh(sweepGeometry(r), new MeshPhysicalMaterial({ side: DoubleSide }));
      this.sweepYawDeg = this.cam.azimuthDeg;
      // Profile depth runs along +Y in the presets frame (away from a Front camera). Turn it with
      // the camera azimuth so the wall always sits behind the model.
      this.sweep.rotation.y = this.sweepYawDeg * DEG;
      this.stage.add(this.sweep);
    } else if (env?.shadowCatcher) {
      const size = sweepDims(r).width;
      const plane = new PlaneGeometry(size, size);
      plane.rotateX(-Math.PI / 2);
      // three-gpu-pathtracer 0.0.28 has no true shadow catcher: its `matte` flag is a holdout
      // that writes alpha 0 and drops the shadow. Until S8 settles transparent backgrounds, the
      // "shadow catcher" is a ground plane in the environment's backdrop color, which receives
      // shadows and contact light but stays visible.
      this.catcher = new Mesh(plane, new MeshPhysicalMaterial());
      this.stage.add(this.catcher);
    }
    if (env) this.applyBackdropLook(env, envPreset(env.id).backdrop.roughness);
    this.updateCamera();
    this.requestBuild();
  }

  /** Coalesces BVH builds: announce, wait for a paint, build once with the latest stage. */
  private requestBuild(): void {
    this.buildRequested = true;
    if (this.buildPending) return;
    this.buildPending = true;
    this.onPreparing(true);
    void (async () => {
      try {
        while (this.buildRequested && !this.disposed) {
          this.buildRequested = false;
          await afterNextPaint();
          if (this.disposed) return;
          await buildPathTracerScene(this.tracer, this.scene, this.camera);
        }
      } finally {
        this.buildPending = false;
        this.restart();
        this.onPreparing(false);
      }
    })();
  }

  private applyBackdropLook(env: EnvironmentState, roughness: number): void {
    for (const mesh of [this.sweep, this.catcher]) {
      if (!mesh) continue;
      const m = mesh.material as MeshPhysicalMaterial;
      m.color = srgbColor(env.backdrop.rgb);
      m.roughness = roughness;
      m.metalness = 0;
    }
  }

  private loop = (): void => {
    if (this.disposed) return;
    this.frame = requestAnimationFrame(this.loop);
    if (this.buildPending) return; // the tracer's scene is out of date until the build lands
    const save = this.pendingSave;
    if (this.tracer.samples < this.target || save) {
      this.tracer.pausePathTracing = this.tracer.samples >= this.target;
      this.tracer.renderSample();
    }
    if (save) {
      this.pendingSave = null;
      const samples = this.tracer.samples;
      // Same task as renderSample(): the drawing buffer hasn't been cleared yet.
      this.canvas.toBlob((blob) => save(blob, samples), 'image/png');
    }
  };
}

function srgbColor(rgb: Rgb): Color {
  return new Color().setRGB(rgb[0] / 255, rgb[1] / 255, rgb[2] / 255, SRGBColorSpace);
}

/** Sweep mesh in three's frame: width along X, profile depth along -Z (presets +Y), up along Y. */
function sweepGeometry(r: number): BufferGeometry {
  const d = sweepDims(r);
  const profile = sweepProfile(d);
  const pos: number[] = [];
  const idx: number[] = [];
  const half = d.width / 2;
  profile.forEach(([depth, z]) => {
    pos.push(-half, z, -depth, half, z, -depth);
  });
  for (let i = 0; i < profile.length - 1; i++) {
    const a = i * 2;
    idx.push(a, a + 2, a + 1, a + 1, a + 2, a + 3);
  }
  const g = new BufferGeometry();
  g.setAttribute('position', new Float32BufferAttribute(pos, 3));
  g.setIndex(idx);
  g.computeVertexNormals();
  return g;
}
