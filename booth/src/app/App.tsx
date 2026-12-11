import type { JSX } from 'preact';
import { useCallback, useEffect, useMemo, useRef, useState } from 'preact/hooks';
import type { CameraParams } from '../framing/framing';
import { orbit } from '../framing/framing';
import { F_STOPS, depthOfFieldM, isClick, pointerToNdc } from '../framing/focus';
import { hexRgb, rgbHex, type MaterialChoice } from '../materials/library';
import { DEFAULT_FLAGS, materialSpec, type MaterialFlags, type MaterialSpec } from '../materials/physical';
import { loadGlb, type LoadedModel } from '../model/load';
import { TRIANGLE_WARNING, effectiveChoice, type Overrides, type PartInfo } from '../model/parts';
import { ENVIRONMENTS, LIGHTING, OUTPUTS, QUALITIES, VIEWS, output as outputPreset, quality as qualityPreset } from '../presets/presets';
import type { RendererKind } from '../render/backend';
import { Booth, NeedsFreshCanvas, type BoothStatus } from '../render/booth';
import { RateWindow, estimateRenderSeconds, formatEstimate, formatSeconds, predictedRate, progress } from '../render/progress';
import { hdriAvailable, type EnvEncoding } from '../scene/environment';
import { keyLightSide } from '../scene/lighting';
import { isClearBackground } from '../render/transparent';
import { defaultCamera, defaultEnvironment, defaultSceneState, parse, reapplyReport, serialize, setupFileName, type CameraState, type EnvironmentState, type OutputState } from '../setup/renderbooth';
import { AUTO_Y_UP_NOTE, UP_AXES, UP_AXIS_LABELS, isUpAxis, type UpAxis } from '../glb/up-axis';
import { PartList } from './PartList';
import { provenance, stampPng } from './provenance';

const BOOTH_VERSION = __BOOTH_VERSION__;

/**
 * Material flags for the renderer in use. Anisotropy (brushed aluminum) is on with WebGPU, which
 * honors it, and off with WebGL, which ignores it (S8, ADR 0007). Clearcoat is off with WebGL,
 * whose tracer renders clearcoat parts black on a cold start. ?anisotropy= and ?clearcoat=0 or 1
 * override.
 */
function flagsFor(renderer: RendererKind | null): MaterialFlags {
  const q = new URLSearchParams(location.search);
  const flag = (name: string, dflt: boolean): boolean => (q.get(name) === '1' ? true : q.get(name) === '0' ? false : dflt);
  return { ...DEFAULT_FLAGS, anisotropy: flag('anisotropy', renderer === 'webgpu'), clearcoat: flag('clearcoat', renderer !== 'webgl') };
}

/** ?renderer=webgl forces the WebGL fallback (for testing it on a WebGPU machine). */
function rendererPrefFromUrl(): 'auto' | 'webgl' {
  return new URLSearchParams(location.search).get('renderer') === 'webgl' ? 'webgl' : 'auto';
}

const RENDERER_LABEL: Record<RendererKind, string> = { webgpu: 'WebGPU', webgl: 'WebGL' };

function download(blob: Blob, name: string): void {
  const url = URL.createObjectURL(blob);
  const a = document.createElement('a');
  a.href = url;
  a.download = name;
  document.body.append(a);
  a.click();
  a.remove();
  setTimeout(() => URL.revokeObjectURL(url), 10_000);
}

function stamp(): string {
  const d = new Date();
  const p = (n: number): string => n.toString().padStart(2, '0');
  return `${d.getFullYear()}${p(d.getMonth() + 1)}${p(d.getDate())}-${p(d.getHours())}${p(d.getMinutes())}`;
}

function specsFor(model: LoadedModel, overrides: Overrides, flags: MaterialFlags): MaterialSpec[] {
  const specs: MaterialSpec[] = [];
  for (const part of model.parts) {
    for (const prim of part.primitives) {
      specs[prim.index] = materialSpec(effectiveChoice(part, prim, overrides).choice, prim.partColor, flags);
    }
  }
  return specs;
}

export function App(): JSX.Element {
  const canvasRef = useRef<HTMLCanvasElement>(null);
  const fileRef = useRef<HTMLInputElement>(null);
  const boothRef = useRef<Booth | null>(null);
  // The path tracer (ADR 0007): WebGPU when available, else WebGL. A WebGPU start that fails after
  // claiming the canvas retries with WebGL on a new canvas (canvasKey remounts it).
  const [rendererPref, setRendererPref] = useState(rendererPrefFromUrl);
  const [canvasKey, setCanvasKey] = useState(0);
  const [rendererKind, setRendererKind] = useState<RendererKind | null>(null);
  const [rendererNote, setRendererNote] = useState<string | null>(null);
  // Bumped when a Booth is ready, so the effects below push the current state into it.
  const [boothReady, setBoothReady] = useState(0);
  const flags = useMemo(() => flagsFor(rendererKind), [rendererKind]);

  const [model, setModel] = useState<LoadedModel | null>(null);
  // The loaded GLB's file name, so a saved setup file is named after it (setupFileName).
  const [glbName, setGlbName] = useState<string | null>(null);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [notes, setNotes] = useState<string[]>([]);
  const [overrides, setOverrides] = useState<Overrides>({ parts: {}, colors: {} });
  const [camera, setCamera] = useState<CameraState>(defaultCamera());
  const [env, setEnv] = useState<EnvironmentState>(defaultEnvironment());
  const [out, setOut] = useState<OutputState>(defaultSceneState().output);
  const [envNote, setEnvNote] = useState<string | null>(null);
  const [envEncoding, setEnvEncoding] = useState<EnvEncoding>('fallback');
  const [focusNote, setFocusNote] = useState<string | null>(null);
  const [status, setStatus] = useState<BoothStatus | null>(null);
  const rateWindow = useRef(new RateWindow());
  const barFloor = useRef(0);
  const lastElapsed = useRef(0);
  const [dragging, setDragging] = useState(false);
  const [webglError, setWebglError] = useState<string | null>(null);
  const orbiting = useRef(false);
  const [preparing, setPreparing] = useState(false);
  // BVH build progress (0..1) during a WebGPU worker build, else null.
  const [buildProgress, setBuildProgress] = useState<number | null>(null);
  // Which GLB axis points up (glb/up-axis.ts). Changing it loads the kept GLB bytes again.
  const [upAxis, setUpAxis] = useState<UpAxis>('auto');
  const glbBytes = useRef<Uint8Array | null>(null);
  const loadSeq = useRef(0);

  // Renderer lifetime.
  useEffect(() => {
    const canvas = canvasRef.current;
    if (!canvas) return;
    let cancelled = false;
    let t: ReturnType<typeof setInterval> | undefined;
    void Booth.create(
      canvas,
      {
        onPreparing: (p) => {
          setPreparing(p);
          setBuildProgress(null);
        },
        onBuildProgress: setBuildProgress,
        onFailure: setError,
        onEnvironment: (info) => {
          setEnvNote(info.note);
          setEnvEncoding(info.encoding);
        },
      },
      { prefer: rendererPref },
    ).then(
      ({ booth, fallbackReason }) => {
        if (cancelled) {
          booth.dispose();
          return;
        }
        boothRef.current = booth;
        setRendererKind(booth.status().renderer);
        setRendererNote((prev) => (fallbackReason ? (prev ? `${prev}; ` : '') + `using WebGL: ${fallbackReason}` : prev));
        setBoothReady((n) => n + 1);
        t = setInterval(() => {
          const b = boothRef.current;
          if (!b) return;
          const st = b.status();
          // Feed the recent-speed window during a render; a new render (elapsed going back)
          // starts it over.
          if (st.rendering) {
            if (st.elapsedMs < lastElapsed.current) {
              rateWindow.current.reset();
              barFloor.current = 0;
            }
            rateWindow.current.add(st.elapsedMs, st.samples);
          } else {
            rateWindow.current.reset();
            barFloor.current = 0;
          }
          lastElapsed.current = st.elapsedMs;
          setStatus(st);
        }, 250);
      },
      (e: unknown) => {
        if (cancelled) return;
        if (e instanceof NeedsFreshCanvas) {
          setRendererNote(e.message);
          setRendererPref('webgl');
          setCanvasKey((k) => k + 1);
          return;
        }
        setWebglError(`This browser couldn't start WebGL 2 (${String(e)}).`);
      },
    );
    return () => {
      cancelled = true;
      if (t) clearInterval(t);
      boothRef.current?.dispose();
      boothRef.current = null;
    };
  }, [canvasKey, rendererPref]);

  const outPreset = outputPreset(out.id);
  useEffect(() => boothRef.current?.setOutputSize(outPreset.width, outPreset.height), [outPreset.width, outPreset.height, boothReady]);
  useEffect(() => boothRef.current?.setEnvironment(env), [env, boothReady]);
  useEffect(() => boothRef.current?.setModel(model), [model, boothReady]);
  useEffect(() => {
    if (model) boothRef.current?.setMaterials(specsFor(model, overrides, flags));
  }, [model, overrides, flags, boothReady]);
  useEffect(() => boothRef.current?.setCamera(camera, !orbiting.current), [camera, boothReady]);

  // Loading.
  const loadFiles = useCallback(async (files: FileList | File[] | null) => {
    if (!files) return;
    const list = [...files];
    const glb = list.find((f) => /\.(glb|gltf)$/i.test(f.name) || f.type === 'model/gltf-binary');
    const setup = list.find((f) => /\.renderbooth\.json$|\.json$/i.test(f.name));
    setError(null);
    const msgs: string[] = [];
    let nextOverrides = overrides;
    let nextUp = upAxis;
    if (setup) {
      try {
        const r = parse(await setup.text());
        nextOverrides = r.state.overrides;
        nextUp = r.state.model.upAxis;
        setOverrides(r.state.overrides);
        setCamera(r.state.camera);
        setEnv(r.state.environment);
        setOut(r.state.output);
        setUpAxis(nextUp);
        msgs.push(`Loaded setup ${setup.name}.`, ...r.warnings);
      } catch (e) {
        setError(e instanceof Error ? e.message : String(e));
        return;
      }
    }
    const bytes = glb ? new Uint8Array(await glb.arrayBuffer()) : glbBytes.current;
    // A setup file alone, with a model already loaded, may turn that model.
    if (bytes && (glb || (model && model.normalize.upAxis !== nextUp))) {
      const seq = ++loadSeq.current;
      setLoading(true);
      try {
        const m = await loadGlb(bytes, nextUp);
        if (seq !== loadSeq.current) return; // a newer load or up-axis change won
        glbBytes.current = bytes;
        setModel(m);
        if (glb) setGlbName(glb.name);
        if (m.triangles > TRIANGLE_WARNING) {
          msgs.push(
            `This model has ${m.triangles.toLocaleString()} triangles, more than ${TRIANGLE_WARNING.toLocaleString()}. Rendering will be slow. Re-export the GLB from Onshape at Coarse or Medium resolution.`,
          );
        }
        if (m.normalize.provisional) msgs.push('Using provisional GLB rules (auto up axis, meters) until spike S1 writes shared/glb/GLB.md.');
        if (nextUp !== 'auto') msgs.push(`Up axis: ${UP_AXIS_LABELS[nextUp]}.`);
        else if (m.normalize.upAxisUsed === '+Y') msgs.push(AUTO_Y_UP_NOTE);
        const rep = reapplyReport(m.parts, nextOverrides);
        if (rep.matched.length + rep.matchedColors.length > 0) msgs.push(`Reapplied ${rep.matched.length} part and ${rep.matchedColors.length} color overrides.`);
        if (rep.unmatched.length > 0) msgs.push(`No part matches ${rep.unmatched.length} saved override(s): ${rep.unmatched.join(', ')}.`);
      } catch (e) {
        setError(`Couldn't read ${glb?.name ?? glbName ?? 'the model'}: ${e instanceof Error ? e.message : String(e)}`);
      } finally {
        if (seq === loadSeq.current) setLoading(false);
      }
    } else if (!setup) {
      setError('Drop a .glb file exported from Onshape, or a .renderbooth.json setup file.');
    }
    setNotes(msgs);
  }, [overrides, upAxis, model, glbName]);

  // Up axis: load the same GLB again with the new turn, so framing, the floor, the ground shadow,
  // part boxes and wood coordinates all follow (Booth.setModel re-frames and restarts the tracer).
  // A clicked focus point was in the old frame, so focus goes back to the model center.
  const changeUpAxis = useCallback(async (up: UpAxis) => {
    setUpAxis(up);
    const bytes = glbBytes.current;
    if (!bytes) return;
    const seq = ++loadSeq.current;
    setLoading(true);
    setError(null);
    try {
      const m = await loadGlb(bytes, up);
      if (seq !== loadSeq.current) return;
      setModel(m);
      setCamera((c) => (c.dof.focusPoint ? { ...c, dof: { ...c.dof, focusPoint: null, focusDistanceM: null } } : c));
      setNotes([`Turned the model: ${UP_AXIS_LABELS[up]}.`, ...(up === 'auto' && m.normalize.upAxisUsed === '+Y' ? [AUTO_Y_UP_NOTE] : [])]);
    } catch (e) {
      setError(`Couldn't turn the model: ${e instanceof Error ? e.message : String(e)}`);
    } finally {
      if (seq === loadSeq.current) setLoading(false);
    }
  }, []);

  // Overrides.
  const onOverride = useCallback((part: PartInfo, choice: MaterialChoice | null) => {
    setOverrides((o) => {
      const parts = { ...o.parts };
      if (choice) parts[part.key] = choice;
      else delete parts[part.key];
      return { ...o, parts };
    });
  }, []);
  const onColorOverride = useCallback((color: string, choice: MaterialChoice) => {
    setOverrides((o) => {
      // The color rule covers every part of this color; drop part overrides it would duplicate.
      const parts = { ...o.parts };
      for (const p of model?.parts ?? []) {
        if (p.primitives.some((pr) => rgbHex(pr.partColor) === color)) delete parts[p.key];
      }
      return { parts, colors: { ...o.colors, [color]: choice } };
    });
  }, [model]);

  // Camera.
  // A press that moves less than a few pixels is a click: with depth of field on, it focuses on
  // the point of the model under the pointer. Anything longer orbits.
  const dragFrom = useRef<{ x: number; y: number; cam: CameraParams; moved: boolean } | null>(null);
  const onPointerDown = (e: PointerEvent): void => {
    (e.currentTarget as HTMLElement).setPointerCapture(e.pointerId);
    dragFrom.current = { x: e.clientX, y: e.clientY, cam: camera, moved: false };
  };
  const onPointerMove = (e: PointerEvent): void => {
    const d = dragFrom.current;
    if (!d) return;
    if (!d.moved && isClick(e.clientX - d.x, e.clientY - d.y)) return;
    d.moved = true;
    orbiting.current = true;
    const next = orbit(d.cam, e.clientX - d.x, e.clientY - d.y);
    setCamera({ ...camera, ...next, view: 'custom' });
  };
  const onPointerUp = (e: PointerEvent): void => {
    const d = dragFrom.current;
    dragFrom.current = null;
    orbiting.current = false;
    if (d && !d.moved) {
      if (camera.dof.enabled) focusAt(e);
      return;
    }
    boothRef.current?.setCamera(camera, true);
  };
  const focusAt = (e: PointerEvent): void => {
    const canvas = e.currentTarget as HTMLCanvasElement;
    const rect = canvas.getBoundingClientRect();
    const [nx, ny] = pointerToNdc(e.clientX - rect.left, e.clientY - rect.top, rect.width, rect.height);
    const point = boothRef.current?.pickFocusPoint(nx, ny) ?? null;
    if (!point) {
      setFocusNote('That spot misses the model. Click on a part to focus there.');
      return;
    }
    setFocusNote(null);
    setCamera({ ...camera, dof: { ...camera.dof, focusPoint: point, focusDistanceM: null } });
  };
  const focusM = status?.focusDistanceM ?? null;
  // Keyboard alternative to dragging: arrows orbit (15° a press), + and - zoom the margin.
  const onCanvasKey = (e: KeyboardEvent): void => {
    const step = 50; // pixels of drag; orbit() turns 0.3° per pixel
    const turn: Record<string, [number, number]> = { ArrowLeft: [-step, 0], ArrowRight: [step, 0], ArrowUp: [0, -step], ArrowDown: [0, step] };
    const t = turn[e.key];
    if (t) {
      e.preventDefault();
      setCamera({ ...camera, ...orbit(camera, t[0], t[1]), view: 'custom' });
    } else if (e.key === '+' || e.key === '=' || e.key === '-' || e.key === '_') {
      e.preventDefault();
      const d = e.key === '-' || e.key === '_' ? 0.1 : -0.1;
      setCamera({ ...camera, margin: Math.max(-0.5, Math.min(3, camera.margin + d)) });
    }
  };

  // Rendering.
  const q = qualityPreset(out.quality);
  const rendering = status?.rendering ?? false;
  // Time estimates (render/progress.ts): before a render, from the preview's measured speed; during
  // one, from the recent speed, blended with that estimate at first. The bar never moves backward.
  const rendererForEstimate = status?.renderer ?? rendererKind ?? 'webgpu';
  const estimateFor = (samples: number): number | null =>
    status ? estimateRenderSeconds(samples, status.previewPixelRate, status.outputPixels, rendererForEstimate) : null;
  const prog = status
    ? progress({
        samples: status.samples,
        target: status.target,
        elapsedMs: status.elapsedMs,
        firstSampleMs: status.firstSampleMs,
        recentRate: rendering ? rateWindow.current.rate() : null,
        priorRate: rendering ? predictedRate(status.previewPixelRate, status.outputPixels, rendererForEstimate) : null,
      })
    : null;
  const barFraction = rendering && prog ? Math.max(prog.fraction, barFloor.current) : (prog?.fraction ?? 0);
  if (rendering) barFloor.current = prog?.done ? 0 : barFraction;
  // For the live region: changes only when a render starts, finishes or stops, never per sample.
  const renderAnnouncement = rendering ? (prog?.done ? `Render done at ${prog.target} samples. Save PNG is ready.` : 'Rendering.') : '';
  const startRender = (): void => boothRef.current?.startRender(q.samples);
  const stopRender = (): void => boothRef.current?.stopRender();
  const savePng = (): void => {
    const b = boothRef.current;
    if (!b || !model) return;
    const envInfo = b.environmentInfo();
    const hdri = envInfo?.kind ?? 'fallback';
    const encoding = envInfo?.encoding ?? 'fallback';
    b.requestSave((blob, samples, info) => {
      if (!blob) {
        setError('The browser could not encode the PNG.');
        return;
      }
      const meta = provenance({
        boothVersion: BOOTH_VERSION,
        output: { ...out, width: outPreset.width, height: outPreset.height },
        samples,
        targetSamples: q.samples,
        camera: { ...camera, dof: { ...camera.dof, focusDistanceM: info.focusDistanceM ?? camera.dof.focusDistanceM } },
        environment: { ...env, hdri, encoding },
        render: info,
        parts: model.parts,
        overrides,
        normalizer: `${model.normalize.provisional ? 'provisional (pre-S1)' : 'GLB.md'}${model.normalize.upAxis === 'auto' ? (model.normalize.upAxisUsed === '+Y' ? ', up axis auto (+Y)' : '') : `, up axis ${model.normalize.upAxis}`}`,
      });
      void stampPng(blob, meta).then((png) => download(png, `render-${out.id}-${stamp()}.png`));
    });
  };
  const saveSetup = (): void => {
    // Record the focus distance the booth resolved, for reference (the render queue uses focusPoint).
    const cam = { ...camera, dof: { ...camera.dof, focusDistanceM: boothRef.current?.focusDistance() ?? camera.dof.focusDistanceM } };
    const text = serialize({ overrides, camera: cam, environment: env, output: out, model: { upAxis } }, BOOTH_VERSION);
    download(new Blob([text], { type: 'application/json' }), setupFileName(glbName, stamp()));
  };

  // A new environment preset keeps a transparent background (a choice for slides) and the ground
  // shadow toggle; otherwise it takes the preset's own background (studio_white: white). The
  // sweep's shadow catcher comes from the preset.
  const envPresetFor = (id: string): EnvironmentState => {
    const d = defaultEnvironment(id);
    return { ...d, background: env.background === 'transparent' ? 'transparent' : d.background, groundShadow: env.groundShadow };
  };
  // Transparent and white both render with no environment behind the model.
  const transparent = isClearBackground(env.background);
  const white = env.background === 'white';

  return (
    <div
      class={`app${dragging ? ' dragging' : ''}`}
      onDragOver={(e) => {
        e.preventDefault();
        setDragging(true);
      }}
      onDragLeave={() => setDragging(false)}
      onDrop={(e) => {
        e.preventDefault();
        setDragging(false);
        void loadFiles(e.dataTransfer?.files ?? null);
      }}
    >
      <header>
        <h1>Render Booth</h1>
        <label class="button">
          Open GLB or setup…
          <input
            ref={fileRef}
            type="file"
            class="visually-hidden"
            data-testid="file-input"
            accept=".glb,.gltf,model/gltf-binary,.json"
            multiple
            onChange={(e) => {
              void loadFiles(e.currentTarget.files);
              e.currentTarget.value = '';
            }}
          />
        </label>
        <button type="button" onClick={saveSetup} disabled={!model} title="Saves your materials, camera, lighting and scene as a .renderbooth.json named after your GLB. Turn it in with the GLB.">
          Save setup
        </button>
        <span class="muted">v{BOOTH_VERSION} · nothing leaves this computer</span>
      </header>

      <main>
        {/* Live regions stay in the DOM so screen readers hear what is added to them. */}
        <div role="alert">
          {webglError && <p class="error">{webglError}</p>}
          {error && <p class="error" data-testid="error">{error}</p>}
        </div>
        <div role="status">
          {loading && <p class="note">Loading…</p>}
          {preparing && (
            <p class="note" data-testid="preparing">
              Preparing model…{buildProgress !== null && buildProgress < 1 ? ` ${Math.round(buildProgress * 100)}%` : ''}
            </p>
          )}
          {notes.map((n) => (
            <p class="note" key={n}>
              {n}
            </p>
          ))}
        </div>
        <div class="workspace">
          <section class="viewport" aria-label="Preview">
            {/* Before the canvas so it comes first in the Tab order; it is drawn on top. */}
            {!model && (
              <div class="drop-hint">
                <p>Drop a GLB exported from Onshape here</p>
                <button type="button" onClick={() => fileRef.current?.click()}>
                  Choose a file…
                </button>
              </div>
            )}
            <canvas
              key={canvasKey}
              ref={canvasRef}
              data-testid="canvas"
              tabIndex={0}
              role="img"
              aria-label="Render preview. Drag or use the arrow keys to orbit; plus and minus zoom."
              onKeyDown={onCanvasKey}
              class={`${white ? 'white-bg' : transparent ? 'checker' : ''}${camera.dof.enabled ? ' focus-pick' : ''}`}
              onPointerDown={onPointerDown}
              onPointerMove={onPointerMove}
              onPointerUp={onPointerUp}
              onWheel={(e) => {
                e.preventDefault();
                setCamera({ ...camera, margin: Math.max(-0.5, Math.min(3, camera.margin + e.deltaY * 0.001)) });
              }}
            />
            <div class="progress" data-testid="progress">
              <progress max={1} value={barFraction} aria-label="Render progress" data-testid="render-progress" />
              <span data-testid="samples" data-samples={Math.floor(status?.samples ?? 0)} data-preview-rate={status?.previewRate?.toFixed(2)} data-first-sample-ms={status?.firstSampleMs?.toFixed(0)}>
                {Math.floor(prog?.samples ?? 0)} / {prog?.target ?? 0} samples
              </span>
              <span class="muted">{rendering ? (prog?.done ? 'done' : formatSeconds(prog?.secondsLeft ?? null)) : 'preview'}</span>
              <span role="status" class="visually-hidden" data-testid="render-announcement">
                {renderAnnouncement}
              </span>
              {rendererKind && (
                <span class="muted" data-testid="renderer" data-renderer={rendererKind} title={rendererNote ?? undefined}>
                  {RENDERER_LABEL[rendererKind]}
                </span>
              )}
            </div>
          </section>

          <aside>
            {model && (
              // data-size: width, depth, height in mm (presets frame), for the e2e up-axis checks.
              <p data-testid="model-stats" data-size={model.box.max.map((v, i) => Math.round((v - model.box.min[i]!) * 1000)).join(',')}>
                {model.parts.length} parts · {model.triangles.toLocaleString()} triangles
              </p>
            )}

            <fieldset>
              <legend>Model</legend>
              <label>
                Up axis
                <select
                  data-testid="up-axis"
                  aria-describedby="up-axis-help"
                  value={upAxis}
                  onChange={(e) => {
                    const v = e.currentTarget.value;
                    if (isUpAxis(v)) void changeUpAxis(v);
                  }}
                >
                  {UP_AXES.map((a) => (
                    <option key={a} value={a}>
                      {UP_AXIS_LABELS[a]}
                    </option>
                  ))}
                </select>
              </label>
              <p class="muted small" id="up-axis-help">
                Model lying flat or on its side? Pick the axis that should point up. If you exported with “Export models oriented Y axis up” off, try Z up.
              </p>
            </fieldset>

            <fieldset>
              <legend>Render</legend>
              <label>
                Output
                <select value={out.id} onChange={(e) => setOut({ ...out, id: e.currentTarget.value })}>
                  {OUTPUTS.map((o) => (
                    <option key={o.id} value={o.id}>
                      {o.label} ({o.width}×{o.height})
                    </option>
                  ))}
                </select>
              </label>
              <div class="buttons" role="group" aria-label="Quality">
                {QUALITIES.map((x) => (
                  <button key={x.id} type="button" aria-pressed={x.id === out.quality} onClick={() => setOut({ ...out, quality: x.id })}>
                    {x.label} {x.samples}
                    {estimateFor(x.samples) !== null && (
                      <span class="estimate" data-testid={`estimate-${x.id}`}>
                        {' '}
                        · {formatEstimate(estimateFor(x.samples))}
                      </span>
                    )}
                  </button>
                ))}
              </div>
              <div class="buttons">
                {rendering ? (
                  <button type="button" onClick={stopRender}>
                    Stop
                  </button>
                ) : (
                  <button type="button" class="primary" onClick={startRender} disabled={!model || status?.failed}>
                    Render
                  </button>
                )}
                <button type="button" onClick={savePng} disabled={!model || !rendering || status?.failed}>
                  Save PNG
                </button>
              </div>
              <details class="handoff" data-testid="handoff">
                <summary>Turning it in: how your final render is made</summary>
                <ol class="small">
                  <li>
                    Click <strong>Save setup</strong>. It saves <code>{glbName ? setupFileName(glbName, '') : 'Lastname-Project.renderbooth.json'}</code>, named after your GLB, with your materials, camera, lighting and scene.
                  </li>
                  <li>
                    Turn in <strong>both</strong> files: the <code>.glb</code> and the <code>.renderbooth.json</code>. Don't rename either one: matching names are how the render queue pairs them.
                  </li>
                  <li>
                    Your teacher's render queue renders them in Blender with the same settings, for a sharper, more realistic final still, a contact sheet and a turntable video. The PNG you save here is your own preview.
                  </li>
                </ol>
              </details>
            </fieldset>

            <fieldset>
              <legend>Camera</legend>
              <div class="buttons" role="group" aria-label="View">
                {VIEWS.map((v) => (
                  <button key={v.id} type="button" aria-pressed={v.id === camera.view} onClick={() => setCamera(defaultCamera(v.id))}>
                    {v.label}
                  </button>
                ))}
              </div>
              <label>
                Focal length {camera.focalLengthMm} mm
                <input type="range" min={18} max={200} step={1} aria-valuetext={`${camera.focalLengthMm} mm`} value={camera.focalLengthMm} onInput={(e) => setCamera({ ...camera, focalLengthMm: Number(e.currentTarget.value) })} />
              </label>
              <label>
                Margin {Math.round(camera.margin * 100)}%
                <input type="range" min={-50} max={100} step={1} aria-valuetext={`${Math.round(camera.margin * 100)}%`} value={Math.round(camera.margin * 100)} onInput={(e) => setCamera({ ...camera, margin: Number(e.currentTarget.value) / 100 })} />
              </label>
              <label class="check">
                <input
                  type="checkbox"
                  data-testid="dof"
                  checked={camera.dof.enabled}
                  onChange={(e) => setCamera({ ...camera, dof: { ...camera.dof, enabled: e.currentTarget.checked } })}
                />
                Depth of field
              </label>
              {camera.dof.enabled && (
                <>
                  <label>
                    Aperture
                    <select
                      data-testid="fstop"
                      value={String(camera.dof.fStop)}
                      onChange={(e) => setCamera({ ...camera, dof: { ...camera.dof, fStop: Number(e.currentTarget.value) } })}
                    >
                      {F_STOPS.map((f) => (
                        <option key={f} value={String(f)}>
                          f/{f}
                        </option>
                      ))}
                    </select>
                  </label>
                  <p class="note small" data-testid="focus-note">
                    Focus starts on the model center. Optionally, click the model to focus on another spot. Lower f-numbers blur more.
                    {focusM !== null && (
                      <>
                        {' '}
                        Focus {focusM.toFixed(3)} m, sharp zone about {formatDepth(depthOfFieldM(camera.focalLengthMm, camera.dof.fStop, focusM))}
                        {camera.dof.focusPoint ? '' : ' (model center)'}.
                      </>
                    )}
                  </p>
                  <div role="status">{focusNote && <p class="note small">{focusNote}</p>}</div>
                  {camera.dof.focusPoint && (
                    <button type="button" onClick={() => setCamera({ ...camera, dof: { ...camera.dof, focusPoint: null, focusDistanceM: null } })}>
                      Focus on the model center
                    </button>
                  )}
                </>
              )}
              <p class="muted">Drag the image to orbit, or select it and use the arrow keys.</p>
            </fieldset>

            <fieldset>
              <legend>Scene</legend>
              <label>
                Environment
                <select data-testid="environment" value={env.id} onChange={(e) => setEnv(envPresetFor(e.currentTarget.value))}>
                  {ENVIRONMENTS.map((x) => (
                    <option key={x.id} value={x.id}>
                      {x.label}
                      {hdriAvailable(x.hdri) ? '' : ' (neutral)'}
                    </option>
                  ))}
                </select>
              </label>
              {envNote && <p class="note small">{envNote}</p>}
              <p class="muted small" data-testid="env-encoding" data-encoding={envEncoding}>
                {envEncoding === 'ultrahdr' ? 'Ultra HDR environment' : envEncoding === 'hdr' ? 'Radiance HDR environment' : 'Neutral environment'}
              </p>
              <label>
                Background
                <select
                  data-testid="background"
                  value={env.background}
                  onChange={(e) =>
                    setEnv(
                      // Each mode keeps its own shadow setting (shadowCatcher for the sweep,
                      // groundShadow for transparent), so switching back and forth loses nothing.
                      { ...env, background: e.currentTarget.value === 'transparent' ? 'transparent' : e.currentTarget.value === 'white' ? 'white' : 'sweep' },
                    )
                  }
                >
                  <option value="white">White, like Onshape</option>
                  <option value="sweep">Sweep or environment</option>
                  <option value="transparent">Transparent (PNG)</option>
                </select>
              </label>
              {white && (
                <p class="note small" data-testid="white-note">
                  The saved PNG puts your model on pure white, like Onshape, with a soft shadow.
                  {env.groundShadow ? ' The preview shows the gray floor that catches the shadow; the PNG keeps only the shadow.' : ' No ground: the model floats, with no shadow.'}
                </p>
              )}
              {transparent && !white && (
                <p class="note small" data-testid="transparent-note">
                  The saved PNG has a see-through background, for slides and posters. The environment still lights the model.
                  {env.groundShadow
                    ? ' The preview shows the ground; the PNG keeps only its shadow, as see-through black.'
                    : ' No ground: the model floats, with no shadow.'}
                </p>
              )}
              <label class="check">
                <input
                  type="checkbox"
                  checked={env.backdrop.enabled}
                  disabled={transparent}
                  onChange={(e) => setEnv({ ...env, backdrop: { ...env.backdrop, enabled: e.currentTarget.checked } })}
                />
                Backdrop sweep
              </label>
              <label>
                Sweep or ground color
                <input
                  type="color"
                  value={rgbHex(env.backdrop.rgb)}
                  disabled={transparent || (!env.backdrop.enabled && !env.shadowCatcher)}
                  onInput={(e) => {
                    const rgb = hexRgb(e.currentTarget.value);
                    if (rgb) setEnv({ ...env, backdrop: { ...env.backdrop, rgb } });
                  }}
                />
              </label>
              <label class="check" title={env.backdrop.enabled && !transparent ? 'The sweep already catches shadows' : ''}>
                <input
                  type="checkbox"
                  data-testid="shadow-catcher"
                  checked={transparent ? env.groundShadow : env.shadowCatcher}
                  disabled={env.backdrop.enabled && !transparent}
                  onChange={(e) =>
                    setEnv(transparent ? { ...env, groundShadow: e.currentTarget.checked } : { ...env, shadowCatcher: e.currentTarget.checked })
                  }
                />
                {transparent ? 'Keep the ground shadow' : 'Shadow catcher'}
              </label>
            </fieldset>

            <fieldset data-testid="lighting">
              <legend>Lighting</legend>
              <label>
                Fill light {formatEv(env.intensityEv)}
                <input
                  type="range"
                  data-testid="env-light"
                  min={LIGHTING.intensityEv.min}
                  max={LIGHTING.intensityEv.max}
                  step={LIGHTING.intensityEv.step ?? 0.25}
                  aria-valuetext={`${formatEv(env.intensityEv)}`}
                  value={env.intensityEv}
                  onInput={(e) => setEnv({ ...env, intensityEv: Number(e.currentTarget.value) })}
                />
              </label>
              <label>
                Turn environment {env.rotationDeg}°
                <input type="range" min={0} max={359} step={1} aria-valuetext={`${env.rotationDeg} degrees`} value={env.rotationDeg} onInput={(e) => setEnv({ ...env, rotationDeg: Number(e.currentTarget.value) })} />
              </label>
              <label class="check">
                <input type="checkbox" data-testid="key-light" checked={env.keyLight.enabled} onChange={(e) => setEnv({ ...env, keyLight: { ...env.keyLight, enabled: e.currentTarget.checked } })} />
                Key light
              </label>
              <label>
                Key strength {env.keyLight.strength.toFixed(2).replace(/\.?0+$/, '')}
                <input
                  type="range"
                  data-testid="key-strength"
                  min={LIGHTING.keyLight.strength.min}
                  max={LIGHTING.keyLight.strength.max}
                  step={LIGHTING.keyLight.strength.step ?? 0.25}
                  disabled={!env.keyLight.enabled}
                  value={env.keyLight.strength}
                  onInput={(e) => setEnv({ ...env, keyLight: { ...env.keyLight, strength: Number(e.currentTarget.value) } })}
                />
              </label>
              <label>
                Key direction {env.keyLight.azimuthDeg}° (from {keyLightSide(env.keyLight.azimuthDeg)})
                <input
                  type="range"
                  data-testid="key-direction"
                  min={0}
                  max={359}
                  step={1}
                  disabled={!env.keyLight.enabled}
                  aria-valuetext={`${env.keyLight.azimuthDeg} degrees, from ${keyLightSide(env.keyLight.azimuthDeg)}`}
                  value={env.keyLight.azimuthDeg}
                  onInput={(e) => setEnv({ ...env, keyLight: { ...env.keyLight, azimuthDeg: Number(e.currentTarget.value) } })}
                />
              </label>
              <label>
                Key height {env.keyLight.elevationDeg}°
                <input
                  type="range"
                  data-testid="key-height"
                  min={LIGHTING.keyLight.elevationDeg.min}
                  max={LIGHTING.keyLight.elevationDeg.max}
                  step={1}
                  disabled={!env.keyLight.enabled}
                  aria-valuetext={`${env.keyLight.elevationDeg} degrees above the floor`}
                  value={env.keyLight.elevationDeg}
                  onInput={(e) => setEnv({ ...env, keyLight: { ...env.keyLight, elevationDeg: Number(e.currentTarget.value) } })}
                />
              </label>
              <p class="muted small">Fill light is the soft light from all around. Looks washed out? Turn the fill light down and the key light up: the key light shades each side of the model differently.</p>
            </fieldset>
          </aside>
        </div>

        {model && (
          <section class="part-section" aria-labelledby="parts-heading">
            <h2 id="parts-heading">Parts and materials</h2>
            <PartList parts={model.parts} overrides={overrides} onOverride={onOverride} onColorOverride={onColorOverride} />
          </section>
        )}
      </main>
    </div>
  );
}

/** Stops, signed, in quarters: "0", "+0.5", "−1.25". */
function formatEv(ev: number): string {
  if (ev === 0) return '0 stops';
  const s = `${Math.abs(ev)}`;
  return `${ev > 0 ? '+' : '−'}${s} ${Math.abs(ev) === 1 ? 'stop' : 'stops'}`;
}

function formatDepth(m: number): string {
  if (!Number.isFinite(m)) return 'to infinity';
  return m < 1 ? `${Math.round(m * 1000)} mm` : `${m.toFixed(1)} m`;
}
