# Onshape Render Kit: handoff package

This folder is the starting point of the `onshape-render-kit` repo. Unzip it into an empty repo, commit it, and Claude Code has everything it needs to begin.

`docs/plan.md` is a snapshot of the dev plan as of November 24, 2026. From the first commit on, the repo copy is the source of truth. Make plan changes there, not in the original doc.

## What's inside

```
CLAUDE.md                  rules Claude Code reads at the start of every session
.claude/settings.json      registers the SessionStart hook
scripts/where.sh           the hook: reports cloud vs. M5, Blender, Metal, Keychain key, handoff notes
docs/plan.md               the full dev plan
docs/fixture-drawings.md   build specs for the hand-modeled fixtures
docs/drawings/*.svg        architecture, build phases, and fixture drawings
docs/adr/, docs/spikes/, docs/handoff/   empty folders the plan expects
fixtures/onshape-docs.md   table to fill in with fixture document links
```

## Getting started

1. Create a GitHub repo named `onshape-render-kit`. Unzip this folder's contents into it, commit, and push. Protect the main branch.
2. If you plan to use cloud sessions, install the Claude GitHub App on the repo.
3. On the M5, open Claude Code in the repo. The hook should print a "Render Kit environment check" block as the session starts. If Claude Code asks you to trust the folder or its hooks, approve it.
4. When you store your Onshape API key later, use the Keychain service name `renderkit-onshape`. That's the name `where.sh` checks and the name the plan tells Claude Code to use.

## Suggested first prompts

Start in plan mode for each one, review the plan Claude Code proposes, then let it run.

1. **Repo skeleton.** "Read CLAUDE.md and docs/plan.md. Create the repo skeleton from the Repo layout section: folders, a README, .gitignore, and an empty CI workflow. No product code yet. Then stop and summarize."
2. **First spike.** After you've built RK-01 and the RK-02 Phase 0 swatches and put their GLBs in fixtures/glb/: "Run spike S1 and S2 from docs/plan.md against the GLBs in fixtures/glb/. Write docs/spikes/S1.md, docs/spikes/S2.md, and shared/glb/GLB.md. No API calls."
3. **Booth spike.** On the M5: "Build the S8 prototype page and give me the steps to measure it in Safari and Chrome on a student M4."

The minimum useful slice is Phases 0, 1, and 3. That alone gives students a working booth.
