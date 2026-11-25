# Spike S9 harness: Blender 5.2 LTS on the M5

Measures what `docs/plan.md` asks of S9 and writes [`docs/spikes/S9.md`](../../docs/spikes/S9.md).
It drives Blender through the queue's own code (`renderq.scene.build_blender_job`,
`renderq.blender.run_blender`, `render-queue/blender/render_job.py`), so the numbers are the queue's.
No Onshape API calls.

## Run sheet

1. Plug in the M5, turn Low Power Mode off, quit other apps, and make sure no other Blender is running.
2. Smoke test (about 2 minutes): `uv run --project render-queue python spikes/s9/run_s9.py --quick`
3. Full run (about 35 to 45 minutes on the synthetic robot; the sustained loop alone is 20 minutes):

   ```bash
   uv run --project render-queue python spikes/s9/run_s9.py --write-docs
   ```

4. Once RK-05 exists, rerun on it: `... run_s9.py --glb path/to/RK-05.glb --write-docs`.
5. Review the proposals in `docs/spikes/S9.md`, then change `EstimateConfig` and the `turntable`
   entry in `shared/presets/outputs.json` in their own PR.

## Steps

| Step | What it renders |
| --- | --- |
| `hero` | Import, join per part, scene build, then the hero at 1920×1080, Good (256 samples), denoised |
| `quality_draft`, `quality_final` | The same hero at 64 and 1024 samples |
| `turntable` | 10 frames at the `turntable` preset (1280×720, 64 samples, denoise, persistent data) |
| `lights_baseline`, `lights` | Hero in `studio_night`, without and with the 20 smallest parts overridden to Light |
| `sustained` | After a 180 s cooldown, the hero back to back for 20 minutes in one Blender process |

Each step is a fresh Blender process. Pick steps with `--steps hero,turntable`; change lengths with
`--minutes` and `--cooldown`. `--quick` uses a 60-part model, tiny sizes, few samples, and 1 minute.

## Files

- `robotgen.py`: the synthetic FTC-robot GLB (default 350 parts, about 1M triangles, per-face meshes,
  palette colors, 3 Light parts), cached in `<RENDERKIT_HOME>/cache/s9/`. Never commit it.
- `run_s9.py`: the harness. Results go to `<RENDERKIT_HOME>/spikes/s9-results-<mode>-<time>.json`
  (`~/Library/Application Support/RenderKit/` by default). `--keep-renders` keeps the PNGs and Blender
  logs; `--report-only <json> --write-docs` rebuilds the doc from a results file.
- `s9stats.py`: summaries and the recommendation rules (sustained numbers, +10% headroom, turntable
  budget of 10 minutes). `s9report.py`: the markdown.
- `test_s9.py`: unit tests, plus a tiny end-to-end run that skips without Blender 5.2.

The two job keys that only this spike sets, `joinPerPart` and `sustain`, are documented at the top of
`render_job.py`.
