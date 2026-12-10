// The booth's renderer: one path tracer (render/backend.ts: WebGPU, or WebGL as the fallback,
// ADR 0007) drawing into a canvas sized to the chosen output (not the window; CSS scales the
// canvas to fit). Saving calls canvas.toBlob() right after renderSample() in the same task, so the
// drawing buffer still holds the image.
import {
  BufferGeometry,
  Color,
  DataTexture,
  DirectionalLight,
  DoubleSide,
  Float32BufferAttribute,
  Group,
  HalfFloatType,
  Mesh,
  MeshPhysicalMaterial,
  PlaneGeometry,
  Raycaster,
  SRGBColorSpace,
  Scene,
  Vector2,
  type Material,
  type Texture,
} from 'three';
import { PhysicalCamera } from 'three-gpu-pathtracer';
import { WebGLBackend, maskMaterials, probeWebGPU, swapMaterials, type RendererKind, type TracerBackend } from './backend';
import { createWebGPUBackend } from './backend-webgpu';
import { afterNextPaint, buildPathTracerScene } from './bvh';
import { SENSOR_MM, boundingSphere, placeCamera, presetToThree, threeToPreset, type Box3Like, type CameraParams, type Vec3 } from '../framing/framing';
import { DEFAULT_DOF, focusCosine, resolveFocusDistance, tracerFocusDistance, type DofState } from '../framing/focus';
import type { Rgb } from '../generated/materials';
import { buildMaterial, type MaterialSpec } from '../materials/physical';
import type { LoadedModel } from '../model/load';
import { environment as envPreset, type KeyLightState } from '../presets/presets';
import { keyLightWorldAzimuth, lightDirection } from '../scene/lighting';
import { cachedEnvironment, loadEnvironment, neutralEnvironment, type LoadedEnvironment } from '../scene/environment';
import { sweepDims, sweepProfile } from '../scene/sweep';
import type { EnvironmentState } from '../setup/renderbooth';
import { failureMessage, type BoothFailure } from './failure';
import { compositeShadowCatcher, flattenOnWhite, isClearBackground, maskCoverage, unshadowedFloorLuminance, upwardIrradiance, type CompositeStats } from './transparent';

const DEG = Math.PI / 180;

export interface BoothStatus {
  readonly samples: number;
  readonly target: number;
  readonly elapsedMs: number;
  readonly rendering: boolean;
  readonly preparing: boolean;
  /** Focus distance in meters with depth of field on, else null. */
  readonly focusDistanceM: number | null;
  /** The path tracer in use (ADR 0007). */
  readonly renderer: RendererKind;
  /** Milliseconds from the restart to the first counted sample (start-up: compile, upload), or null. */
  readonly firstSampleMs: number | null;
  /** Samples per second the last finished preview ran at (at PREVIEW_SCALE), or null. */
  readonly previewRate: number | null;
  /**
   * The same preview speed as pixel-samples per second (rate × preview pixels), which stays valid
   * when the output size changes. render/progress.ts turns it into render-time estimates.
   */
  readonly previewPixelRate: number | null;
  /** Output pixels (width × height) of the final render. */
  readonly outputPixels: number;
  /** Rendering this model failed (BoothCallbacks.onFailure said why); tracing has stopped. */
  readonly failed: boolean;
}

/** How the saved PNG's background was made, for provenance. */
export interface SaveInfo {
  readonly background: 'sweep' | 'transparent' | 'white';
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
  /** BVH build progress, 0..1, while a worker build runs (WebGPU only). */
  readonly onBuildProgress?: (fraction: number) => void;
  /** Called when the environment in use changes (Ultra HDR maps decode asynchronously). */
  readonly onEnvironment?: (env: LoadedEnvironment) => void;
  /**
   * Called once when rendering the current model fails (render/failure.ts), with the message to
   * show. The booth stops tracing until another model loads, or for good if the GPU is lost.
   */
  readonly onFailure?: (message: string) => void;
}

/** While not in a final render, sample at this fraction of the output size and stop early. */
export const PREVIEW_SCALE = 0.35;
export const PREVIEW_SAMPLES = 32;

/** Supersampling of the model/ground mask for the transparent-background composite. */
const MASK_SUPERSAMPLE = 2;

/** Thrown by Booth.create when WebGPU failed after it took the canvas: retry on a new canvas with WebGL. */
export class NeedsFreshCanvas extends Error {}

export interface CreateOptions {
  /** 'auto': WebGPU when the browser has an adapter, else WebGL. 'webgl': WebGL only. */
  readonly prefer: 'auto' | 'webgl';
}

export class Booth {
  /**
   * Starts the booth on `canvas`: WebGPU if the browser has a usable adapter, else WebGL
   * (ADR 0007). `fallbackReason` says why WebGL was chosen, for the UI. If WebGPU fails after it
   * has claimed the canvas, throws NeedsFreshCanvas: the caller retries on a new canvas with
   * prefer 'webgl'. A WebGL failure throws as before.
   */
  static async create(canvas: HTMLCanvasElement, callbacks: BoothCallbacks = {}, opts: CreateOptions = { prefer: 'auto' }): Promise<{ booth: Booth; fallbackReason: string | null }> {
    let reason: string | null = opts.prefer === 'webgl' ? 'WebGL was requested' : null;
    if (opts.prefer === 'auto') {
      const probe = await probeWebGPU();
      if (probe.available) {
        try {
          // The backend reports GPU failures before the booth exists only if init itself fails,
          // which throws anyway; afterwards they go to the booth.
          let report: (f: BoothFailure) => void = () => undefined;
          const backend = await createWebGPUBackend(canvas, (f) => report(f));
          const booth = new Booth(canvas, backend, callbacks);
          report = (f) => booth.fail(f);
          return { booth, fallbackReason: null };
        } catch (e) {
          throw new NeedsFreshCanvas(`WebGPU failed to start (${String(e)})`);
        }
      }
      reason = probe.reason;
    }
    return { booth: new Booth(canvas, new WebGLBackend(canvas), callbacks), fallbackReason: reason };
  }

  private readonly tracer: TracerBackend;
  private readonly scene = new Scene();
  private readonly camera = new PhysicalCamera(40, 16 / 9, 0.01, 1000);
  private readonly stage = new Group();
  private model: LoadedModel | null = null;
  private sweep: Mesh | null = null;
  /** The key light (scene/lighting.ts). In the scene only while it's on. */
  private readonly key = new DirectionalLight(0xffffff, 0);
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
  /** When (and at what count) the first sample after a restart was seen, for rate math. */
  private firstSampleAt: number | null = null;
  private firstSampleCount = 0;
  private previewRate: number | null = null;
  private previewPixelRate: number | null = null;
  private buildPending = false;
  private buildRequested = false;
  private pendingSave: SaveCallback | null = null;
  private frame = 0;
  private disposed = false;
  private materialCache = new Map<string, Material>();
  private readonly irradianceCache = new WeakMap<Texture, [number, number, number]>();
  private readonly onPreparing: (preparing: boolean) => void;
  private readonly onBuildProgress: (fraction: number) => void;
  private readonly onEnvironment: (env: LoadedEnvironment) => void;
  private readonly onFailure: (message: string) => void;
  /** Set by fail(): the loop stops tracing. A new model clears it, unless the GPU was lost. */
  private failed: BoothFailure | null = null;

  private constructor(
    readonly canvas: HTMLCanvasElement,
    backend: TracerBackend,
    callbacks: BoothCallbacks = {},
  ) {
    this.onPreparing = callbacks.onPreparing ?? (() => undefined);
    this.onBuildProgress = callbacks.onBuildProgress ?? (() => undefined);
    this.onEnvironment = callbacks.onEnvironment ?? (() => undefined);
    this.onFailure = callbacks.onFailure ?? (() => undefined);
    // The WebGL fallback's equivalent of a lost WebGPU device.
    canvas.addEventListener('webglcontextlost', () => this.fail({ kind: 'device-lost', detail: 'the WebGL context was lost' }));
    this.tracer = backend;
    // The framing's 36 mm sensor across the long side, so the tracer's focal length (and with it
    // the depth-of-field aperture, focal length / f-stop) is the one the student picked.
    this.camera.filmGauge = SENSOR_MM;
    this.camera.apertureBlades = 0; // round bokeh
    this.scene.add(this.stage);
    this.setOutputSize(this.width, this.height);
    this.loop();
  }

  /** Size the drawing buffer to the output. updateStyle=false: CSS decides the on-page size. */
  setOutputSize(width: number, height: number): void {
    this.width = width;
    this.height = height;
    this.tracer.setSize(width, height);
    this.canvas.style.aspectRatio = `${width} / ${height}`;
    this.updateCamera();
  }

  /**
   * Rendering the current model failed: stop tracing and tell the app, once. WebGPU reports one
   * bad buffer as a stream of errors, one per frame, so later reports are ignored.
   */
  fail(f: BoothFailure): void {
    if (this.disposed || this.failed?.kind === 'device-lost' || (this.failed && f.kind !== 'device-lost')) return;
    this.failed = f;
    this.onFailure(failureMessage(f, this.model?.triangles ?? null));
  }

  setModel(model: LoadedModel | null): void {
    if (this.failed?.kind !== 'device-lost') this.failed = null;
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
    this.applyKeyLight(state, prev);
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
    const turned = cam.azimuthDeg !== this.cam.azimuthDeg;
    this.cam = cam;
    this.dof = cam.dof ?? DEFAULT_DOF;
    this.updateCamera();
    if (turned && this.env && this.key.parent) this.aimKeyLight(this.env.keyLight);
    if (commit && Math.abs(cam.azimuthDeg - this.sweepYawDeg) > 0.5 && this.sweep) this.rebuildStage();
    this.tracer.updateCamera();
    this.restart();
  }

  /** Preview at reduced size, or a final render at full output size to `samples`. */
  startRender(samples: number): void {
    this.rendering = true;
    this.target = samples;
    this.tracer.setRenderScale(1);
    this.restart();
  }

  stopRender(): void {
    this.rendering = false;
    this.target = PREVIEW_SAMPLES;
    this.tracer.setRenderScale(PREVIEW_SCALE);
    this.restart();
  }

  /** Save the next frame: toBlob runs in the same task, right after renderSample(). */
  requestSave(cb: SaveCallback): void {
    this.pendingSave = cb;
  }

  status(): BoothStatus {
    return { samples: this.tracer.samples, target: this.target, elapsedMs: performance.now() - this.startedAt, rendering: this.rendering, preparing: this.buildPending, focusDistanceM: this.focusDistance(), renderer: this.tracer.kind, firstSampleMs: this.firstSampleAt === null ? null : this.firstSampleAt - this.startedAt, previewRate: this.previewRate, previewPixelRate: this.previewPixelRate, outputPixels: this.width * this.height, failed: this.failed !== null };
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
  }

  private applyEnvironmentTexture(): void {
    const env = this.env;
    const info = this.envInfo;
    if (!env || !info) return;
    const intensity = 2 ** (envPreset(env.id).exposureEv + env.intensityEv);
    this.scene.environment = info.texture;
    // Transparent: camera rays that miss everything write alpha 0. The environment still lights
    // the model and shows in its reflections.
    this.scene.background = isClearBackground(env.background) ? null : info.texture;
    this.scene.environmentIntensity = intensity;
    this.scene.backgroundIntensity = intensity;
  }

  /** Adds, moves or removes the key light. A directional light: only its direction matters. */
  private applyKeyLight(state: EnvironmentState, prev: EnvironmentState | null): void {
    const k = state.keyLight;
    const on = k.enabled && k.strength > 0;
    const p = prev?.keyLight;
    const wasOn = this.key.parent !== null;
    if (wasOn === on && p && p.strength === k.strength && p.azimuthDeg === k.azimuthDeg && p.elevationDeg === k.elevationDeg) return;
    this.key.intensity = k.strength;
    if (on && !wasOn) this.scene.add(this.key, this.key.target);
    if (!on && wasOn) this.scene.remove(this.key, this.key.target);
    this.aimKeyLight(k);
  }

  private aimKeyLight(k: KeyLightState): void {
    const az = keyLightWorldAzimuth(k.azimuthDeg, this.cam.azimuthDeg);
    const [x, y, z] = presetToThree(lightDirection(az, k.elevationDeg));
    this.key.position.set(x * 10, y * 10, z * 10);
    this.key.target.position.set(0, 0, 0);
    this.key.updateMatrixWorld();
    this.key.target.updateMatrixWorld();
    this.tracer.updateLights();
  }

  /** The key light's irradiance on the floor, for the transparent composite. */
  private keyFloorIrradiance(): number {
    const k = this.env?.keyLight;
    return k && k.enabled ? k.strength * Math.sin((k.elevationDeg * Math.PI) / 180) : 0;
  }

  private restart(): void {
    if (!this.rendering) this.tracer.setRenderScale(PREVIEW_SCALE);
    this.tracer.reset();
    this.startedAt = performance.now();
    this.firstSampleAt = null;
    this.firstSampleCount = 0;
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
    if (isClearBackground(env?.background)) {
      if (env?.groundShadow) {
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
          // Report whole percents at most every 200 ms: each report re-renders the app, which
          // with thousands of parts costs tens of milliseconds and starved the workers (126 s for
          // a 2,000-part model when every job reported).
          let lastPct = -1;
          let lastAt = 0;
          const report = (f: number): void => {
            const pct = Math.floor(f * 100);
            const now = performance.now();
            if (pct === lastPct || now - lastAt < 200) return;
            lastPct = pct;
            lastAt = now;
            this.onBuildProgress(pct / 100);
          };
          await buildPathTracerScene(this.tracer, this.scene, this.camera, report);
        }
      } catch (e) {
        this.buildRequested = false;
        this.fail({ kind: 'build', detail: e instanceof Error ? e.message : String(e) });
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
      m.roughness = isClearBackground(env.background) ? 1 : roughness;
      m.metalness = 0;
    }
  }

  private loop = (): void => {
    if (this.disposed) return;
    this.frame = requestAnimationFrame(this.loop);
    if (this.buildPending) return; // the tracer's scene is out of date until the build lands
    if (this.failed) return; // tracing again would only repeat the GPU's errors
    const save = this.pendingSave;
    if (this.tracer.samples < this.target || save) this.tracer.renderSample(this.tracer.samples >= this.target);
    this.measure();
    if (save) {
      this.pendingSave = null;
      this.save(save);
    }
  };

  /** Notes the first sample after a restart, and the preview's speed once it reaches its target. */
  private measure(): void {
    const s = this.tracer.samples;
    const now = performance.now();
    if (this.firstSampleAt === null) {
      if (s > 0) {
        this.firstSampleAt = now;
        this.firstSampleCount = s;
      }
      return;
    }
    if (!this.rendering && s >= this.target && this.previewRateFor !== this.startedAt) {
      const seconds = (now - this.firstSampleAt) / 1000;
      const done = s - this.firstSampleCount;
      // A preview that finished within a frame or two can't be timed; keep the last good value.
      if (seconds > 0.15 && done >= 4) {
        this.previewRate = done / seconds;
        this.previewPixelRate = this.previewRate * Math.round(this.width * PREVIEW_SCALE) * Math.round(this.height * PREVIEW_SCALE);
      }
      this.previewRateFor = this.startedAt;
    }
  }
  private previewRateFor = -1;

  private save(cb: SaveCallback): void {
    const samples = this.tracer.samples;
    const bg = this.env?.background ?? 'sweep';
    const transparent = isClearBackground(bg);
    // White: the transparent composite, then laid over white (render/transparent.ts).
    const white = bg === 'white' ? envPreset(this.env?.id ?? '').shadowOpacity ?? 1 : null;
    const info: SaveInfo = {
      background: bg,
      groundShadow: transparent ? (this.catcher ? 'composited' : 'none') : null,
      composite: null,
      focusDistanceM: this.focusDistance(),
    };
    // Same task as renderSample(): the drawing buffer hasn't been cleared yet. toBlob snapshots
    // it now; the composite inputs read below render to their own targets, never to the canvas.
    const shot = new Promise<Blob | null>((ok) => this.canvas.toBlob(ok, 'image/png'));
    const inputs = transparent && this.catcher ? this.shadowInputs() : Promise.resolve(null);
    void Promise.all([shot, inputs.catch(() => undefined)]).then(async ([blob, p]) => {
      if (blob && p === null && white !== null) {
        // White without the ground shadow: just lay the see-through render over white.
        try {
          cb((await compositeBlob(blob, null, white)).blob, samples, info);
        } catch {
          cb(null, samples, info);
        }
        return;
      }
      if (!blob || p === null) {
        cb(blob, samples, info);
        return;
      }
      if (!p) {
        cb(null, samples, info);
        return;
      }
      try {
        const done = await compositeBlob(blob, p, white);
        cb(done.blob, samples, { ...info, composite: done.stats });
      } catch {
        cb(null, samples, info);
      }
    });
  }

  /** Read back what the transparent composite needs: traced float pixels, mask, floor level. */
  private async shadowInputs(): Promise<ShadowInputs | null> {
    const env = this.env;
    const tex = this.envInfo?.texture;
    if (!env || !(tex instanceof DataTexture)) return null;
    // Start both readbacks in this task: on WebGL they finish synchronously; on WebGPU they
    // resolve a frame or two later, while the tracer keeps refining a converged image.
    const tracedP = this.tracer.readLinear();
    const maskP = this.renderMask(MASK_SUPERSAMPLE);
    const { data: traced, width: tw, height: th } = await tracedP;
    const linear = tw === this.width && th === this.height ? traced : resampleNearest(traced, tw, th, this.width, this.height);

    let e = this.irradianceCache.get(tex);
    if (!e) {
      const img = tex.image as { data: ArrayLike<number>; width: number; height: number };
      e = upwardIrradiance(img.data, img.width, img.height, tex.flipY, tex.type === HalfFloatType);
      this.irradianceCache.set(tex, e);
    }
    const albedo = srgbColor(env.backdrop.rgb);
    const unshadowed = unshadowedFloorLuminance(e, [albedo.r, albedo.g, albedo.b], this.scene.environmentIntensity, this.keyFloorIrradiance());
    const mask = await maskP;
    return { linear, mask, factor: MASK_SUPERSAMPLE, width: this.width, height: this.height, unshadowed };
  }

  /** Rasterize model (red) and ground (green) at f× the output size; RGBA bytes, bottom row first. */
  private renderMask(f: number): Promise<Uint8Array> {
    const { red, green } = maskMaterials();
    const paint = (): (() => void) => {
      const restoreMaterials = swapMaterials([
        [this.model?.root ?? null, red],
        [this.catcher, green],
      ]);
      const { background, environment } = this.scene;
      this.scene.background = null;
      this.scene.environment = null;
      return () => {
        restoreMaterials();
        this.scene.background = background;
        this.scene.environment = environment;
      };
    };
    return this.tracer.rasterize(this.scene, this.camera, this.width * f, this.height * f, paint).finally(() => {
      red.dispose();
      green.dispose();
    });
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
/** The transparent composite (when `p` is given), then, for a white background, over white. */
async function compositeBlob(blob: Blob, p: ShadowInputs | null, white: number | null = null): Promise<{ blob: Blob; stats: CompositeStats | null }> {
  const bmp = await createImageBitmap(blob, { premultiplyAlpha: 'none', colorSpaceConversion: 'none' });
  const c = document.createElement('canvas');
  c.width = bmp.width;
  c.height = bmp.height;
  const ctx = c.getContext('2d', { willReadFrequently: true });
  if (!ctx) throw new Error('no 2D canvas');
  ctx.drawImage(bmp, 0, 0);
  bmp.close();
  const img = ctx.getImageData(0, 0, c.width, c.height);
  const stats = p ? compositeShadowCatcher({ rgba: img.data, linear: p.linear, coverage: maskCoverage(p.mask, p.width, p.height, p.factor), width: p.width, height: p.height, unshadowed: p.unshadowed }) : null;
  if (white !== null) flattenOnWhite(img.data, white);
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
