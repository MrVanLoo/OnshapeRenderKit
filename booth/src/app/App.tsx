import type { JSX } from 'preact';
import { useCallback, useEffect, useMemo, useRef, useState } from 'preact/hooks';
import type { CameraParams } from '../framing/framing';
import { orbit } from '../framing/framing';
import { hexRgb, rgbHex, type MaterialChoice } from '../materials/library';
import { DEFAULT_FLAGS, materialSpec, type MaterialFlags, type MaterialSpec } from '../materials/physical';
import { loadGlb, type LoadedModel } from '../model/load';
import { TRIANGLE_WARNING, effectiveChoice, type Overrides, type PartInfo } from '../model/parts';
import { ENVIRONMENTS, OUTPUTS, QUALITIES, VIEWS, output as outputPreset, quality as qualityPreset } from '../presets/presets';
import { Booth, type BoothStatus } from '../render/booth';
import { formatSeconds, progress } from '../render/progress';
import { hdriAvailable } from '../scene/environment';
import { defaultCamera, defaultEnvironment, defaultSceneState, parse, reapplyReport, serialize, type CameraState, type EnvironmentState, type OutputState } from '../setup/renderbooth';
import { PartList } from './PartList';
import { provenance, stampPng } from './provenance';

const BOOTH_VERSION = __BOOTH_VERSION__;

function flagsFromUrl(): MaterialFlags {
  const q = new URLSearchParams(location.search);
  return { ...DEFAULT_FLAGS, anisotropy: q.get('anisotropy') === '1' };
}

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
  const boothRef = useRef<Booth | null>(null);
  const flags = useMemo(flagsFromUrl, []);

  const [model, setModel] = useState<LoadedModel | null>(null);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [notes, setNotes] = useState<string[]>([]);
  const [overrides, setOverrides] = useState<Overrides>({ parts: {}, colors: {} });
  const [camera, setCamera] = useState<CameraState>(defaultCamera());
  const [env, setEnv] = useState<EnvironmentState>(defaultEnvironment());
  const [out, setOut] = useState<OutputState>(defaultSceneState().output);
  const [envNote, setEnvNote] = useState<string | null>(null);
  const [status, setStatus] = useState<BoothStatus | null>(null);
  const [dragging, setDragging] = useState(false);
  const [webglError, setWebglError] = useState<string | null>(null);
  const orbiting = useRef(false);
  const [preparing, setPreparing] = useState(false);

  // Renderer lifetime.
  useEffect(() => {
    const canvas = canvasRef.current;
    if (!canvas) return;
    try {
      boothRef.current = new Booth(canvas, setPreparing);
    } catch (e) {
      setWebglError(`This browser couldn't start WebGL 2 (${String(e)}).`);
      return;
    }
    const t = setInterval(() => {
      const b = boothRef.current;
      if (b) setStatus(b.status());
    }, 250);
    return () => {
      clearInterval(t);
      boothRef.current?.dispose();
      boothRef.current = null;
    };
  }, []);

  const outPreset = outputPreset(out.id);
  useEffect(() => boothRef.current?.setOutputSize(outPreset.width, outPreset.height), [outPreset.width, outPreset.height]);
  useEffect(() => {
    const info = boothRef.current?.setEnvironment(env);
    setEnvNote(info?.note ?? null);
  }, [env]);
  useEffect(() => boothRef.current?.setModel(model), [model]);
  useEffect(() => {
    if (model) boothRef.current?.setMaterials(specsFor(model, overrides, flags));
  }, [model, overrides, flags]);
  useEffect(() => boothRef.current?.setCamera(camera, !orbiting.current), [camera]);

  // Loading.
  const loadFiles = useCallback(async (files: FileList | File[] | null) => {
    if (!files) return;
    const list = [...files];
    const glb = list.find((f) => /\.(glb|gltf)$/i.test(f.name) || f.type === 'model/gltf-binary');
    const setup = list.find((f) => /\.renderbooth\.json$|\.json$/i.test(f.name));
    setError(null);
    const msgs: string[] = [];
    let nextOverrides = overrides;
    if (setup) {
      try {
        const r = parse(await setup.text());
        nextOverrides = r.state.overrides;
        setOverrides(r.state.overrides);
        setCamera(r.state.camera);
        setEnv(r.state.environment);
        setOut(r.state.output);
        msgs.push(`Loaded setup ${setup.name}.`, ...r.warnings);
      } catch (e) {
        setError(e instanceof Error ? e.message : String(e));
        return;
      }
    }
    if (glb) {
      setLoading(true);
      try {
        const m = await loadGlb(new Uint8Array(await glb.arrayBuffer()));
        setModel(m);
        if (m.triangles > TRIANGLE_WARNING) {
          msgs.push(
            `This model has ${m.triangles.toLocaleString()} triangles, more than ${TRIANGLE_WARNING.toLocaleString()}. Rendering will be slow. Re-export the GLB from Onshape at Coarse or Medium resolution.`,
          );
        }
        if (m.normalize.provisional) msgs.push('Using provisional GLB rules (Y up, meters) until spike S1 writes shared/glb/GLB.md.');
        const rep = reapplyReport(m.parts, nextOverrides);
        if (rep.matched.length + rep.matchedColors.length > 0) msgs.push(`Reapplied ${rep.matched.length} part and ${rep.matchedColors.length} color overrides.`);
        if (rep.unmatched.length > 0) msgs.push(`No part matches ${rep.unmatched.length} saved override(s): ${rep.unmatched.join(', ')}.`);
      } catch (e) {
        setError(`Couldn't read ${glb.name}: ${e instanceof Error ? e.message : String(e)}`);
      } finally {
        setLoading(false);
      }
    } else if (!setup) {
      setError('Drop a .glb file exported from Onshape, or a .renderbooth.json setup file.');
    }
    setNotes(msgs);
  }, [overrides]);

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
  const dragFrom = useRef<{ x: number; y: number; cam: CameraParams } | null>(null);
  const onPointerDown = (e: PointerEvent): void => {
    (e.currentTarget as HTMLElement).setPointerCapture(e.pointerId);
    dragFrom.current = { x: e.clientX, y: e.clientY, cam: camera };
    orbiting.current = true;
  };
  const onPointerMove = (e: PointerEvent): void => {
    const d = dragFrom.current;
    if (!d) return;
    const next = orbit(d.cam, e.clientX - d.x, e.clientY - d.y);
    setCamera({ ...camera, ...next, view: 'custom' });
  };
  const onPointerUp = (): void => {
    dragFrom.current = null;
    orbiting.current = false;
    boothRef.current?.setCamera(camera, true);
  };

  // Rendering.
  const q = qualityPreset(out.quality);
  const rendering = status?.rendering ?? false;
  const prog = status ? progress(status.samples, status.target, status.elapsedMs) : null;
  const startRender = (): void => boothRef.current?.startRender(q.samples);
  const stopRender = (): void => boothRef.current?.stopRender();
  const savePng = (): void => {
    const b = boothRef.current;
    if (!b || !model) return;
    const hdri = b.environmentInfo()?.kind ?? 'fallback';
    b.requestSave((blob, samples) => {
      if (!blob) {
        setError('The browser could not encode the PNG.');
        return;
      }
      const meta = provenance({
        boothVersion: BOOTH_VERSION,
        output: { ...out, width: outPreset.width, height: outPreset.height },
        samples,
        targetSamples: q.samples,
        camera,
        environment: { ...env, hdri },
        parts: model.parts,
        overrides,
        normalizer: model.normalize.provisional ? 'provisional (pre-S1)' : 'GLB.md',
      });
      void stampPng(blob, meta).then((png) => download(png, `render-${out.id}-${stamp()}.png`));
    });
  };
  const saveSetup = (): void => {
    const text = serialize({ overrides, camera, environment: env, output: out }, BOOTH_VERSION);
    download(new Blob([text], { type: 'application/json' }), `setup-${stamp()}.renderbooth.json`);
  };

  const envPresetFor = (id: string): EnvironmentState => defaultEnvironment(id);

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
            type="file"
            data-testid="file-input"
            accept=".glb,.gltf,model/gltf-binary,.json"
            multiple
            onChange={(e) => {
              void loadFiles(e.currentTarget.files);
              e.currentTarget.value = '';
            }}
          />
        </label>
        <button type="button" onClick={saveSetup} disabled={!model}>
          Save setup
        </button>
        <span class="muted">v{BOOTH_VERSION} · nothing leaves this computer</span>
      </header>

      {webglError && <p class="error">{webglError}</p>}
      {error && <p class="error" data-testid="error">{error}</p>}
      {loading && <p class="note">Loading…</p>}
      {preparing && (
        <p class="note" data-testid="preparing">
          Preparing model…
        </p>
      )}
      {notes.map((n) => (
        <p class="note" key={n}>
          {n}
        </p>
      ))}

      <main>
        <section class="viewport">
          <canvas
            ref={canvasRef}
            data-testid="canvas"
            onPointerDown={onPointerDown}
            onPointerMove={onPointerMove}
            onPointerUp={onPointerUp}
            onWheel={(e) => {
              e.preventDefault();
              setCamera({ ...camera, margin: Math.max(-0.5, Math.min(3, camera.margin + e.deltaY * 0.001)) });
            }}
          />
          {!model && <div class="drop-hint">Drop a GLB exported from Onshape here</div>}
          <div class="progress" data-testid="progress">
            <progress max={1} value={prog?.fraction ?? 0} />
            <span data-testid="samples" data-samples={Math.floor(status?.samples ?? 0)}>
              {Math.floor(prog?.samples ?? 0)} / {prog?.target ?? 0} samples
            </span>
            <span class="muted">{rendering ? (prog?.done ? 'done' : formatSeconds(prog?.secondsLeft ?? null)) : 'preview'}</span>
          </div>
        </section>

        <aside>
          {model && (
            <p data-testid="model-stats">
              {model.parts.length} parts · {model.triangles.toLocaleString()} triangles
            </p>
          )}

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
            <div class="buttons">
              {QUALITIES.map((x) => (
                <button key={x.id} type="button" aria-pressed={x.id === out.quality} onClick={() => setOut({ ...out, quality: x.id })}>
                  {x.label} {x.samples}
                </button>
              ))}
            </div>
            <div class="buttons">
              {rendering ? (
                <button type="button" onClick={stopRender}>
                  Stop
                </button>
              ) : (
                <button type="button" class="primary" onClick={startRender} disabled={!model}>
                  Render
                </button>
              )}
              <button type="button" onClick={savePng} disabled={!model || !rendering}>
                Save PNG
              </button>
            </div>
          </fieldset>

          <fieldset>
            <legend>Camera</legend>
            <div class="buttons">
              {VIEWS.map((v) => (
                <button key={v.id} type="button" aria-pressed={v.id === camera.view} onClick={() => setCamera(defaultCamera(v.id))}>
                  {v.label}
                </button>
              ))}
            </div>
            <label>
              Focal length {camera.focalLengthMm} mm
              <input type="range" min={18} max={200} step={1} value={camera.focalLengthMm} onInput={(e) => setCamera({ ...camera, focalLengthMm: Number(e.currentTarget.value) })} />
            </label>
            <label>
              Margin {Math.round(camera.margin * 100)}%
              <input type="range" min={-50} max={100} step={1} value={Math.round(camera.margin * 100)} onInput={(e) => setCamera({ ...camera, margin: Number(e.currentTarget.value) / 100 })} />
            </label>
            <p class="muted">Drag the image to orbit.</p>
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
            <label>
              Rotate environment {env.rotationDeg}°
              <input type="range" min={0} max={359} step={1} value={env.rotationDeg} onInput={(e) => setEnv({ ...env, rotationDeg: Number(e.currentTarget.value) })} />
            </label>
            <label class="check">
              <input type="checkbox" checked={env.backdrop.enabled} onChange={(e) => setEnv({ ...env, backdrop: { ...env.backdrop, enabled: e.currentTarget.checked } })} />
              Backdrop sweep
            </label>
            <label>
              Sweep or ground color
              <input
                type="color"
                value={rgbHex(env.backdrop.rgb)}
                disabled={!env.backdrop.enabled && !env.shadowCatcher}
                onInput={(e) => {
                  const rgb = hexRgb(e.currentTarget.value);
                  if (rgb) setEnv({ ...env, backdrop: { ...env.backdrop, rgb } });
                }}
              />
            </label>
            <label class="check" title={env.backdrop.enabled ? 'The sweep already catches shadows' : ''}>
              <input type="checkbox" checked={env.shadowCatcher} disabled={env.backdrop.enabled} onChange={(e) => setEnv({ ...env, shadowCatcher: e.currentTarget.checked })} />
              Shadow catcher
            </label>
          </fieldset>
        </aside>
      </main>

      {model && (
        <section class="part-section">
          <h2>Parts and materials</h2>
          <PartList parts={model.parts} overrides={overrides} onOverride={onOverride} onColorOverride={onColorOverride} />
        </section>
      )}
    </div>
  );
}
