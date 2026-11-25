# Render day runbook

For Bill, on the M5. The render queue (`renderq`) turns students' GLBs into Blender Cycles stills,
contact sheets, and optional turntable MP4s. The GLB road makes **zero** Onshape API calls.

All commands run from the repo root. `renderq` below is short for
`uv run --project render-queue renderq`. Runtime data (queue, jobs, outbox, API ledger) lives in
`~/Library/Application Support/RenderKit/`, never in git.

## Before render day

1. Plug in the M5, turn Low Power Mode off, close other GPU-heavy apps. S9 was measured that way.
2. Fetch assets if this is a fresh machine or the manifest changed:

   ```bash
   python3 shared/assets/fetch_assets.py --consumer queue
   ```

3. Check the setup:

   ```bash
   renderq doctor
   ```

   It checks Blender (the pinned 5.2 LTS), the Metal GPU, ffmpeg, the Onshape key, fetched HDRIs,
   and the API budget. Fix every `FAIL`. A `WARN` for a missing key is fine on a GLB-only day.
   After a Blender install, render once before timing anything: the first Metal render compiles
   kernels for minutes.

## 1. Collect submissions from Schoology

Students submit `Lastname-Project.glb` plus `Lastname-Project.renderbooth.json`
(`docs/rollout/student-handout.md`).

1. Download the assignment's submissions into one folder, for example
   `~/Downloads/period3-renders/`.
2. Unzip it if Schoology gives you a zip.
3. Spot-check names: each `.glb` needs a `.renderbooth.json` with the **same stem**. The booth
   names the setup file after the loaded GLB, so students don't rename anything.

> TODO: confirm how Schoology's bulk download lays out files (one folder per student, or all in
> one folder with renamed files) on the first real assignment, and adjust this step.

How the queue pairs a sidecar with a GLB (`find_sidecar` in `render-queue/src/renderq/cli.py`):

- `Name.renderbooth.json` or `Name.glb.renderbooth.json` next to `Name.glb`, or
- a browser duplicate such as `Name (1).renderbooth.json` (or `Name (1).glb`), when exactly one
  setup file matches that way, or
- if a folder holds exactly one GLB, the one `*.renderbooth.json` in that folder.

A GLB without a sidecar still renders with the default materials, camera, and environment.

## 2. Queue the GLBs

```bash
renderq add-glb ~/Downloads/period3-renders --class "Period 3"
```

- A folder is searched recursively for `.glb` files. One job per GLB.
- The student name defaults to the file name (`Rivera-Gearbox`). Use `--student` only for a
  single file.
- Settings order: command-line flags, then the sidecar, then the preset defaults. Default views
  are hero, front, and iso, at Good quality.
- Useful flags: `--quality draft|good|final`, `--view hero` (repeat for more), `--env studio_soft`,
  `--output slide_16x9`, `--background transparent`, `--fstop 2.8` (`0` turns depth of field off),
  `--turntable`.

Check what's queued:

```bash
renderq status
```

## 3. Estimate, then run

```bash
renderq run --dry-run        # print the time estimate only
renderq run                  # render everything queued, one job at a time
renderq run --max 5          # just the next 5 jobs
```

The estimate comes from spike S9 on this M5 (`docs/spikes/S9.md`, 2026-11-25), using sustained
(warm laptop) numbers plus 10%:

| Item | Estimate used | S9 measured |
| --- | --- | --- |
| Scene setup per job | 15 s | 10.5 s |
| Draft still, 1920×1080, 64 samples | 15 s | 12.1 s sustained |
| Good still, 1920×1080, 256 samples | 45 s | 36.4 s sustained |
| Final still, 1920×1080, 1024 samples | 145 s | 129 s sustained |
| Turntable frame, 1280×720, 64 samples | 6 s | 5.0 s sustained |

Other sizes and sample counts scale linearly. Rules of thumb:

- One student, three Good views: about **2.5 min** (15 s + 3 × 45 s).
- A class of 25 at that setting: about **1 h 3 min**.
- Each turntable (96 frames): about **9.6 min** more. 25 turntables add about 4 hours.

`renderq run` asks before starting a batch over 30 minutes or with any turntable. `--yes` skips
the question. The run keeps the Mac awake with `caffeinate -i`.

> TODO (spike S9 rerun): S9 used a synthetic 350-part robot. Rerun it on RK-05 once that fixture
> exists and update `[estimate]` in `config.toml` if the numbers move.

If a job fails, its files stay for debugging. Read the log in the job folder, then:

```bash
renderq status               # failed jobs show their error
renderq retry 42             # requeue job 42; it resumes at its first unfinished stage
renderq run
```

If a run is interrupted, the next `renderq run` puts the interrupted job back in the queue.

## 4. Collect the results from the outbox

Finished jobs land in:

```
~/Library/Application Support/RenderKit/Outbox/<class>/<student>/<date>-job<id>/
    hero.png  front.png  iso.png     one PNG per view
    contact_sheet.png                all views, with the student's name, the date, and the material legend
    provenance.json                  settings and per-part material results
    turntable.mp4                    only with --turntable
```

Contact sheets are the fastest way to review a class: open the class folder in Finder and use
Quick Look across the `contact_sheet.png` files. Upload results to Schoology or Onshape by hand.

## 5. Turntables

Turntables are queue-only (too slow for a student laptop). Ask for one per job:

```bash
renderq add-glb ~/Downloads/period3-renders/Rivera-Gearbox.glb --class "Period 3" --turntable
```

Defaults: 1280×720, 96 frames at 24 fps (a 4-second loop), 64 samples, denoised. S9 measured about
8 minutes of sustained GPU time for one. ffmpeg encodes H.264 `yuv420p` so it plays in QuickTime
and Safari, then the frames are deleted. Turntables keep the sweep even with
`--background transparent`.

Queue turntables only for the projects that need them, and run them at the end of the day or
overnight.

## 6. Purge at the end of each semester

```bash
renderq purge --older-than 120d
```

Deletes old jobs: job folders, copied GLBs, renders, and their outbox folders. It asks first and
can't be undone, so copy anything you want to keep before running it. The API ledger stays.

## Onshape API budget

The GLB road above spends **0 calls**. Only the link road (`renderq add`, `renderq add-batch`)
will spend calls, and it isn't built yet (Phase 5b). Today `renderq add` only prints a reminder to
export a GLB.

The numbers (`docs/plan.md`, "Onshape API budget"; `docs/spikes/S7.md`):

| Pool | Calls per year |
| --- | --- |
| AAPS organization, shared by the whole district | 10,000 |
| Render Kit's own budget inside that pool | 2,500 |
| Render Kit's hard cap (80% of 2,500), enforced by `OnshapeClient` | 2,000 |

- The billing cycle starts on **August 21** each year.
- Other district users draw from the same 10,000. When the pool runs out, every call in the
  district fails with HTTP 402 until the next cycle, so stay well inside Render Kit's share.
- Manual exports in the Onshape browser never count. That's why students export GLBs.
- Only 2xx and 3xx responses count. An export's 307 redirect and its download both count.

Check usage any time:

```bash
renderq budget               # Render Kit's calls against the 2,000 cap, by endpoint and month
```

`renderq budget` only sees Render Kit's own calls. Onshape's organization usage page shows the
district-wide total.

Rules for link jobs, once they exist:

- Always estimate first: `renderq add-batch links.txt --dry-run`. It prints the call estimate and
  the budget left, and refuses a batch that would pass the cap.
- The per-job estimate (about 6 calls) is a placeholder. TODO (spike S4): set the real number.
- `--deliver` adds Onshape delivery uploads. TODO (spike S6): confirm the per-upload cost.
- Keys stay in the M5's Keychain (`renderq keys set`, service `renderkit-onshape`). Never put
  them in a cloud session.
- Bill's key draws from the AAPS organization's 10,000-call pool, whose cycle starts August 21
  (spike S7). Every Render Kit call also spends from that district-wide pool.

## Quick reference

| Task | Command |
| --- | --- |
| Check the machine | `renderq doctor` |
| Queue a folder of GLBs | `renderq add-glb <folder> --class "Period 3"` |
| Add a turntable | `renderq add-glb <file.glb> --turntable` |
| Estimate only | `renderq run --dry-run` |
| Render | `renderq run` |
| See jobs | `renderq status` (`--all` includes finished ones) |
| Retry a failed job | `renderq retry <id>` |
| API usage | `renderq budget` |
| End-of-semester cleanup | `renderq purge --older-than 120d` |
