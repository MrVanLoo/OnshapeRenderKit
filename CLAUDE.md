# CLAUDE.md for onshape-render-kit

## What this repo is
Three tools that make realistic renders of Onshape CAD for a high school engineering class:
a FeatureScript (featurescript/), a browser render booth (booth/), and a Blender render queue
(render-queue/). They share data and specs in shared/. Read docs/plan.md and docs/spikes/
before changing anything architectural. Fixture build drawings are in docs/fixture-drawings.md.

## Hard rules
- Never call the live Onshape API without Bill's go-ahead in the current session. Name the
  endpoint and the estimated call count first. Render Kit's yearly budget is 2,500 calls, inside
  the AAPS organization's 10,000-call pool that the whole district shares (cycle starts Aug 21).
- Every Onshape call goes through render-queue/src/renderq/onshape/client.py.
- Tests replay cassettes from fixtures/cassettes/. Any test that reaches the network fails.
- With the Onshape FeatureScript MCP server, keep a running call count and stop at 50 per session.
- Edit shared/materials/materials.json, never a generated file. Run
  `python shared/codegen/gen.py` after any change and commit what it writes.
- No student names, student files, or renders in git. Runtime data lives in
  ~/Library/Application Support/RenderKit/. Keys come from the Keychain through keyring,
  under the service name "renderkit-onshape".
- HDRIs and textures come from shared/assets/manifest.json through fetch_assets.py. Never
  commit them. CC0 licenses only unless Bill approves another.
- The booth makes zero network requests after the page loads. No analytics, no runtime CDNs.
- GitHub Pages is for development only, because the school blocks it for students. The
  student-facing booth is served from billvanloo.com.
- Students use Chrome on M4 MacBook Airs. Booth work isn't done until it passes in Chrome. Safari is
  dropped for now (ADR 0006).

## Conventions
- TypeScript strict. Python 3.12 with ruff and mypy --strict on src/.
- FeatureScript files use the std version pinned in docs/adr/.
- One numbered ADR per decision in docs/adr/.
- Resolver changes start with a new vector in shared/resolver/vectors/, then both implementations.
- Commands: `pnpm -C booth dev|test|build`, `uv run --project render-queue pytest`,
  `uv run --project render-queue python shared/codegen/gen.py --check`.
  Run the pytest command from the repo root: it runs every Python test in the repo (render queue,
  codegen, shared data, FeatureScript lint) using the root `pytest.ini`. Register new test folders
  and markers there.
- Palette colors are pinned at each Render Prep release with `gen.py --pin-all` (ADR 0001).
  Never move or remove a pinned color; add a new tint instead. CI enforces this.
- Work in small pull requests, one phase step at a time. Keep main protected and CI green.
- CI runs on GitHub's free 3,000 Actions minutes a month, and a full run costs about 65. Run the
  tests locally first, then push a pull request once, not in pieces. See docs/dependencies.md,
  "CI and Actions minutes".

## Where you're running
Check at the start of every session. scripts/where.sh runs as a SessionStart hook. If its
output is missing, run `uname -s` yourself. Darwin means Bill's M5. Linux means a cloud session
or CI.
- Before starting a task, look it up in "Where each task runs" in docs/plan.md.
- On Linux, if the task needs the M5, stop before that part. Tell Bill which step needs the M5
  and why, offer to do the cloud-safe parts first, and write the rest to
  docs/handoff/<branch>.md before you push.
- On the M5, if a long task is cloud-safe, mention in one line that it could run as a cloud
  session with `claude --cloud` to free the laptop. Then keep going unless Bill says otherwise.
- Never ask for Onshape keys in a cloud session, and never suggest adding them as a network secret.
- At the start of an M5 session, check docs/handoff/ for steps a cloud session left behind.

## FeatureScript workflow
FeatureScript can't run locally. Write source in featurescript/src/, then give Bill the paste
steps and the fixture document to test on, or use the MCP server within the call cap.

## Definition of done
The component's acceptance criteria in docs/plan.md are checked, CI is green, and docs/
describes any behavior that changed.
