# What waits on a human

Updated 2026-11-26. These are the Render Kit tasks Claude can't do: they need Onshape's UI, a
a Mac browser, real Safari, GitHub settings, Bill's accounts, or Bill's decision. Everything else is
built and merged. See [PROGRESS.md](PROGRESS.md) for the full status.

## Checklist

**Can do now (no fixtures needed)**
- [ ] 1. [Run spike S8 on your M5](#1-run-spike-s8-on-your-m5) (scaled to a student M4)
- [ ] 2. [Paste-test Render Prep](#2-paste-test-render-prep) (std version pinned: 3132)
- [ ] 3. [Store the API key in the Keychain](#3-store-the-api-key-in-the-keychain) (S7 answered)
- [x] 4. [Protect `main` on GitHub](#4-protect-main-on-github) (done 2026-11-25)
- [ ] 5. [Run spike S3: which appearance wins](#5-run-spike-s3-which-appearance-wins)

**Fixtures and the spikes they unblock**
- [ ] 6. [Build fixtures RK-01 to RK-06 and export their GLBs](#6-build-fixtures-rk-01-to-rk-06-and-export-their-glbs) (RK-01 and RK-02 done 2026-11-28; re-export `RK-01_medium_zup`, which came out at Coarse)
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

**Proposed: students render in Blender (spike S11)**
- [ ] 17. [Ask IT about Blender on student MacBooks](#17-ask-it-about-blender-on-student-macbooks)
- [x] 18. [Answer the Skadis export questions for S1](#18-answer-the-skadis-export-questions-for-s1) (up axis 2026-11-27; color settled by RK-02, 2026-11-28)

---

## 1. Run spike S8 on your M5

- No student M4 is available, so run it on your M5 MacBook Air. Build the page with
  `pnpm -C spikes/s8 build` and open `spikes/s8/dist-single/s8.html`. Plug in the charger, turn
  Low Power Mode off, and quit other heavy apps.
- Follow the run sheet in [spikes/s8/README.md](../../spikes/s8/README.md), first in Safari and
  then in Chrome, and fill in the tables in [docs/spikes/S8.md](../spikes/S8.md).
- Record the raw M5 numbers, and give Claude the downloaded `s8-results-*.json` files. Claude
  converts them to M4 estimates with the factors in S8.md (GPU × 1.4, CPU × 1.15, 20% margin).
  The results decide whether the booth's BVH build moves to a worker.
- If you know whether the student Airs have an 8-core or 10-core GPU, say so; it changes the GPU
  factor.

## 2. Paste-test Render Prep

- Done 2026-11-25: the std version is pinned at **3132**
  ([ADR 0002](../adr/0002-featurescript-std-version.md)), and every `.fs` file carries it.
- Paste the Render Prep features onto any part using the steps in
  [featurescript/README.md](../../featurescript/README.md).
- 24 `// VERIFY:` comments mark std-library calls that only Onshape can confirm. Note any errors
  for Claude.

## 3. Store the API key in the Keychain

- Done 2026-11-25 ([docs/spikes/S7.md](../spikes/S7.md)): the key is on your account and draws
  from the district's 10,000-call pool, and the cycle starts August 21.
- Left: on the M5, run `uv run --project render-queue renderq keys set` and paste the access and
  secret keys at the hidden prompts. They go into the Keychain, never into git. Then
  `renderq doctor` should stop warning about a missing key.

## 4. Protect `main` on GitHub

**Done 2026-11-25.** The "Protect main" ruleset is active: it requires a pull request and the four
checks below, blocks force pushes and deletion, and has no bypass. The steps are kept for reference.

This makes GitHub refuse any change to `main` that didn't come through a pull request with green
CI, including a mistaken direct push by Claude. Steps (about 5 minutes, using rulesets):

1. Open the repo's [Rulesets page](https://github.com/MrVanLoo/OnshapeRenderKit/settings/rules):
   **Settings → Rules → Rulesets**.
2. Click **New ruleset → New branch ruleset**.
3. **Ruleset name:** `Protect main`. **Enforcement status:** **Active**.
4. Leave **Bypass list** empty, or add **Repository admin** if you want an emergency override.
5. Under **Target branches**, click **Add target → Include default branch**. This targets `main`.
6. Under **Rules**, set:
   - **Restrict deletions:** on (the default).
   - **Block force pushes:** on (the default).
   - **Require a pull request before merging:** on. Set **Required approvals** to **0**. You're the
     only reviewer, and GitHub never lets an author approve their own PR.
   - **Require status checks to pass:** on. Click **Add checks** and add these four by name:
     - `Python (codegen, pins, lint, all Python tests)`
     - `Booth (unit tests, builds, Chromium and WebKit smoke tests)`
     - `S8 prototype page (spike)`
     - `Detect Blender-relevant changes`

     Leave **Require branches to be up to date before merging** off, so a PR doesn't need a
     rebase every time another one merges. Leave out the Blender smoke test, because it only runs
     when `render-queue/` or `shared/` change.
7. Click **Create**.

To check it worked, open any PR: the merge box should list the four required checks.

**If GitHub says rules won't be enforced:** protected branches on a *private* repo need GitHub
Pro or higher. Teachers can get Pro free through
[GitHub Education's teacher benefits](https://github.com/education/teachers). Apply, wait for
approval, then reopen the ruleset; it starts enforcing on its own.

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

## 17. Ask IT about Blender on student MacBooks

- Spike [S11](../spikes/S11.md) asks whether students could render their own final images in
  Blender if IT installs it on student MacBooks the way it does on yours. IT won't push an add-on
  folder, so the spike compares a student-installed extension zip with a launcher `.blend`.
- Ask IT the questions in S11's "Method": install timing, holding one version through a unit,
  whether students' Blender settings folder is writable and kept, free disk space, and whether an
  add-on could be pushed later.
- Claude can then measure Blender 5.3 on your M5 and prototype both options.

## 18. Answer the Skadis export questions for S1

- Your IKEA Skadis board export is recorded as early evidence in
  [S1](../spikes/S1.md#early-evidence-an-ikea-skadis-board-2026-11-26). Two answers would settle
  big questions early:
  - ~~Was "Export models oriented Y axis up" on for that export?~~ **Answered 2026-11-27: off.**
    The export is Z-up, as the inspector guessed.
  - In Onshape's appearance dialog, is the part's color 240, 223, 173 or 248, 240, 215? This tells
    us whether Onshape writes sRGB values into glTF's linear color field.
