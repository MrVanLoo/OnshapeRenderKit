import './style.css';
import { Box3, Group, type Mesh, type Object3D, PerspectiveCamera, Scene, type Texture, Vector3 } from 'three';
import { GLTFLoader } from 'three/examples/jsm/loaders/GLTFLoader.js';
import environmentsJson from '../../../shared/presets/environments.json';
import outputsJson from '../../../shared/presets/outputs.json';
import viewsJson from '../../../shared/presets/views.json';
import { encodeStudioUltraHdr, loadRgbe, loadUltraHdr, type LoadedEnv, studioEnv } from './env';
import { frame, type ViewPreset } from './framing';
import type { Rgb } from './library';
import {
  MILESTONES,
  SampleTracker,
  countFireflies,
  featureVerdict,
  meanAbsDiff,
  percentile,
  throttleDrop,
  transparentFraction,
} from './metrics';
import {
  type BuiltScene,
  type Feature,
  LIB,
  buildFeatureProbe,
  buildHeavy,
  buildLightTest,
  buildMaterials,
  buildSwatchBoard,
  wrapGlb,
} from './scenes';
import {
  type Tracer,
  type TracerKind,
  type WebGPUProbe,
  WebGLTracer,
  createWebGPUTracer,
  probeWebGPU,
  webglInfo,
} from './tracers';

const SPIKE_VERSION = '0.1.0';
const THREE_VERSION = '0.187.0';
const PATHTRACER_VERSION = '0.0.28';
const SUSTAINED_MS = 10 * 60_000;
const RUN_TIMEOUT_MS = 20 * 60_000;

// ---------------------------------------------------------------------------------------------
// DOM helpers

function $<T extends HTMLElement = HTMLElement>(id: string): T {
  const el = document.getElementById(id);
  if (!el) throw new Error(`#${id} missing`);
  return el as T;
}
const sel = (id: string) => $<HTMLSelectElement>(id);
const chk = (id: string) => $<HTMLInputElement>(id).checked;

function option(parent: HTMLSelectElement, value: string, label: string, selected = false): void {
  const o = document.createElement('option');
  o.value = value;
  o.textContent = label;
  o.selected = selected;
  parent.append(o);
}

const logEl = $('log');
function log(msg: string): void {
  const line = `[${new Date().toLocaleTimeString()}] ${msg}`;
  logEl.textContent = `${line}\n${logEl.textContent ?? ''}`;
  console.log(msg);
}

const round = (v: number | null | undefined, d = 0) =>
  v === null || v === undefined || Number.isNaN(v) ? null : Number(v.toFixed(d));
const heapMB = (): number | null => {
  const m = (performance as Performance & { memory?: { usedJSHeapSize: number } }).memory;
  return m ? round(m.usedJSHeapSize / 1048576, 1) : null;
};

// ---------------------------------------------------------------------------------------------
// Presets

interface EnvPreset {
  id: string;
  label: string;
  exposureEv: number;
  backdrop: { enabled: boolean; rgb: number[]; roughness: number };
}
const ENVS = environmentsJson.environments as EnvPreset[];
const OUTPUTS = [
  ...outputsJson.outputs.filter((o) => o.consumers.includes('booth')),
  { id: 'quick', label: 'Quick check', width: 960, height: 540, consumers: ['spike'] },
];
const HERO = viewsJson.views.find((v) => v.id === 'hero') as ViewPreset;

for (const e of ENVS) option(sel('env-preset'), e.id, e.label, e.id === 'studio_soft');
for (const o of OUTPUTS) option(sel('output'), o.id, `${o.label} ${o.width}×${o.height}`, o.id === 'slide_16x9');
const lightFam = LIB.families.find((f) => f.id === 'light');
for (const t of lightFam?.tints ?? []) option(sel('light-color'), t.id, t.label, t.id === 'warm_white');
for (const l of lightFam?.levels?.items ?? [])
  option(sel('light-level'), l.id, `${l.label} (strength ${l.emissiveStrength})`, l.id === 'medium');

$('build-info').textContent = `spike ${SPIKE_VERSION} · three ${THREE_VERSION} · three-gpu-pathtracer ${PATHTRACER_VERSION}`;

// ---------------------------------------------------------------------------------------------
// Config

type SceneId = 'swatches' | 'heavy' | 'light' | 'materials' | 'glb';

interface Config {
  tracer: TracerKind;
  scene: SceneId;
  heavyTris: number;
  heavyMeshes: number;
  lightColor: string;
  lightLevel: string;
  glbYUp: boolean;
  envPreset: EnvPreset;
  envSource: 'procedural' | 'ultrahdr' | 'dropped';
  width: number;
  height: number;
  outputId: string;
  transparent: boolean;
  tiles: number;
  calls: number;
  bounces: number;
}

function readConfig(): Config {
  const out = OUTPUTS.find((o) => o.id === sel('output').value) ?? OUTPUTS[0]!;
  return {
    tracer: sel('tracer').value as TracerKind,
    scene: sel('scene').value as SceneId,
    heavyTris: Number(sel('heavy-tris').value),
    heavyMeshes: Number(sel('heavy-meshes').value),
    lightColor: sel('light-color').value,
    lightLevel: sel('light-level').value,
    glbYUp: chk('glb-yup'),
    envPreset: ENVS.find((e) => e.id === sel('env-preset').value) ?? ENVS[0]!,
    envSource: sel('env-source').value as Config['envSource'],
    width: out.width,
    height: out.height,
    outputId: out.id,
    transparent: chk('transparent'),
    tiles: Number(sel('tiles').value),
    calls: Number(sel('calls').value),
    bounces: Math.max(1, Math.min(20, Number($<HTMLInputElement>('bounces').value) || 6)),
  };
}

function syncSceneOptions(): void {
  const s = sel('scene').value;
  $('heavy-opts').style.display = s === 'heavy' ? '' : 'none';
  $('light-opts').style.display = s === 'light' ? '' : 'none';
  $('glb-opts').style.display = s === 'glb' ? '' : 'none';
  if (s === 'light') sel('env-preset').value = 'studio_night';
}
sel('scene').addEventListener('change', syncSceneOptions);
syncSceneOptions();

// ---------------------------------------------------------------------------------------------
// Environment info

interface MachineInfo {
  userAgent: string;
  userAgentData: unknown;
  platform: string;
  hardwareConcurrency: number;
  deviceMemoryGB: number | null;
  devicePixelRatio: number;
  screen: { width: number; height: number };
  webgl: Record<string, unknown> | { error: string };
  webgpu: WebGPUProbe;
  jsHeapAvailable: boolean;
}

async function collectMachine(): Promise<MachineInfo> {
  const nav = navigator as Navigator & {
    userAgentData?: { getHighEntropyValues(h: string[]): Promise<unknown> };
    deviceMemory?: number;
  };
  let uaData: unknown = null;
  try {
    uaData = nav.userAgentData
      ? await nav.userAgentData.getHighEntropyValues(['platform', 'platformVersion', 'architecture', 'model', 'fullVersionList'])
      : null;
  } catch {
    uaData = null;
  }
  let webgl: MachineInfo['webgl'];
  try {
    const c = document.createElement('canvas');
    const gl = c.getContext('webgl2');
    if (!gl) throw new Error('no WebGL2 context');
    webgl = webglInfo(gl);
    gl.getExtension('WEBGL_lose_context')?.loseContext();
  } catch (e) {
    webgl = { error: String(e) };
  }
  return {
    userAgent: navigator.userAgent,
    userAgentData: uaData,
    platform: navigator.platform,
    hardwareConcurrency: navigator.hardwareConcurrency,
    deviceMemoryGB: nav.deviceMemory ?? null,
    devicePixelRatio: window.devicePixelRatio,
    screen: { width: screen.width, height: screen.height },
    webgl,
    webgpu: await probeWebGPU(),
    jsHeapAvailable: heapMB() !== null,
  };
}

// ---------------------------------------------------------------------------------------------
// State

interface RunRecord {
  id: number;
  startedAt: string;
  mode: 'to1024' | 'sustained';
  tracer: TracerKind;
  tracerSettings: Record<string, unknown>;
  scene: SceneId;
  sceneParams: Record<string, unknown>;
  output: { id: string; width: number; height: number };
  environment: string;
  transparent: boolean;
  callsPerFrame: number;
  stats: BuiltScene['stats'];
  sceneBuildMs: number | null;
  tracerInitMs: number | null;
  bvhMs: number | null;
  loadPlusBvhMs: number | null;
  firstSampleMs: number | null;
  timeToMs: Record<string, number | null>;
  samplesReached: number;
  durationMs: number;
  samplesPerSecond: { steady: number | null; last5s: number | null };
  frameMs: { p50: number | null; p95: number | null; max: number | null; maxAfterFirstSample: number | null };
  heapMB: { before: number | null; afterBvh: number | null; peak: number | null };
  perMinute: { minute: number; samplesPerSecond: number }[];
  throttleDrop: number | null;
  fireflies256: number | null;
  stoppedEarly: boolean;
  error: string | null;
}

interface CheckRecord {
  check: string;
  tracer: TracerKind;
  at: string;
  verdict: string;
  details: Record<string, unknown>;
}

const state = {
  machine: null as MachineInfo | null,
  tracer: null as Tracer | null,
  tracerKey: '',
  built: null as BuiltScene | null,
  glbBytes: null as ArrayBuffer | null,
  glbName: '',
  droppedEnv: null as LoadedEnv | null,
  droppedEnvName: '',
  uhdrEnv: null as LoadedEnv | null,
  envCache: new Map<string, Texture>(),
  runs: [] as RunRecord[],
  checks: [] as CheckRecord[],
  busy: false,
  stop: false,
  liveTracker: null as SampleTracker | null,
};

// ---------------------------------------------------------------------------------------------
// Scene assembly

function disposeTree(root: Object3D | null): void {
  root?.traverse((o) => {
    const m = o as Mesh;
    if (!m.isMesh) return;
    m.geometry.dispose();
    for (const mat of Array.isArray(m.material) ? m.material : [m.material]) mat.dispose();
  });
}

async function buildScene(cfg: Config): Promise<BuiltScene> {
  const bd = cfg.envPreset.backdrop;
  const rgb = bd.rgb as unknown as Rgb;
  const withBackdrop = !cfg.transparent;
  switch (cfg.scene) {
    case 'swatches':
      return buildSwatchBoard(rgb, bd.roughness, withBackdrop);
    case 'heavy':
      return buildHeavy(cfg.heavyTris, cfg.heavyMeshes, rgb, bd.roughness, withBackdrop);
    case 'light':
      return buildLightTest(cfg.lightColor, cfg.lightLevel, rgb, bd.roughness, withBackdrop);
    case 'materials':
      return buildMaterials(rgb, bd.roughness, withBackdrop);
    case 'glb': {
      if (!state.glbBytes) throw new Error('No GLB loaded. Drop a .glb file on the page first.');
      const gltf = await new GLTFLoader().parseAsync(state.glbBytes.slice(0), '');
      return wrapGlb(gltf.scene, cfg.glbYUp, rgb, bd.roughness, withBackdrop);
    }
  }
}

function proceduralEnv(preset: EnvPreset): Texture {
  // studio_soft is bright; the dark presets (studio_dark, studio_night) use a dimmer dome.
  const dark = preset.backdrop.rgb[0]! < 80;
  const key = dark ? 'dark' : 'soft';
  let t = state.envCache.get(key);
  if (!t) {
    t = studioEnv(dark ? { ambient: 0.06, key: 10 } : { ambient: 0.4, key: 14 });
    state.envCache.set(key, t);
  }
  return t;
}

function envTexture(cfg: Config): { tex: Texture; label: string } {
  if (cfg.envSource === 'dropped' && state.droppedEnv)
    return { tex: state.droppedEnv.texture, label: `dropped ${state.droppedEnvName}` };
  if (cfg.envSource === 'ultrahdr' && state.uhdrEnv) return { tex: state.uhdrEnv.texture, label: 'generated via Ultra HDR' };
  return { tex: proceduralEnv(cfg.envPreset), label: 'generated' };
}

function contentBox(built: BuiltScene): Box3 {
  const box = new Box3();
  built.content.updateMatrixWorld(true);
  for (const child of built.content.children) if (child !== built.backdrop) box.expandByObject(child);
  return box;
}

function assemble(built: BuiltScene, cfg: Config, view: ViewPreset = HERO): { scene: Scene; camera: PerspectiveCamera; envLabel: string } {
  const scene = new Scene();
  const root = new Group();
  root.rotation.x = -Math.PI / 2; // Z up (presets) → Y up (three.js)
  root.add(built.content);
  scene.add(root);
  root.updateMatrixWorld(true);
  if (built.backdrop) built.backdrop.visible = !cfg.transparent;

  const { tex, label } = envTexture(cfg);
  const intensity = Math.pow(2, cfg.envPreset.exposureEv);
  scene.environment = tex;
  scene.environmentIntensity = intensity;
  scene.background = cfg.transparent ? null : tex;
  scene.backgroundIntensity = intensity;

  const box = contentBox(built);
  const f = frame(box.min.toArray(), box.max.toArray(), view, cfg.width, cfg.height);
  const camera = new PerspectiveCamera(f.fovYDeg, cfg.width / cfg.height, Math.max(f.distance / 1000, 0.001), f.distance * 100);
  const m = root.matrixWorld;
  camera.position.copy(new Vector3(...f.position).applyMatrix4(m));
  camera.up.copy(new Vector3(...f.up).transformDirection(m));
  camera.lookAt(new Vector3(...f.target).applyMatrix4(m));
  camera.updateMatrixWorld();
  return { scene, camera, envLabel: `${cfg.envPreset.id} (${label})` };
}

// ---------------------------------------------------------------------------------------------
// Tracer management

async function ensureTracer(cfg: Config): Promise<{ tracer: Tracer; initMs: number | null }> {
  const key = `${cfg.tracer}|${cfg.tiles}|${cfg.bounces}`;
  if (state.tracer && state.tracerKey === key) return { tracer: state.tracer, initMs: null };
  state.tracer?.dispose();
  state.tracer = null;
  $('canvas-slot').replaceChildren();
  const t0 = performance.now();
  const settings = { tiles: cfg.tiles, bounces: cfg.bounces };
  const tracer = cfg.tracer === 'webgl' ? new WebGLTracer(settings) : await createWebGPUTracer(settings);
  state.tracer = tracer;
  state.tracerKey = key;
  $('canvas-slot').append(tracer.canvas);
  return { tracer, initMs: performance.now() - t0 };
}

/** Draws the canvas into a 2D canvas. Call in the same task as renderSample(). */
function grab(canvas: HTMLCanvasElement): ImageData {
  const c = document.createElement('canvas');
  c.width = canvas.width;
  c.height = canvas.height;
  const ctx = c.getContext('2d', { willReadFrequently: true })!;
  ctx.drawImage(canvas, 0, 0);
  return ctx.getImageData(0, 0, c.width, c.height);
}

/** Render on rAF until `n` samples, then run `onDone` right after a renderSample(). */
function renderUntil<T>(tracer: Tracer, n: number, onDone: () => T, timeoutMs = 180_000): Promise<T> {
  const start = performance.now();
  return new Promise((resolve, reject) => {
    let lastPoll = 0;
    const tick = (now: number) => {
      try {
        tracer.renderSample();
        if (now - lastPoll > 150) {
          lastPoll = now;
          void tracer.poll();
        }
        if (tracer.samples() >= n) return resolve(onDone());
        if (state.stop) return reject(new Error('stopped'));
        if (now - start > timeoutMs) return reject(new Error(`timed out before ${n} samples`));
        requestAnimationFrame(tick);
      } catch (e) {
        reject(e instanceof Error ? e : new Error(String(e)));
      }
    };
    requestAnimationFrame(tick);
  });
}

// ---------------------------------------------------------------------------------------------
// Runs

function setBusy(b: boolean): void {
  state.busy = b;
  document.querySelectorAll<HTMLButtonElement>('#panel button').forEach((btn) => {
    if (btn.id === 'stop') btn.disabled = !b;
    else if (btn.id !== 'download' && btn.id !== 'save-png') btn.disabled = b;
  });
}

function sceneParams(cfg: Config): Record<string, unknown> {
  switch (cfg.scene) {
    case 'heavy':
      return { triangles: cfg.heavyTris, meshes: cfg.heavyMeshes };
    case 'light':
      return { led: `light.${cfg.lightColor}.${cfg.lightLevel}` };
    case 'glb':
      return { file: state.glbName, yUp: cfg.glbYUp };
    default:
      return {};
  }
}

async function run(mode: RunRecord['mode']): Promise<void> {
  if (state.busy) return;
  setBusy(true);
  state.stop = false;
  const cfg = readConfig();
  const rec: RunRecord = {
    id: state.runs.length + 1,
    startedAt: new Date().toISOString(),
    mode,
    tracer: cfg.tracer,
    tracerSettings: {},
    scene: cfg.scene,
    sceneParams: sceneParams(cfg),
    output: { id: cfg.outputId, width: cfg.width, height: cfg.height },
    environment: cfg.envPreset.id,
    transparent: cfg.transparent,
    callsPerFrame: cfg.calls,
    stats: { meshes: 0, triangles: 0, materials: 0 },
    sceneBuildMs: null,
    tracerInitMs: null,
    bvhMs: null,
    loadPlusBvhMs: null,
    firstSampleMs: null,
    timeToMs: {},
    samplesReached: 0,
    durationMs: 0,
    samplesPerSecond: { steady: null, last5s: null },
    frameMs: { p50: null, p95: null, max: null, maxAfterFirstSample: null },
    heapMB: { before: heapMB(), afterBvh: null, peak: heapMB() },
    perMinute: [],
    throttleDrop: null,
    fireflies256: null,
    stoppedEarly: false,
    error: null,
  };
  try {
    log(`Run ${rec.id}: ${cfg.tracer}, scene ${cfg.scene}, ${cfg.width}×${cfg.height}, ${mode}`);
    // Free the previous scene first so heap numbers are about this run.
    disposeTree(state.built?.content ?? null);
    state.built = null;
    await new Promise((r) => setTimeout(r, 50));

    const { tracer, initMs } = await ensureTracer(cfg);
    rec.tracerInitMs = round(initMs, 1);
    rec.tracerSettings = tracer.settingsSnapshot();
    tracer.setSize(cfg.width, cfg.height);

    const t0 = performance.now();
    const built = await buildScene(cfg);
    rec.sceneBuildMs = round(performance.now() - t0, 1);
    state.built = built;
    rec.stats = built.stats;
    $('legend').textContent = built.legend.join(' ');
    const { scene, camera, envLabel } = assemble(built, cfg);
    rec.environment = envLabel;
    log(`  scene built in ${rec.sceneBuildMs} ms: ${built.stats.meshes} meshes, ${built.stats.triangles.toLocaleString()} triangles`);

    const bvh = await tracer.setScene(scene, camera);
    rec.bvhMs = round(bvh, 1);
    rec.loadPlusBvhMs = round((rec.sceneBuildMs ?? 0) + bvh, 1);
    rec.heapMB.afterBvh = heapMB();
    log(`  setScene (BVH + upload) ${rec.bvhMs} ms`);
    tracer.reset();

    const tracker = new SampleTracker();
    state.liveTracker = tracker;
    const frames: { t: number; dt: number }[] = [];
    const target = mode === 'to1024' ? 1024 : Infinity;
    const limit = mode === 'to1024' ? RUN_TIMEOUT_MS : SUSTAINED_MS;
    const start = performance.now();
    let lastFrame = start;
    let lastUi = 0;
    let lastPoll = 0;

    await new Promise<void>((resolve, reject) => {
      const tick = (now: number) => {
        try {
          frames.push({ t: now - start, dt: now - lastFrame });
          lastFrame = now;
          for (let i = 0; i < cfg.calls; i++) tracer.renderSample();
          if (cfg.scene === 'light' && rec.fireflies256 === null && tracer.samples() >= 256) {
            const img = grab(tracer.canvas);
            rec.fireflies256 = countFireflies(img.data, img.width, img.height);
            log(`  fireflies at 256 samples: ${rec.fireflies256}`);
          }
          const t = performance.now() - start;
          tracker.add(t, tracer.samples());
          if (now - lastPoll > 200) {
            lastPoll = now;
            void tracer.poll();
          }
          if (now - lastUi > 250) {
            lastUi = now;
            const h = heapMB();
            if (h !== null) rec.heapMB.peak = Math.max(rec.heapMB.peak ?? 0, h);
            hud(rec, tracker, t, mode);
            if (mode === 'sustained') renderMinutes(tracker.perMinute());
          }
          if (state.stop) {
            rec.stoppedEarly = true;
            return resolve();
          }
          if (tracker.latest.samples >= target || t >= limit) return resolve();
          requestAnimationFrame(tick);
        } catch (e) {
          reject(e instanceof Error ? e : new Error(String(e)));
        }
      };
      requestAnimationFrame(tick);
    });

    // WebGPU counts arrive asynchronously; take one last reading.
    await tracer.poll();
    tracker.add(performance.now() - start, tracer.samples());

    rec.durationMs = round(tracker.latest.t, 0) ?? 0;
    rec.samplesReached = round(tracker.latest.samples, 1) ?? 0;
    rec.firstSampleMs = round(tracker.firstSampleMs, 0);
    for (const m of MILESTONES) rec.timeToMs[String(m)] = round(tracker.milestones.get(m), 0);
    rec.samplesPerSecond = { steady: round(tracker.steadyRate(), 2), last5s: round(tracker.rate(5000), 2) };
    const dts = frames.slice(1).map((f) => f.dt);
    const afterFirst = frames.filter((f) => tracker.firstSampleMs !== null && f.t > tracker.firstSampleMs + 500).map((f) => f.dt);
    rec.frameMs = {
      p50: round(percentile(dts, 50), 1),
      p95: round(percentile(dts, 95), 1),
      max: round(Math.max(0, ...dts), 1),
      maxAfterFirstSample: afterFirst.length ? round(Math.max(...afterFirst), 1) : null,
    };
    const perMinute = tracker.perMinute();
    rec.perMinute = perMinute.map((r) => ({ minute: r.minute, samplesPerSecond: round(r.samplesPerSecond, 2) ?? 0 }));
    rec.throttleDrop = round(throttleDrop(perMinute), 3);
    if (mode === 'sustained') renderMinutes(perMinute);
    hud(rec, tracker, tracker.latest.t, mode);
    log(`  done: ${rec.samplesReached} samples in ${(rec.durationMs / 1000).toFixed(1)} s, ${rec.samplesPerSecond.steady} samples/s`);
  } catch (e) {
    rec.error = e instanceof Error ? e.message : String(e);
    log(`  ERROR: ${rec.error}`);
    if (cfg.tracer === 'webgpu') {
      state.tracer?.dispose();
      state.tracer = null;
      state.tracerKey = '';
    }
  } finally {
    state.runs.push(rec);
    state.liveTracker = null;
    renderRuns();
    setBusy(false);
  }
}

function hud(rec: RunRecord, tr: SampleTracker, t: number, mode: string): void {
  const ms = (v: number | undefined) => (v === undefined ? '—' : `${(v / 1000).toFixed(1)} s`);
  const lines = [
    `${rec.tracer.toUpperCase()}  ${rec.scene}  ${rec.output.width}×${rec.output.height}  ${mode}`,
    `${rec.stats.meshes} meshes, ${rec.stats.triangles.toLocaleString()} tris`,
    `build ${rec.sceneBuildMs} ms   BVH ${rec.bvhMs} ms`,
    `samples ${tr.latest.samples.toFixed(1)}   elapsed ${(t / 1000).toFixed(1)} s`,
    `rate ${tr.rate(5000).toFixed(2)}/s (5 s)   steady ${tr.steadyRate().toFixed(2)}/s`,
    `to 64 ${ms(tr.milestones.get(64))}  256 ${ms(tr.milestones.get(256))}  1024 ${ms(tr.milestones.get(1024))}`,
  ];
  const h = heapMB();
  if (h !== null) lines.push(`JS heap ${h} MB`);
  $('hud').textContent = lines.join('\n');
}

// ---------------------------------------------------------------------------------------------
// Tables

function table(el: HTMLTableElement, head: string[], rows: (string | number | null)[][], classes?: (string | null)[][]): void {
  const h = `<tr>${head.map((c) => `<th>${c}</th>`).join('')}</tr>`;
  const b = rows
    .map(
      (r, i) =>
        `<tr>${r.map((c, j) => `<td class="${classes?.[i]?.[j] ?? ''}">${c === null ? '—' : String(c)}</td>`).join('')}</tr>`,
    )
    .join('');
  el.innerHTML = h + b;
}

const sec = (ms: number | null | undefined) => (ms === null || ms === undefined ? null : (ms / 1000).toFixed(1));

function renderRuns(): void {
  table(
    $<HTMLTableElement>('runs'),
    ['#', 'renderer', 'scene', 'size', 'meshes', 'tris', 'build ms', 'BVH ms', '1st sample s', 'to 64 s', 'to 256 s', 'to 1024 s', 'samples/s', 'frame p95 ms', 'max frame ms', 'heap MB', 'fireflies', 'note'],
    state.runs.map((r) => [
      r.id,
      r.tracer,
      r.scene + (r.sceneParams.triangles ? ` ${Number(r.sceneParams.triangles) / 1000}k/${String(r.sceneParams.meshes)}` : ''),
      `${r.output.width}×${r.output.height}`,
      r.stats.meshes,
      r.stats.triangles.toLocaleString(),
      r.sceneBuildMs,
      r.bvhMs,
      sec(r.firstSampleMs),
      sec(r.timeToMs['64']),
      sec(r.timeToMs['256']),
      sec(r.timeToMs['1024']),
      r.samplesPerSecond.steady,
      r.frameMs.p95,
      r.frameMs.maxAfterFirstSample,
      r.heapMB.peak,
      r.fireflies256,
      r.error ?? (r.stoppedEarly ? 'stopped' : r.mode === 'sustained' ? `sustained, drop ${r.throttleDrop ?? '—'}` : ''),
    ]),
  );
}

function renderMinutes(rates: { minute: number; samplesPerSecond: number }[]): void {
  table(
    $<HTMLTableElement>('minutes'),
    ['minute', 'samples/s'],
    rates.map((r) => [r.minute, r.samplesPerSecond.toFixed(2)]),
  );
}

function renderChecks(): void {
  table(
    $<HTMLTableElement>('checks'),
    ['check', 'renderer', 'verdict', 'details'],
    state.checks.map((c) => [c.check, c.tracer, c.verdict, JSON.stringify(c.details)]),
    state.checks.map((c) => [null, null, /pass|honored|works/.test(c.verdict) ? 'good' : 'bad', null]),
  );
}

// ---------------------------------------------------------------------------------------------
// Feature checks

async function withCheck(name: string, fn: (cfg: Config, tracer: Tracer) => Promise<CheckRecord>): Promise<void> {
  if (state.busy) return;
  setBusy(true);
  state.stop = false;
  const cfg = readConfig();
  try {
    disposeTree(state.built?.content ?? null);
    state.built = null;
    const { tracer } = await ensureTracer(cfg);
    log(`Check: ${name} (${cfg.tracer})`);
    const rec = await fn(cfg, tracer);
    state.checks.push(rec);
    log(`  ${name}: ${rec.verdict}`);
  } catch (e) {
    const msg = e instanceof Error ? e.message : String(e);
    state.checks.push({ check: name, tracer: cfg.tracer, at: new Date().toISOString(), verdict: 'error', details: { error: msg } });
    log(`  ${name} ERROR: ${msg}`);
  } finally {
    renderChecks();
    setBusy(false);
  }
}

async function alphaCheck(cfg0: Config, tracer: Tracer): Promise<CheckRecord> {
  const cfg: Config = { ...cfg0, transparent: true, width: 960, height: 540, scene: cfg0.scene === 'glb' && !state.glbBytes ? 'materials' : cfg0.scene };
  tracer.setSize(cfg.width, cfg.height);
  const built = await buildScene(cfg);
  state.built = built;
  const { scene, camera } = assemble(built, cfg);
  await tracer.setScene(scene, camera);
  tracer.reset();
  const blob = await renderUntil(tracer, 32, () => {
    const p = new Promise<Blob | null>((res) => tracer.canvas.toBlob(res, 'image/png'));
    return p;
  });
  if (!blob) throw new Error('toBlob returned null');
  const bmp = await createImageBitmap(blob);
  const c = document.createElement('canvas');
  c.width = bmp.width;
  c.height = bmp.height;
  const ctx = c.getContext('2d')!;
  ctx.drawImage(bmp, 0, 0);
  const img = ctx.getImageData(0, 0, c.width, c.height);
  const frac = transparentFraction(img.data);
  const cornerAlpha = img.data[3] ?? 255;
  offerDownload(blob, `s8-alpha-${cfg.tracer}.png`, 'Save the transparent PNG');
  const pass = frac > 0.05 && cornerAlpha === 0;
  return {
    check: 'transparent PNG',
    tracer: cfg.tracer,
    at: new Date().toISOString(),
    verdict: pass ? 'pass' : 'fail',
    details: { transparentFraction: round(frac, 3), cornerAlpha, png: { width: img.width, height: img.height, bytes: blob.size } },
  };
}

async function ultraHdrCheck(cfg0: Config, tracer: Tracer): Promise<CheckRecord> {
  const t0 = performance.now();
  const { bytes, peak } = await encodeStudioUltraHdr();
  const encodeMs = performance.now() - t0;
  const t1 = performance.now();
  const env = await loadUltraHdr(bytes);
  const loadMs = performance.now() - t1;
  state.uhdrEnv = env;
  offerDownload(new Blob([bytes.slice().buffer as ArrayBuffer], { type: 'image/jpeg' }), 's8-generated-ultrahdr.jpg', 'Save the generated Ultra HDR JPEG');
  // Render the materials scene lit only by it.
  // Pin studio_soft (0 EV), as the A/B checks do. Otherwise a run after the Light test inherits
  // studio_night's -4 EV and the render comes out nearly black, a false "fail" (S8 Chrome run,
  // 2026-11-28).
  const cfg: Config = {
    ...cfg0,
    scene: 'materials',
    envSource: 'ultrahdr',
    envPreset: ENVS.find((e) => e.id === 'studio_soft') ?? cfg0.envPreset,
    width: 960,
    height: 540,
    transparent: false,
  };
  tracer.setSize(cfg.width, cfg.height);
  const built = await buildScene(cfg);
  state.built = built;
  const { scene, camera } = assemble(built, cfg);
  await tracer.setScene(scene, camera);
  tracer.reset();
  const img = await renderUntil(tracer, 16, () => grab(tracer.canvas));
  let sum = 0;
  for (let i = 0; i < img.data.length; i += 4) sum += img.data[i]! + img.data[i + 1]! + img.data[i + 2]!;
  const meanRgb = sum / (img.data.length / 4) / 3;
  const hdrKept = env.maxValue > 1.5;
  const rendered = meanRgb > 5;
  // also enable the source in the dropdown
  sel('env-source').value = 'ultrahdr';
  return {
    check: 'Ultra HDR environment',
    tracer: cfg.tracer,
    at: new Date().toISOString(),
    verdict: hdrKept && rendered ? 'works' : 'fail',
    details: {
      fileBytes: bytes.length,
      encodeMs: round(encodeMs, 0),
      loadMs: round(loadMs, 0),
      size: `${env.width}×${env.height}`,
      encodedPeak: round(peak, 2),
      loadedMax: round(env.maxValue, 2),
      hdrValuesAboveOneKept: hdrKept,
      meanRgbOfRender: round(meanRgb, 1),
    },
  };
}

async function featureCheck(feature: Feature, cfg0: Config, tracer: Tracer): Promise<CheckRecord> {
  const cfg: Config = { ...cfg0, width: 512, height: 512, transparent: false, envSource: 'procedural', envPreset: ENVS.find((e) => e.id === 'studio_soft') ?? cfg0.envPreset };
  tracer.setSize(cfg.width, cfg.height);
  const view: ViewPreset = { ...HERO, margin: 0.0 };
  const shots: ImageData[] = [];
  for (const on of [false, false, true]) {
    disposeTree(state.built?.content ?? null);
    const built = buildFeatureProbe(feature, on);
    state.built = built;
    const { scene, camera } = assemble(built, cfg, view);
    // frame the sphere, not the striped floor
    camera.position.multiplyScalar(0.5);
    camera.updateMatrixWorld();
    await tracer.setScene(scene, camera);
    tracer.reset();
    shots.push(await renderUntil(tracer, 64, () => grab(tracer.canvas)));
  }
  const noise = meanAbsDiff(shots[0]!.data, shots[1]!.data);
  const diff = meanAbsDiff(shots[0]!.data, shots[2]!.data);
  const verdict = featureVerdict(diff, noise);
  return {
    check: `${feature} A/B`,
    tracer: cfg.tracer,
    at: new Date().toISOString(),
    verdict,
    details: { meanAbsDiffOnVsOff: round(diff, 3), noiseFloorOffVsOff: round(noise, 3), samples: 64 },
  };
}

// ---------------------------------------------------------------------------------------------
// Files

function offerDownload(blob: Blob, name: string, label?: string): void {
  const url = URL.createObjectURL(blob);
  const a = document.createElement('a');
  a.href = url;
  a.download = name;
  if (label) {
    a.textContent = label;
    a.style.display = 'block';
    $('log').before(a);
  } else {
    a.click();
    setTimeout(() => URL.revokeObjectURL(url), 10_000);
  }
}

async function handleFile(file: File): Promise<void> {
  const name = file.name.toLowerCase();
  const buf = await file.arrayBuffer();
  try {
    if (name.endsWith('.glb')) {
      state.glbBytes = buf;
      state.glbName = file.name;
      $('glb-status').textContent = `Loaded ${file.name} (${(buf.byteLength / 1048576).toFixed(1)} MB). Press Run.`;
      sel('scene').value = 'glb';
      syncSceneOptions();
      log(`GLB ready: ${file.name}`);
    } else if (name.endsWith('.jpg') || name.endsWith('.jpeg')) {
      const t0 = performance.now();
      const env = await loadUltraHdr(new Uint8Array(buf));
      setDroppedEnv(env, file.name);
      log(`Ultra HDR ${file.name}: ${env.width}×${env.height}, max ${env.maxValue.toFixed(2)}, ${(performance.now() - t0).toFixed(0)} ms`);
      state.checks.push({
        check: 'Ultra HDR (dropped file)',
        tracer: readConfig().tracer,
        at: new Date().toISOString(),
        verdict: env.maxValue > 1.5 ? 'works' : 'loaded, but no values above 1',
        details: { file: file.name, size: `${env.width}×${env.height}`, loadedMax: round(env.maxValue, 2) },
      });
      renderChecks();
    } else if (name.endsWith('.hdr')) {
      const env = loadRgbe(buf);
      setDroppedEnv(env, file.name);
      log(`HDR ${file.name}: ${env.width}×${env.height}, max ${env.maxValue.toFixed(2)}`);
    } else {
      log(`Ignored ${file.name}: use .glb, .jpg (Ultra HDR) or .hdr`);
    }
  } catch (e) {
    log(`Could not read ${file.name}: ${e instanceof Error ? e.message : String(e)}`);
  }
}

function setDroppedEnv(env: LoadedEnv, fileName: string): void {
  state.droppedEnv?.texture.dispose();
  state.droppedEnv = env;
  state.droppedEnvName = fileName;
  const opt = sel('env-source').querySelector<HTMLOptionElement>('option[value="dropped"]')!;
  opt.disabled = false;
  opt.textContent = `Dropped: ${fileName}`;
  sel('env-source').value = 'dropped';
}

$<HTMLInputElement>('file').addEventListener('change', (e) => {
  const f = (e.target as HTMLInputElement).files?.[0];
  if (f) void handleFile(f);
});
window.addEventListener('dragover', (e) => {
  e.preventDefault();
  document.body.classList.add('dragging');
});
window.addEventListener('dragleave', (e) => {
  if (e.relatedTarget === null) document.body.classList.remove('dragging');
});
window.addEventListener('drop', (e) => {
  e.preventDefault();
  document.body.classList.remove('dragging');
  const f = e.dataTransfer?.files[0];
  if (f) void handleFile(f);
});

function report(): unknown {
  return {
    tool: 'renderkit-s8-spike',
    version: SPIKE_VERSION,
    three: THREE_VERSION,
    threeGpuPathtracer: PATHTRACER_VERSION,
    createdAt: new Date().toISOString(),
    machine: state.machine,
    runs: state.runs,
    checks: state.checks,
  };
}

$('download').addEventListener('click', () => {
  const browser = /Chrome\//.test(navigator.userAgent) ? 'chrome' : /Safari\//.test(navigator.userAgent) ? 'safari' : 'browser';
  const stamp = new Date().toISOString().replace(/[:.]/g, '-').slice(0, 19);
  offerDownload(new Blob([JSON.stringify(report(), null, 2)], { type: 'application/json' }), `s8-results-${browser}-${stamp}.json`);
});

$('save-png').addEventListener('click', () => {
  const t = state.tracer;
  if (!t) return log('Nothing rendered yet.');
  // capture in the same task as a render, since the drawing buffer is not preserved
  t.renderSample();
  t.canvas.toBlob((b) => b && offerDownload(b, `s8-${state.runs.at(-1)?.scene ?? 'render'}-${t.kind}.png`), 'image/png');
});

$('run').addEventListener('click', () => void run('to1024'));
$('sustained').addEventListener('click', () => void run('sustained'));
$('stop').addEventListener('click', () => {
  state.stop = true;
});
$('check-alpha').addEventListener('click', () => void withCheck('transparent PNG', alphaCheck));
$('check-uhdr').addEventListener('click', () => void withCheck('Ultra HDR environment', ultraHdrCheck));
$('check-aniso').addEventListener('click', () => void withCheck('anisotropy A/B', (c, t) => featureCheck('anisotropy', c, t)));
$('check-coat').addEventListener('click', () => void withCheck('clearcoat A/B', (c, t) => featureCheck('clearcoat', c, t)));
$('check-trans').addEventListener('click', () => void withCheck('transmission A/B', (c, t) => featureCheck('transmission', c, t)));

window.addEventListener('error', (e) => log(`Uncaught: ${e.message}`));
window.addEventListener('unhandledrejection', (e) => log(`Unhandled rejection: ${String(e.reason)}`));

// ---------------------------------------------------------------------------------------------
// Startup

void (async () => {
  state.machine = await collectMachine();
  $('machine').textContent = JSON.stringify(state.machine, null, 2);
  const gpu = state.machine.webgpu;
  const opt = sel('tracer').querySelector<HTMLOptionElement>('option[value="webgpu"]')!;
  if (!gpu.available) {
    opt.disabled = true;
    opt.textContent = 'WebGPU path tracer (unavailable)';
    $('webgpu-status').textContent = `WebGPU unavailable: ${gpu.reason}`;
  } else {
    $('webgpu-status').textContent = 'WebGPU adapter found. The WebGPU tracer may still fail at setup; errors are recorded, not fatal.';
  }
  renderRuns();
  renderChecks();
  log('Ready. Pick a scene and press Run.');
})();
