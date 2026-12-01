# Dependency updates and audits

## Dependabot

`.github/dependabot.yml` opens grouped pull requests once a month for:

| Ecosystem | Directory | Groups |
| --- | --- | --- |
| GitHub Actions | `/` | one group for all actions |
| npm (reads and updates `pnpm-lock.yaml`) | `/booth`, `/spikes/s8` | minor + patch together, majors separately |
| uv (reads and updates `uv.lock`) | `/render-queue` | minor + patch together, majors separately |

Each ecosystem has at most 5 open pull requests. Commit messages start with `deps(actions)`,
`deps(npm)` or `deps(python)`.

A Dependabot pull request is an ordinary pull request. It runs the same CI jobs as any other,
and Bill reviews and merges it. Nothing merges automatically. A booth update isn't done until
the booth works in Safari and Chrome, so for npm updates that touch rendering (anything near
three.js), check the booth by hand before merging, not just CI.

## Pins that Dependabot never moves

These are updated by hand, in their own pull request:

- **three, @types/three and three-gpu-pathtracer.** Dependabot ignores every update. The path
  tracer supports one three.js release at a time (docs/plan.md, Component B), so the three move
  together. Ignoring only major and minor updates wouldn't hold the pin: Dependabot calls
  three-gpu-pathtracer 0.0.28 to 0.0.29 a patch, and such a release can need a newer three.
  To update: read the three-gpu-pathtracer release notes for the three version it targets, bump
  all three packages in `booth/` and `spikes/s8/` together, then run the booth's unit, build
  and Playwright checks and look at a render in Safari and Chrome.
- **three-mesh-bvh** stays below 0.10.0, because 0.10.0 breaks the build. Dependabot still
  offers 0.9.x patches. Moving to 0.10 or later is a hand change together with the path tracer.
- **Blender 5.2 LTS** (ADR 0003) is not a package, so Dependabot never sees it. It changes
  between school years only.

To hold back anything else, add an `ignore` entry to `.github/dependabot.yml` with a comment
saying why. GitHub's docs don't say whether these `ignore` rules also stop Dependabot
*security* updates. If a security pull request ever proposes a pinned package, close it and
follow the hand-update steps above.

## Dependency audit in CI

The CI job "Dependency audit (npm + Python)" runs on every pull request and in the weekly Monday
run on main (see "CI and Actions minutes" below):

- `pnpm audit` for `booth/` and `spikes/s8/`. It prints every advisory, then fails only on
  high or critical advisories in production dependencies (`--prod --audit-level high`).
- `pip-audit` on the packages in `render-queue/uv.lock` (runtime and dev group), exported with
  `uv export`. pip-audit has no severity filter, so `scripts/audit_severity.py` looks up each
  advisory's severity in OSV, prints them all, and fails only on high or critical. An advisory
  with no severity is shown as a warning.

When the audit fails, bump the package within its pin if a fixed version exists there. If the
fix needs a pinned package to move, follow the hand-update steps above, or record the advisory
and why it doesn't apply to Render Kit before ignoring it (`pip-audit --ignore-vuln ID`, or
`pnpm.auditConfig.ignoreCves` in `package.json`).

A new advisory can fail this job on a pull request that changed no dependencies. That's
intended: it's the earliest warning there is.

## CI and Actions minutes

The repo is private, so CI runs on GitHub's free 3,000 Actions minutes a month. A full CI run
costs about 65 minutes, mostly the six parallel booth e2e jobs, so `.github/workflows/ci.yml`
runs only what a change needs (Bill, 2026-11-29):

| Job | Runs on a pull request when it changes | About |
| --- | --- | --- |
| Python, dependency audit, change detection | always (the Python tests read `docs/`) | 4 min |
| Booth unit, builds and six e2e jobs | `booth/`, `shared/`, `ci.yml` | 55 min |
| S8 page | `spikes/s8/`, `shared/`, `ci.yml` | 1 min |
| Blender smoke test | `render-queue/`, `shared/`, `ci.yml` | 2 min |

Markdown files (`*.md`) never trigger the booth, S8 or Blender jobs, so a docs-only change costs
about 4 minutes even when it touches `booth/README.md`. A skipped job counts as passing for the required checks, and the booth check's gate job passes
when the booth wasn't needed. A new push to a pull request cancels that pull request's earlier
run. main isn't retested after a merge; a weekly Monday run, and **Actions → CI → Run workflow**,
run everything. Pages deploys only when `booth/`, `shared/` or `pages.yml` change, and Dependabot
opens its update PRs monthly.

To keep usage free, Bill has an Actions budget of $0, which stops runs instead of billing when
the minutes run out. Test locally first and push a pull request once, not in pieces.

