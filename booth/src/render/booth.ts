// The booth's renderer: one WebGLPathTracer drawing into a canvas sized to the chosen output (not
// the window; CSS scales the canvas to fit). Saving calls canvas.toBlob() right after
// renderSample() in the same task, so the drawing buffer still holds the image.
import {
  AgXToneMapping,
  BufferGeometry,
  Color,
  DataTexture,
  DoubleSide,
  Float32BufferAttribute,
  Group,
  HalfFloatType,
  Mesh,
  MeshBasicMaterial,
  MeshPhysicalMaterial,
  PlaneGeometry,
  Raycaster,
  SRGBColorSpace,
  Scene,
  Vector2,
  WebGLRenderTarget,
  WebGLRenderer,
  type Material,
  type Object3D,
  type Texture,
} from 'three';
import { PhysicalCamera, WebGLPathTracer } from 'three-gpu-pathtracer';
import { afterNextPaint, buildPathTracerScene } from './bvh';
import { SENSOR_MM, boundingSphere, placeCamera, presetToThree, threeToPreset, type Box3Like, type CameraParams, type Vec3 } from '../framing/framing';
import { DEFAULT_DOF, focusCosine, resolveFocusDistance, tracerFocusDistance, type DofState } from '../framing/focus';
import type { Rgb } from '../generated/materials';
import { buildMaterial, type MaterialSpec } from '../materials/physical';
import type { LoadedModel } from '../model/load';
import { LOOK, environment as envPreset } from '../presets/presets';
import { cachedEnvironment, loadEnvironment, neutralEnvironment, type LoadedEnvironment } from '../scene/environment';
import { sweepDims, sweepProfile } from '../scene/sweep';
import type { EnvironmentState } from '../setup/renderbooth';
import { compositeShadowCatcher, maskCoverage, unshadowedFloorLuminance, upwardIrradiance, type CompositeStats } from './transparent';

const DEG = Math.PI / 180;

export interface BoothStatus {
  readonly samples: number;
  readonly target: number;
  readonly elapsedMs: number;
  readonly rendering: boolean;
  readonly preparing: boolean;
  /** Focus distance in meters with depth of field on, else null. */
  readonly focusDistanceM: number | null;
}

/** How the saved PNG's background was made, for provenance. */
export interface SaveInfo {
  readonly background: 'sweep' | 'transparent';
  /** Transparent only. "composited": shadow-catcher composite (render/transparent.ts); "none": no ground. */
  readonly groundShadow: 'composited' | 'none' | null;
  readonly composite: CompositeStats | null;
  /** Focus distance the render used, in meters, when depth of field was on. */
  readonly focusDistanceM: number | null;
}

export type SaveCallback = (blob: Blob | null, samples: number, info: SaveInfo) => void;

export interface BoothCallbacks {
  /**
   * Called with true before a BVH build (after which the build waits for one paint, so a
   * "Preparing model…" message is visible) and with false when it finishes.
   */
  readonly onPreparing?: (preparing: boolean) => void;
  /** Called when the environment in use changes (Ultra HDR maps decode asynchronously). */
  readonly onEnvironment?: (env: LoadedEnvironment) => void;
}

/** While not in a final render, sample at this fraction of the output size and stop early. */
export const PREVIEW_SCALE = 0.35;
export const PREVIEW_SAMPLES = 32;

/** Supersampling of the model/ground mask for the transparent-background composite. */
const MASK_SUPERSAMPLE = 2;

export class Booth {
  readonly renderer: WebGLRenderer;
  private readonly tracer: WebGLPathTracer;
  private readonly scene = new Scene();
  private readonly camera = new PhysicalCamera(40, 16 / 9, 0.01, 1000);
  private readonly stage = new Group();
  private model: LoadedModel | null = null;
  private sweep: Mesh | null = null;
  private catcher: Mesh | null = null;
  private sweepYawDeg = 0;
  private box: Box3Like = { min: [-0.05, -0.05, 0], max: [0.05, 0.05, 0.1] };
  private width = 1920;
  private height = 1080;
  private cam: CameraParams = { azimuthDeg: 35, elevationDeg: 20, focalLengthMm: 50, margin: 0.08 };
  private dof: DofState = DEFAULT_DOF;
  /** Camera-to-focus distance in meters (what the student sees); the tracer gets it adjusted. */
  private focusM = 1;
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
  private readonly irradianceCache = new WeakMap<Texture, [number, number, number]>();
  private readonly onPreparing: (preparing: boolean) => void;
  private readonly onEnvironment: (env: LoadedEnvironment) => void;

  constructor(
    readonly canvas: HTMLCanvasElement,
    callbacks: BoothCallbacks = {},
  ) {
    this.onPreparing = callbacks.onPreparing ?? (() => undefined);
    this.onEnvironment = callbacks.onEnvironment ?? (() => undefined);
    // alpha: true so a transparent background reaches the PNG (S8: alpha works in Chromium). With
    // a sweep or an environment background every pixel is opaque anyway.
    this.renderer = new WebGLRenderer({ canvas, antialias: false, alpha: true, premultipliedAlpha: true, powerPreference: 'high-performance' });
    this.renderer.setClearColor(0x000000, 0);
    this.renderer.setPixelRatio(1);
    this.renderer.toneMapping = AgXToneMapping; // look.json: AgX in both renderers
    this.renderer.toneMappingExposure = 2 ** LOOK.exposureEv;
    this.renderer.outputColorSpace = SRGBColorSpace;
    // The framing's 36 mm sensor across the long side, so the tracer's focal length (and with it
    // the depth-of-field aperture, focal length / f-stop) is the one the student picked.
    this.camera.filmGauge = SENSOR_MM;
    this.camera.apertureBlades = 0; // round bokeh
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
    if (this.model) {
      this.stage.remove(this.model.root);
      // A new load (another GLB, or the same one turned to a new up axis) replaces every mesh.
      if (this.model !== model) for (const m of this.model.meshes) m.geometry.dispose();
    }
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

  setEnvironment(state: EnvironmentState): void {
    const preset = envPreset(state.id);
    const prev = this.env;
    this.env = state;
    if (!this.envInfo || prev?.id !== state.id) {
      const ready = cachedEnvironment(preset.hdri);
      if (ready) {
        this.envInfo = ready;
        this.onEnvironment(ready);
      } else {
        // Ultra HDR decodes asynchronously. Keep what's showing (or the neutral map) meanwhile.
        this.envInfo ??= { texture: neutralEnvironment(), kind: 'fallback', encoding: 'fallback', note: null };
        void loadEnvironment(preset.hdri).then((info) => {
          if (this.disposed || this.env?.id !== state.id) return;
          this.envInfo = info;
          this.applyEnvironmentTexture();
          this.tracer.updateEnvironment();
          this.restart();
          this.onEnvironment(info);
        });
      }
    }
    this.applyEnvironmentTexture();
    this.scene.environmentRotation.set(0, state.rotationDeg * DEG, 0);
    this.scene.backgroundRotation.set(0, state.rotationDeg * DEG, 0);

    const geometryChanged =
      !prev ||
      prev.backdrop.enabled !== state.backdrop.enabled ||
      prev.shadowCatcher !== state.shadowCatcher ||
      prev.groundShadow !== state.groundShadow ||
      prev.background !== state.background;
    if (geometryChanged) {
      this.rebuildStage();
    } else {
      this.applyBackdropLook(state, preset.backdrop.roughness);
      this.tracer.updateMaterials();
    }
    this.tracer.updateEnvironment();
    this.restart();
  }

  /** Camera change. The sweep follows the camera azimuth only when `commit` is true. */
  setCamera(cam: CameraParams & { readonly dof?: DofState }, commit = true): void {
    this.cam = cam;
    this.dof = cam.dof ?? DEFAULT_DOF;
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
    return { samples: this.tracer.samples, target: this.target, elapsedMs: performance.now() - this.startedAt, rendering: this.rendering, preparing: this.buildPending, focusDistanceM: this.focusDistance() };
  }

  environmentInfo(): LoadedEnvironment | null {
    return this.envInfo;
  }

  /** The focus distance the tracer uses now (meters), or null with depth of field off. */
  focusDistance(): number | null {
    return this.dof.enabled ? this.focusM : null;
  }

  /**
   * Depth of field: the point on the model under normalized device coordinates (-1..1), in the
   * presets frame, or null when the pointer misses the model. A plain three.js raycast against
   * the model's meshes: it runs once per click, so it doesn't need the tracer's BVH.
   */
  pickFocusPoint(ndcX: number, ndcY: number): Vec3 | null {
    if (!this.model) return null;
    const ray = new Raycaster();
    ray.setFromCamera(new Vector2(ndcX, ndcY), this.camera);
    const hit = ray.intersectObject(this.model.root, true)[0];
    if (!hit) return null;
    return threeToPreset([hit.point.x, hit.point.y, hit.point.z]);
  }

  dispose(): void {
    this.disposed = true;
    cancelAnimationFrame(this.frame);
    this.tracer.dispose();
    this.renderer.dispose();
  }

  private applyEnvironmentTexture(): void {
    const env = this.env;
    const info = this.envInfo;
    if (!env || !info) return;
    const intensity = 2 ** envPreset(env.id).exposureEv;
    this.scene.environment = info.texture;
    // Transparent: camera rays that miss everything write alpha 0. The environment still lights
    // the model and shows in its reflections.
    this.scene.background = env.background === 'transparent' ? null : info.texture;
    this.scene.environmentIntensity = intensity;
    this.scene.backgroundIntensity = intensity;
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
    // fStop Infinity makes the tracer's bokehSize 0, which compiles depth of field out.
    this.camera.fStop = this.dof.enabled ? this.dof.fStop : Infinity;
    this.focusM = resolveFocusDistance(this.dof, p.position, p.target);
    const focusPoint = this.dof.focusPoint ?? p.target;
    this.camera.focusDistance = tracerFocusDistance(this.focusM, p.near, focusCosine(p.position, p.target, focusPoint));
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
    if (env?.background === 'transparent') {
      if (env.groundShadow) {
        // Ground for the transparent shadow-catcher composite (render/transparent.ts): Lambertian
        // with no specular, so its unshadowed brightness is albedo · E / π everywhere.
        this.catcher = new Mesh(groundGeometry(r), new MeshPhysicalMaterial({ specularIntensity: 0 }));
        this.stage.add(this.catcher);
      }
    } else if (env?.backdrop.enabled) {
      this.sweep = new Mesh(sweepGeometry(r), new MeshPhysicalMaterial({ side: DoubleSide }));
      this.sweepYawDeg = this.cam.azimuthDeg;
      // Profile depth runs along +Y in the presets frame (away from a Front camera). Turn it with
      // the camera azimuth so the wall always sits behind the model.
      this.sweep.rotation.y = this.sweepYawDeg * DEG;
      this.stage.add(this.sweep);
    } else if (env?.shadowCatcher) {
      // three-gpu-pathtracer 0.0.28 has no true shadow catcher: its `matte` flag is a holdout
      // that writes alpha 0 and drops the shadow. With an environment background the "shadow
      // catcher" is a ground plane in the environment's backdrop color, which receives shadows
      // and contact light but stays visible. (A transparent background composites a real one.)
      this.catcher = new Mesh(groundGeometry(r), new MeshPhysicalMaterial());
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
      m.roughness = env.background === 'transparent' ? 1 : roughness;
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
      this.save(save);
    }
  };

  private save(cb: SaveCallback): void {
    const samples = this.tracer.samples;
    const transparent = this.env?.background === 'transparent';
    const info: SaveInfo = {
      background: transparent ? 'transparent' : 'sweep',
      groundShadow: transparent ? (this.catcher ? 'composited' : 'none') : null,
      composite: null,
      focusDistanceM: this.focusDistance(),
    };
    // Same task as renderSample(): the drawing buffer hasn't been cleared yet. toBlob snapshots
    // it now; the composite inputs read below render to their own targets, never to the canvas.
    const shot = new Promise<Blob | null>((ok) => this.canvas.toBlob(ok, 'image/png'));
    const inputs = transparent && this.catcher ? this.shadowInputs() : null;
    void shot.then(async (blob) => {
      if (!blob || !inputs) {
        cb(blob, samples, info);
        return;
      }
      try {
        const done = await compositeBlob(blob, inputs);
        cb(done.blob, samples, { ...info, composite: done.stats });
      } catch {
        cb(null, samples, info);
      }
    });
  }

  /** Read back what the transparent composite needs: traced float pixels, mask, floor level. */
  private shadowInputs(): ShadowInputs | null {
    const env = this.env;
    const tex = this.envInfo?.texture;
    if (!env || !(tex instanceof DataTexture)) return null;
    const t = this.tracer.target;
    const tw = t.width;
    const th = t.height;
    const traced = new Float32Array(tw * th * 4);
    this.renderer.readRenderTargetPixels(t, 0, 0, tw, th, traced);
    const linear = tw === this.width && th === this.height ? traced : resampleNearest(traced, tw, th, this.width, this.height);

    let e = this.irradianceCache.get(tex);
    if (!e) {
      const img = tex.image as { data: ArrayLike<number>; width: number; height: number };
      e = upwardIrradiance(img.data, img.width, img.height, tex.flipY, tex.type === HalfFloatType);
      this.irradianceCache.set(tex, e);
    }
    const albedo = srgbColor(env.backdrop.rgb);
    const unshadowed = unshadowedFloorLuminance(e, [albedo.r, albedo.g, albedo.b], this.scene.environmentIntensity);
    const mask = this.renderMask(MASK_SUPERSAMPLE);
    return { linear, mask, factor: MASK_SUPERSAMPLE, width: this.width, height: this.height, unshadowed };
  }

  /** Rasterize model (red) and ground (green) at f× the output size; RGBA bytes, bottom row first. */
  private renderMask(f: number): Uint8Array {
    const w = this.width * f;
    const h = this.height * f;
    const rt = new WebGLRenderTarget(w, h);
    const red = new MeshBasicMaterial({ color: 0xff0000 });
    const green = new MeshBasicMaterial({ color: 0x00ff00, side: DoubleSide });
    const swapped: Array<[Mesh, Material | Material[]]> = [];
    const swap = (root: Object3D, m: Material): void =>
      root.traverse((o) => {
        if (!(o instanceof Mesh)) return;
        swapped.push([o, o.material as Material | Material[]]);
        o.material = m;
      });
    if (this.model) swap(this.model.root, red);
    if (this.catcher) swap(this.catcher, green);
    const background = this.scene.background;
    this.scene.background = null;
    const out = new Uint8Array(w * h * 4);
    try {
      this.renderer.setRenderTarget(rt);
      this.renderer.setClearColor(0x000000, 0);
      this.renderer.clear();
      this.renderer.render(this.scene, this.camera);
      this.renderer.readRenderTargetPixels(rt, 0, 0, w, h, out);
    } finally {
      this.renderer.setRenderTarget(null);
      this.scene.background = background;
      for (const [mesh, m] of swapped) mesh.material = m;
      rt.dispose();
      red.dispose();
      green.dispose();
    }
    return out;
  }
}

interface ShadowInputs {
  readonly linear: Float32Array;
  readonly mask: Uint8Array;
  readonly factor: number;
  readonly width: number;
  readonly height: number;
  readonly unshadowed: number;
}

function resampleNearest(src: Float32Array, sw: number, sh: number, dw: number, dh: number): Float32Array {
  const out = new Float32Array(dw * dh * 4);
  for (let y = 0; y < dh; y++) {
    const sy = Math.min(Math.floor((y * sh) / dh), sh - 1);
    for (let x = 0; x < dw; x++) {
      const sx = Math.min(Math.floor((x * sw) / dw), sw - 1);
      out.set(src.subarray((sy * sw + sx) * 4, (sy * sw + sx) * 4 + 4), (y * dw + x) * 4);
    }
  }
  return out;
}

/** Decode the canvas PNG, apply the shadow-catcher composite, encode again. */
async function compositeBlob(blob: Blob, p: ShadowInputs): Promise<{ blob: Blob; stats: CompositeStats }> {
  const bmp = await createImageBitmap(blob, { premultiplyAlpha: 'none', colorSpaceConversion: 'none' });
  const c = document.createElement('canvas');
  c.width = bmp.width;
  c.height = bmp.height;
  const ctx = c.getContext('2d', { willReadFrequently: true });
  if (!ctx) throw new Error('no 2D canvas');
  ctx.drawImage(bmp, 0, 0);
  bmp.close();
  const img = ctx.getImageData(0, 0, c.width, c.height);
  const coverage = maskCoverage(p.mask, p.width, p.height, p.factor);
  const stats = compositeShadowCatcher({ rgba: img.data, linear: p.linear, coverage, width: p.width, height: p.height, unshadowed: p.unshadowed });
  ctx.putImageData(img, 0, 0);
  const out = await new Promise<Blob | null>((ok) => c.toBlob(ok, 'image/png'));
  if (!out) throw new Error('PNG encode failed');
  return { blob: out, stats };
}

function srgbColor(rgb: Rgb): Color {
  return new Color().setRGB(rgb[0] / 255, rgb[1] / 255, rgb[2] / 255, SRGBColorSpace);
}

/** Square ground plane at z = 0, big enough to fill the frame at every view preset. */
function groundGeometry(r: number): PlaneGeometry {
  const size = sweepDims(r).width;
  const plane = new PlaneGeometry(size, size);
  plane.rotateX(-Math.PI / 2);
  return plane;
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
