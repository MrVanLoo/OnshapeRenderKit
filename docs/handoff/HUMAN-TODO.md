# What waits on a human

Updated 2026-12-10. These are the Render Kit tasks Claude can't do: they need Onshape's UI,
a Mac browser, a by-hand check in Chrome, GitHub settings, Bill's accounts, or Bill's decision. Everything else is
built and merged. See [PROGRESS.md](PROGRESS.md) for the full status.

## Checklist

**Can do now (no fixtures needed)**
- [ ] 1. [Make the S8 decisions](#1-run-spike-s8-on-your-m5) (Chrome run done 2026-11-28; Safari dropped, ADR 0006)
- [ ] 2. [Paste-test Render Prep](#2-paste-test-render-prep) (logic tested through the MCP 2026-12-09; the UI checks are left)
- [ ] 3. [Store the API key in the Keychain](#3-store-the-api-key-in-the-keychain) (S7 answered)
- [x] 4. [Protect `main` on GitHub](#4-protect-main-on-github) (done 2026-11-25; optional: also require the dependency audit)
- [ ] 5. [Run spike S3: which appearance wins](#5-run-spike-s3-which-appearance-wins)

**Fixtures and the spikes they unblock**
- [ ] 6. [Build fixtures RK-05 and RK-06 and export their GLBs](#6-build-fixtures-rk-01-to-rk-06-and-export-their-glbs) (RK-01 and RK-02 done 2026-11-28; RK-03 and RK-04 2026-12-09)
- [ ] 7. [Approve the live S4 and S5 runs](#7-approve-the-live-s4-and-s5-runs) (after items 3 and 6; S2 now confirms the palette approach)
- [ ] 8. [Rerun spike S9 on RK-05](#8-rerun-spike-s9-on-rk-05)
- [ ] 9. [Run spike S10 with a test student](#9-run-spike-s10-with-a-test-student)
- [ ] 10. [Decide on Onshape delivery (spike S6)](#10-decide-on-onshape-delivery-spike-s6)

**Before students use it**
- [ ] 11. [Check the booth by hand in Chrome](#11-check-the-booth-in-real-safari) (now with your RK-01 and RK-02 exports)
- [x] 12. [Build the booth release and upload it to billvanloo.com](#12-build-the-booth-release-and-upload-it-to-billvanloocom)
- [ ] 13. [Confirm how Schoology's bulk download lays out files](#13-confirm-how-schoologys-bulk-download-lays-out-files)

**Decisions**
- [ ] 14. [Set the purge retention period](#14-set-the-purge-retention-period)
- [ ] 15. [Choose the student-facing names](#15-choose-the-student-facing-names)
- [ ] 16. [Review decisions Claude made without you](#16-review-decisions-claude-made-without-you)

**Proposed: students render in Blender (spike S11)**
- [ ] 17. [Ask IT about Blender on student MacBooks](#17-ask-it-about-blender-on-student-macbooks)
- [x] 18. [Answer the Skadis export questions for S1](#18-answer-the-skadis-export-questions-for-s1) (done 2026-11-28: Z up, raw sRGB colors)
- [ ] 19. [Try the student-blender prototype](#19-try-the-student-blender-prototype) (the parts only a person can check)

---

## 1. Run spike S8 on your M5

- **Chrome is done (2026-11-28):** Claude ran it in your Chrome. The results and M4 estimates
  are in [S8.md](../spikes/S8.md), "Chrome results and M4 estimates". In short, WebGPU keeps the
  page smooth while WebGL makes it lag, and WebGPU is faster on big models.
- **Safari is dropped for now** ([ADR 0006](../adr/0006-chrome-only-for-now.md)): students
  use Chrome, so the Chrome run is the whole spike.
- **Decided: WebGPU** for the booth, with WebGL as the fallback
  ([ADR 0007](../adr/0007-booth-renderer-webgpu.md), 2026-11-28).
- **Left: the other decisions** in S8.md's "Decisions": the revised targets, the material
  features, and glow-only Light parts. (The BVH build moves to workers under WebGPU: decided
  2026-11-29.)
- **Optional extras that would sharpen them**, in Chrome with `spikes/s8/dist-single/s8.html`
  (already built with the fix from the Chrome run; don't rebuild on `main` until the S8 PR
  merges):
  - drop `fixtures/glb/RK-02_medium_zup.glb` onto the page and run it to 256 with WebGL and
    WebGPU ("Good quality under 3 minutes" on the real fixture);
  - on the 1M run with WebGL, try **Advanced → tiles 2** and **3**: does the page stay
    responsive, and how much slower is it?
  - save the Light (High) PNG and say whether it sparkles.
- If you know whether the student Airs have an 8-core or 10-core GPU, say so; it changes the GPU
  factor.

## 2. Paste-test Render Prep

- Done 2026-11-25: the std version is pinned at **3132**
  ([ADR 0002](../adr/0002-featurescript-std-version.md)), and every `.fs` file carries it.
- **Done 2026-12-09 through the FeatureScript MCP (6 calls):** all three features compile and run on
  std 3132. On test parts, Render Material sets the exact palette color, the Onshape material and
  density, and one `renderKit` tag; a later Render Material wins; Plastic, satin keeps the part's
  color; acrylic is see-through (alpha stored as 127/255). Render Check counts untagged parts and its
  color check catches a part whose color changed later. Render Request stores its settings map and
  refuses a second one. **One bug fixed:** `getVariable(context, name, undefined)` throws when the
  variable is missing, so every first Render Request failed; it now uses `try silent(getVariable(...))`.
- **To try it now:** the Fixtures document has a Feature Studio, "Render Prep (paste test)", with the
  library and all three features in one studio (the MCP can't set up cross-studio imports). Its
  features show in the Custom features menu of any Part Studio in that document.
- **Left for you, in the Onshape UI** (the MCP can't see the UI):
  - the feature list names: `Render: Aluminum, anodized red (3 parts)` and `Render Request #3`;
  - only solid parts can be picked; the Color and Brightness boxes appear for the right families;
    Render Request's two-button rows;
  - Render Check's red highlight while its dialog is open;
  - a hand-set appearance in the Parts list over a Render Material part (spike S3);
  - export a Render Material part to GLB and load it in the booth: it should resolve by "palette
    match";
  - the real paste per the README into separate Feature Studios, which also checks `export import`.
- Paste the Render Prep features onto any part using the steps in
  [featurescript/README.md](../../featurescript/README.md). Paste the files as they are on `main`
  now: the generated `RenderKitMaterials.fs` changed on 2026-11-28 (only its embedded
  `materials.json` hash, after the color-encoding flip).
- Since S2 has shown exact colors survive export, a Render Material part exported as a GLB should
  now resolve in the booth by "palette match". That's a good end-to-end check to add: apply
  Render Material to RK-01, export Medium, load it in the booth.
- **Changed 2026-12-10 (ADR 0009):** `RenderRequest.fs` gained the environment "Studio, white (like
  Onshape)" and the background "White", both now its defaults. Paste the new file over your copy
  of Render Request; nothing reads it until Phase 5b.
- The `// VERIFY:` comments left in `featurescript/src` are the UI checks above, `export import`, and
  the GLB round trip; the rest are now `CONFIRMED`.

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

**Optional, 2026-11-28:** add `Dependency audit (npm + Python)` as a fifth required check. It
runs on every PR and has passed on all of them. The booth check kept its name when CI split it
into parallel jobs (#43, #44), so nothing else in the ruleset needs changing.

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

- **Done 2026-11-28: RK-01 and RK-02.** All 12 exports are inspected (S1, S2). They settled
  the color encoding (raw sRGB, [ADR 0005](../adr/0005-color-encoding-raw-srgb.md)), confirmed
  the up axis both ways ([ADR 0004](../adr/0004-auto-up-axis-z.md)), and found Onshape's default
  part color (157, 207, 237).
- **Done 2026-12-09: RK-03 and RK-04**, built and exported (18 files, S1 "What RK-03 and RK-04
  show"). RK-04 is as built, not as drawn (fixture-drawings.md, "RK-04 as built"). Still to do
  for them: save a version named `fixture-v1` in the Fixtures document. Their parts came from
  the "Fixture builders" Feature Studio (`featurescript/dev/FixtureBuilders.fs`).
- **Left: RK-05 and RK-06.** RK-05 is a copy of a robot with at least 300 parts, and RK-06 is an
  untagged, student-style model in default colors. They can go in the Fixtures document too.
- Export each at Coarse, Medium and Fine, with "Export models oriented Y axis up" unchecked
  (`_zup`) and checked (`_yup`), named like `RK-03_medium_zup.glb` (RK-04:
  `RK-04_asm_medium_zup.glb` and `RK-04_ps_medium_zup.glb`). Leave them in Downloads; Claude
  files them. Onshape adds a second `.glb` to the name, which is fine. Double-check the
  resolution before each export: one RK-01 file came out at Coarse by mistake.
- What they answer: face appearances and transparency (RK-03, plus the meaning of the material
  name's fourth float), assembly nesting, linked parts and Standard Content (RK-04), size and
  vendor colors (RK-05), and the default-color list (RK-06). Then Claude writes
  `shared/glb/GLB.md` and the final normalizer rules, including the per-part mesh merge.

## 7. Approve the live S4 and S5 runs

- These are the first real API calls. S4 plans about **31 of 40** calls and S5 about **5 of
  10**, out of Render Kit's 2,500-call budget.
- Run them dry first (no `--live`) to see the exact plan. Then give Claude the go-ahead in the
  session, or run them with `--live` yourself. The commands are in
  [docs/spikes/S4.md](../spikes/S4.md) and [docs/spikes/S5.md](../spikes/S5.md).
- S2 has now confirmed the palette approach (2026-11-28). S4 still needs the RK-01 and RK-04
  documents' links, S5 the RK-01 to RK-04 links, and both need the key (item 3). Live runs record
  cassettes, so later tests never spend calls again.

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

## 11. Check the booth by hand in Chrome

- CI runs the booth tests in Playwright's headless Chromium on Linux, with software WebGL. Open
  the booth in Chrome on a Mac, with its real GPU: load a GLB, change materials, render, save the PNG and setup file, then reload
  the setup. Use your real exports: `fixtures/glb/RK-01_medium_zup.glb` and
  `RK-02_medium_zup.glb`, and the Skadis board.
- Things that changed since you last looked, worth a check:
  - RK-01 should resolve to anodized red by "palette match", and the Skadis board should stand
    upright on **Up axis → Auto** (ADR 0004, 0005). The GitHub Pages copy updates when #47 merges.
  - The **Model → Up axis** menu: its popup, the keyboard, and how VoiceOver reads the labels.
  - Loading one model after another, or reloading the setup, a few times in a row: Preact 11
    (#34) changed when cleanup runs, so watch for the renderer slowing down or the page getting
    heavier.
- Students use Chrome on M4 MacBook Airs, so no booth change is done until it passes in Chrome
  (CLAUDE.md; Safari dropped for now, [ADR 0006](../adr/0006-chrome-only-for-now.md)).

## 12. Build the booth release and upload it to billvanloo.com

- On the M5, run `scripts/release-booth.sh`. It builds the zip with the HDRIs and wood embedded
  (about 14 MB) into `out/` and checks the size and the no-network rule. See
  [scripts/release-booth.sh](../../scripts/release-booth.sh).
- **A release candidate is built (2026-11-29)** from branch `booth-webgpu`:
  `out/render-booth-0.1.0.zip` (14.71 MB; `booth.html` 11.10 MB). Claude checked both builds in
  Chrome on the M5, served from a `/booth/` subfolder and opened from disk: WebGPU starts, the Ultra
  HDR environment loads, RK-01 resolves by palette match and renders, a 1920×1080 PNG saves, and
  no request is made after the page loads (not even `/favicon.ico`). Upload it after the
  `booth-webgpu` PR merges, or rebuild then if anything changed. Upload the **contents of `dist/`**
  to the booth folder; `booth.html` is the single-file copy for offline use.
- Upload it to billvanloo.com by hand (DreamHost for now). Then put the booth URL into the
  [student handout](../rollout/student-handout.md), replacing its TODO.
- **Done 2026-12-10.** Bill uploaded the 0.1.0 release (built from main at fe2ee0c) to
  https://billvanloo.com/util/renderkit/booth/, and the handout links it. Cloudflare was adding
  its Web Analytics beacon to the page. The CSP blocked it, but the page still tried to load it,
  so the booth folder also holds an `.htaccess` that sets `Cache-Control: no-transform`, which
  stops the injection. Claude checked the live page in Chrome: WebGPU starts, the Ultra HDR
  environment loads, and only the page, its JS and its CSS load. Keep the `.htaccess` when you
  upload a new release. Still open: loading it on a student Mac on the school network (plan.md,
  Component B).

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
- Already done without waiting for IT: Blender 5.3 is measured on your M5 (about 4 minutes for a
  six-view Good set on an M4), and both options are prototyped and tested (#37, #38, #40). IT's
  answers decide between them, or against the idea.

## 18. Answer the Skadis export questions for S1

- Your IKEA Skadis board export is recorded as early evidence in
  [S1](../spikes/S1.md#early-evidence-an-ikea-skadis-board-2026-11-26). Two answers would settle
  big questions early:
  - ~~Was "Export models oriented Y axis up" on for that export?~~ **Answered 2026-11-27: off.**
    The export is Z-up, as the inspector guessed.
  - ~~Is the part's color 240, 223, 173 or 248, 240, 215?~~ **Answered by RK-02, 2026-11-28:**
    Onshape writes raw 8-bit sRGB, so it's 240, 223, 173
    ([ADR 0005](../adr/0005-color-encoding-raw-srgb.md)).

## 19. Try the student-blender prototype

- Scripted tests now cover the background render's failure paths (#40), but nobody has used the
  panel in a real window. First rebuild it from `main` (the copies in the old prototype worktree
  predate the fixes):
  `python shared/assets/fetch_assets.py --consumer booth`, then
  `uv run --project render-queue python student-blender/build.py`. See
  [student-blender/README.md](../../student-blender/README.md).
- In Blender, install `student-blender/dist/render_kit-*.zip` (Option A) or open
  `RenderKit.blend` (Option B), render RK-01 or the Skadis board, and check:
  - the progress bar moves, and **Stop** stops at once;
  - double-clicking Render doesn't start two;
  - disabling the add-on, or opening another `.blend`, mid-render;
  - on battery, and with the lid closed mid-render (`caffeinate` only stops idle sleep).
- Tell Claude what happened. Once you're done, Claude can delete the old prototype worktree.
