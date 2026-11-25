# ADR 0003: Pin Blender 5.2 LTS for the render queue

Date: 2026-11-24. Status: accepted (Bill).

## Context

The plan asks for "the current LTS release" of Blender, with the version pinned in config. The
M5 first had Blender 5.3.0 installed, a regular release from November 10, 2026. Blender's LTS
page lists 5.2 LTS (released July 14, 2026) as the first long-term support release of the 5.x
series, with fixes until July 2028. Regular releases get fixes only until the next release,
usually three to four months later.

Changing Blender versions mid-year is expensive: glTF import changes can alter how Onshape GLBs
come in (names, mesh splitting), and Cycles changes alter the look, so spike S9 timings and the
Phase 4 look-parity tuning in `shared/presets/look.json` would need redoing.

## Decision

1. The render queue renders with **Blender 5.2 LTS**. The pin is `PINNED_BLENDER_VERSION` in
   `render-queue/src/renderq/config.py`, the default for `blender_version` in `config.toml`.
2. `blender_path = "auto"` (the default) finds the installed Blender whose version matches the
   pin, among `/Applications/Blender*.app`, `~/Applications/Blender*.app`, and `blender` on PATH.
   So 5.2 LTS can sit next to other Blender versions under any app name.
3. `renderq doctor` fails when the Blender it would use isn't the pinned version, whether none
   matching is installed or an explicit `blender_path` points at another version. `scripts/where.sh` lists every install and
   marks the pinned one.
4. The real-Blender test runs on the pinned version (or on `RENDERQ_TEST_BLENDER`, for the Linux
   CI job, which must download the same 5.2 LTS build).

## Consequences

- Patch releases within 5.2 (5.2.5, 5.2.6, ...) are fine and need no change.
- Moving to the next LTS is a deliberate change: update the pin, rerun the real-Blender test and
  spike S9's timings, and recheck look parity. Do it between school years, not mid-project.
- The first Metal render after installing a new Blender compiles GPU kernels for several minutes.
