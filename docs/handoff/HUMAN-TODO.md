# What waits on a human

Updated 2026-11-25. These are the Render Kit tasks Claude can't do: they need Onshape's UI, a
student Mac, real Safari, GitHub settings, Bill's accounts, or Bill's decision. Everything else is
built and merged. See [PROGRESS.md](PROGRESS.md) for the full status.

## Checklist

**Can do now (no fixtures needed)**
- [ ] 1. [Run spike S8 on a student M4](#1-run-spike-s8-on-a-student-m4)
- [ ] 2. [Pin the FeatureScript std version and paste-test Render Prep](#2-pin-the-featurescript-std-version-and-paste-test-render-prep)
- [ ] 3. [Finish spike S7: where the API key lives](#3-finish-spike-s7-where-the-api-key-lives)
- [ ] 4. [Protect `main` on GitHub](#4-protect-main-on-github)
- [ ] 5. [Run spike S3: which appearance wins](#5-run-spike-s3-which-appearance-wins)

**Fixtures and the spikes they unblock**
- [ ] 6. [Build fixtures RK-01 to RK-06 and export their GLBs](#6-build-fixtures-rk-01-to-rk-06-and-export-their-glbs)
- [ ] 7. [Approve the live S4 and S5 runs](#7-approve-the-live-s4-and-s5-runs)
- [ ] 8. [Rerun spike S9 on RK-05](#8-rerun-spike-s9-on-rk-05)
- [ ] 9. [Run spike S10 with a test student](#9-run-spike-s10-with-a-test-student)
- [ ] 10. [Decide on Onshape delivery (spike S6)](#10-decide-on-onshape-delivery-spike-s6)

**Before students use it**
- [ ] 11. [Check the booth in real Safari](#11-check-the-booth-in-real-safari)
- [ ] 12. [Build the booth release and upload it to billvanloo.com](#12-build-the-booth-release-and-upload-it-to-billvanloocom)
- [ ] 13. [Confirm how Schoology's bulk download lays out files](#13-confirm-how-schoologys-bulk-download-lays-out-files)

**Decisions**
- [ ] 14. [Set the purge retention period](#14-set-the-purge-retention-period)
- [ ] 15. [Choose the student-facing names](#15-choose-the-student-facing-names)
- [ ] 16. [Review decisions Claude made without you](#16-review-decisions-claude-made-without-you)

---

## 1. Run spike S8 on a student M4

- Build the page with `pnpm -C spikes/s8 build`, then copy `spikes/s8/dist-single/s8.html` to a
  student M4 MacBook Air.
- Follow the run sheet in [spikes/s8/README.md](../../spikes/s8/README.md), first in Safari and
  then in Chrome, and fill in the tables in [docs/spikes/S8.md](../spikes/S8.md).
- The results decide whether the booth's BVH build moves to a worker, and they confirm that the
  sample rates are usable on student hardware.

## 2. Pin the FeatureScript std version and paste-test Render Prep

- In Onshape, create a new Feature Studio and read the version number in its first line. Record
  it as described in [ADR 0002](../adr/0002-featurescript-std-version.md). Claude then updates
  `FS_STD_VERSION` and regenerates the files.
- Paste the Render Prep features onto any part using the steps in
  [featurescript/README.md](../../featurescript/README.md).
- 24 `// VERIFY:` comments mark std-library calls that only Onshape can confirm. Note any errors
  for Claude.

## 3. Finish spike S7: where the API key lives

- Decide whether to create the API key under the AAPS organization (Company settings) or your
  own account (My Account), and whether that key draws from the 10,000-call district pool.
- Confirm the exact cycle start date (about Aug 21) on the organization's API usage page.
- Store the key with `renderq keys set`. It goes into the Keychain, never into git. Open
  questions are listed in [docs/spikes/S7.md](../spikes/S7.md).

## 4. Protect `main` on GitHub

- In [the repo's branch settings](https://github.com/MrVanLoo/OnshapeRenderKit/settings/branches),
  add a rule for `main` that requires a pull request and passing CI checks before merging.
- Claude can't change repo settings. CLAUDE.md already assumes `main` is protected.

## 5. Run spike S3: which appearance wins

- In the Onshape UI (zero API calls), compare a part color set by the Render Material feature
  with a parts-list appearance edit and with face appearances (RK-03 covers this).
- The result decides whether Render Check warns about mismatched colors and what the student
  handout says about appearances. The method is in the spike table in
  [docs/plan.md](../plan.md).

## 6. Build fixtures RK-01 to RK-06 and export their GLBs

- Build RK-01 to RK-04 from [docs/fixture-drawings.md](../fixture-drawings.md). The blue for S6
  and RK-03 A's top face is **32, 82, 192**. RK-05 is a copy of a robot with at least 300 parts,
  and RK-06 is an untagged, student-style model in default colors.
- Export GLBs from the UI at the settings listed in [docs/spikes/S1.md](../spikes/S1.md): Y-up
  and Z-up, at Coarse, Medium and Fine. These feed spikes S1 and S2
  ([docs/spikes/S2.md](../spikes/S2.md)), whose inspection tools are ready.
- S1 settles the normalizer rules, any normalizer change starting with new vectors in
  `shared/glb/vectors/`. It also settles the per-part mesh merge and the Y-up answer in the
  student handout.

## 7. Approve the live S4 and S5 runs

- These are the first real API calls. S4 plans about **31 of 40** calls and S5 about **5 of
  10**, out of Render Kit's 2,500-call budget.
- Run them dry first (no `--live`) to see the exact plan. Then give Claude the go-ahead in the
  session, or run them with `--live` yourself. The commands are in
  [docs/spikes/S4.md](../spikes/S4.md) and [docs/spikes/S5.md](../spikes/S5.md).
- Run these only after S1 and S2 confirm the palette approach. Live runs record cassettes, so
  later tests never spend calls again.

## 8. Rerun spike S9 on RK-05

- S9's render-time estimates came from a synthetic 350-part robot. Rerun on the real RK-05
  export with `uv run --project render-queue python spikes/s9/run_s9.py --glb <RK-05.glb>`.
- The run takes about half an hour and keeps the Mac awake. If the numbers change, update
  `[estimate]` in `config.toml`. See [spikes/s9/README.md](../../spikes/s9/README.md) and
  [docs/spikes/S9.md](../spikes/S9.md).

## 9. Run spike S10 with a test student

- Share the Render Prep release document with a test student account in a class, add the
  custom features, publish v1.0.1, and check that the student can update.
- The result fills in the "add the features to your toolbar" TODO in the
  [student handout](../rollout/student-handout.md). It costs zero API calls and runs once the
  features exist (after item 2).

## 10. Decide on Onshape delivery (spike S6)

- S6 tests uploading a render into a student's Onshape document as an image tab, at about 4 calls
  per test and about 2 calls per delivery after that.
- After S6 reports, decide whether `--deliver` ships in v1 (open item in
  [docs/plan.md](../plan.md), "Still open"). It needs your go-ahead, like any live call.

## 11. Check the booth in real Safari

- CI now runs the booth tests in Playwright's WebKit, but that isn't Safari. Open the booth in
  Safari on a Mac: load a GLB, change materials, render, save the PNG and setup file, then reload
  the setup.
- Students use Safari and Chrome on M4 MacBook Airs, so no booth change is done until both pass
  (CLAUDE.md).

## 12. Build the booth release and upload it to billvanloo.com

- On the M5, run `scripts/release-booth.sh`. It builds the zip with the HDRIs and wood embedded
  (about 14 MB) into `out/` and checks the size and the no-network rule. See
  [scripts/release-booth.sh](../../scripts/release-booth.sh).
- Upload it to billvanloo.com by hand (DreamHost for now). Then put the booth URL into the
  [student handout](../rollout/student-handout.md), replacing its TODO.

## 13. Confirm how Schoology's bulk download lays out files

- On the first real assignment, download the submissions and check whether each student's `.glb`
  and `.renderbooth.json` keep matching names, and whether they arrive in one folder or one per
  student.
- The queue pairs files by name, and the booth now names the setup file after the GLB. Update the
  TODO in the [render-day runbook](../rollout/render-day-runbook.md) with what you find.

## 14. Set the purge retention period

- Decide how many days renders and student GLBs stay on the M5 before
  `renderq purge --older-than <N>d` deletes them. The runbook uses 120 days as a placeholder.
- Turntable MP4s use far more disk than stills, so this matters more if you use them often. This
  is an open item in [docs/plan.md](../plan.md) ("Still open").

## 15. Choose the student-facing names

- The docs and UI say "Render Prep", "Render Booth" and "render queue". Pick the names students
  will see, and Claude will update the features, the booth title and the handout.

## 16. Review decisions Claude made without you

- [PROGRESS.md](PROGRESS.md) lists them under "Open decisions" and "Earlier decisions made
  without Bill". They include palette separation 5 and the acrylic fallback for unmatched
  transparent parts. They also include placeholder PBR values and Light strengths, the workshop
  HDRI swap, and four Feature Studios instead of one.
- Say which to keep or change. Most are a quick edit to `shared/materials/materials.json` or a
  preset.
