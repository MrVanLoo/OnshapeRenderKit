# ADR 0006: Support Chrome only, for now

Date: 2026-11-28. Status: accepted (Bill).

## Context

The plan and CLAUDE.md said students use Safari and Chrome on M4 MacBook Airs, that Safari is the
default on student Macs, and that no booth work is done until both pass. That meant every booth
change needed a by-hand Safari check, and spike S8 needed a full Safari run on top of Chrome.

Bill: students use **Chrome** by default. S8's Chrome run (2026-11-28) gave the numbers the booth
needs, including WebGPU, which Chrome supports on the student Macs.

## Decision

1. The booth supports **Chrome on macOS**. Booth work is done when it passes in Chrome. Safari is
   dropped for now: no by-hand Safari checks, and S8 needs no Safari run.
2. S8's decisions (renderer, targets, material features, BVH worker) are made from the Chrome
   numbers.
3. CI's Playwright WebKit jobs stay for now as a cheap engine check (about 5 minutes a run), but
   a WebKit failure is a regression to look at, not a release blocker. Dropping them is a later
   call.
4. The student handout tells students to use Chrome.

## Consequences

- Less testing for every booth change, and S8 can close.
- The booth may break in Safari without anyone noticing. A student who opens it in Safari gets
  no promise that it works; the handout says to use Chrome.
- If Safari support comes back (another school, a policy change, or Chrome becoming unavailable),
  revisit this ADR: rerun S8 in Safari and add Safari back to the acceptance criteria.
- WebGPU becomes a realistic choice for the booth's renderer, because only Chrome's WebGPU has to
  work.
