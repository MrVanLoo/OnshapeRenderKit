"""Spike S5: what can one FeatureScript evaluation return? (docs/plan.md, Phase 0 spikes)

    uv run --project render-queue python spikes/s5/run_s5.py                        # dry run: the plan
    uv run --project render-queue python spikes/s5/run_s5.py RK-01=<url> RK-02=<url>  # dry run, real links
    uv run --project render-queue python spikes/s5/run_s5.py --live RK-01=<url> ...   # spends calls

POSTs featurescript/dev/S5Probe.fs to /api/partstudios/d/{did}/{wvm}/{wvmid}/e/{eid}/featurescript
through OnshapeClient, one call per Part Studio link. Without `--live` nothing is sent: the same
code runs against a dry-run client and prints the planned calls. With `--live` it asks first
(unless --yes), lowers the client's cap so the run can't pass its budget, writes each raw answer
to <RENDERKIT_HOME>/spikes/s5/, and records a scrubbed cassette per link in fixtures/cassettes/s5/.

Links take the form NAME=URL (or a bare URL). Version links are cached forever, so a rerun is free.
"""

from __future__ import annotations

import argparse
import json
import sys
from collections.abc import Callable, Sequence
from datetime import datetime
from pathlib import Path
from typing import Any

import httpx

from renderq.config import Paths, load_config
from renderq.onshape.client import OnshapeError
from renderq.onshape.fseval import S5_PROBE, FsEvalError, decode_response, evaluate, load_lambda, parse_probe
from renderq.onshape.spike import (
    Target,
    check_hosts,
    describe_plan,
    open_client,
    parse_target,
    placeholder_ref,
    write_cassette,
)

BUDGET = 10
"""docs/plan.md gives S5 about 10 calls: the planned evaluations plus reruns after VERIFY fixes."""

DEFAULT_PLAN = (
    ("RK-01", "single part, Render Material steel"),
    ("RK-02", "swatch board: every Onshape library material name in one answer"),
    ("RK-03", "face appearances, and part D's hand-set parts-list color"),
    ("RK-04", "pivot arm Part Studio: several parts, the join key"),
    ("RK-02-request", "RK-02 with a Render Request: does the variable map come back?"),
)


def default_targets() -> list[Target]:
    return [Target(name, placeholder_ref(i + 1), placeholder=True) for i, (name, _) in enumerate(DEFAULT_PLAN)]


def fmt_part(p: Any) -> str:
    rgb = p.rgb8
    size = (
        "x".join(f"{(hi - lo) * 1000:.1f}" for lo, hi in zip(p.box_min, p.box_max, strict=True)) + " mm"
        if p.box_min and p.box_max
        else "-"
    )
    dens = f"{p.density_g_cm3:.3g} g/cm3" if p.density_g_cm3 is not None else "-"
    tag = json.dumps(p.render_kit) if p.render_kit not in (None, []) else "-"
    return (
        f"  {p.id or '?':<6} {p.name or '?':<24} mat={p.material_name or '-'} ({dens}) "
        f"rgb={rgb or '-'} box={size} renderKit={tag}"
    )


def main(
    argv: Sequence[str] | None = None,
    *,
    transport: httpx.BaseTransport | None = None,
    confirm: Callable[[str], bool] | None = None,
) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("links", nargs="*", help="NAME=URL of a Part Studio (default: the planned fixture list)")
    ap.add_argument("--live", action="store_true", help="Spend calls. Without it, print the plan only")
    ap.add_argument("--yes", action="store_true", help="With --live, don't ask first")
    ap.add_argument("--budget", type=int, default=BUDGET, help=f"Most calls this run may spend (default {BUDGET})")
    ap.add_argument("--probe", type=Path, default=S5_PROBE, help="The evaluation lambda (default S5Probe.fs)")
    ap.add_argument("--no-record", action="store_true", help="Don't write cassettes")
    ap.add_argument("--cassettes", type=Path, help="Cassette folder (default fixtures/cassettes/s5)")
    args = ap.parse_args(argv)

    paths = Paths()
    paths.ensure()
    config = load_config(paths)
    script = load_lambda(args.probe)
    try:
        targets = [parse_target(t, f"link{i + 1}") for i, t in enumerate(args.links)] or default_targets()
        check_hosts(targets, config.api.base_url)
    except ValueError as e:
        print(f"s5: {e}", file=sys.stderr)
        return 2
    if args.live and any(t.placeholder for t in targets):
        print("s5: --live needs real links (NAME=URL); the default plan only has placeholders", file=sys.stderr)
        return 2

    plan = open_client(paths, config, live=False, budget=args.budget, spike="s5")
    for t in targets:
        evaluate(plan.client, t.ref, script, note=f"S5 probe on {t.name}")
    est = plan.client.estimate()
    print(f"S5 plan: {len(targets)} evaluation(s) of {args.probe.name} ({len(script)} characters)")
    for t, line in zip(targets, describe_plan(plan.client.planned), strict=True):
        print(f"{line}  {t.name}{' (placeholder link)' if t.placeholder else ''}")
    print(f"Planned calls: {est.planned} (S5 budget about {BUDGET}; cached version links cost 0)")
    print(f"Budget: {est.used} of {est.cap} used, {est.remaining} left.")
    if est.planned > args.budget or not est.fits:
        print("s5: the plan is over budget; nothing sent", file=sys.stderr)
        return 1
    if not args.live:
        print("Dry run: nothing sent. Add --live (and real links) to spend these calls.")
        return 0

    ask = confirm or (lambda q: input(q).strip().lower() in ("y", "yes"))
    if not args.yes and not ask(f"Spend up to {est.planned} Onshape API calls on S5? [y/N] "):
        print("Nothing sent.")
        return 1

    sc = open_client(paths, config, live=True, budget=args.budget, spike="s5", transport=transport)
    out_dir = paths.root / "spikes" / "s5"
    out_dir.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    results: list[dict[str, Any]] = []
    failures = 0
    try:
        for t in targets:
            used_before = sc.client.used()
            row: dict[str, Any] = {"name": t.name, "link": t.ref.url}
            try:
                raw = evaluate(sc.client, t.ref, script, note=f"S5 probe on {t.name}")
                (out_dir / f"{stamp}-{t.name}.json").write_text(json.dumps(raw, indent=2), encoding="utf-8")
                decoded = decode_response(raw)
                probe = parse_probe(decoded)
                row.update(decoded=decoded, parts=len(probe.parts))
                print(f"{t.name}: {len(probe.parts)} part(s), probe v{probe.probe_version}")
                for p in probe.parts:
                    print(fmt_part(p))
                print(f"  renderKit_request: {json.dumps(probe.request)}")
            except (OnshapeError, FsEvalError) as e:
                failures += 1
                row["error"] = str(e)
                print(f"{t.name}: FAILED {e}", file=sys.stderr)
            row["calls"] = sc.client.used() - used_before
            if not args.no_record:
                c = write_cassette(sc, "s5", t.name, f"S5 probe on {t.name}", args.cassettes)
                row["cassette"] = str(c) if c else None
            results.append(row)
    finally:
        sc.close()
    summary = out_dir / f"s5-results-{stamp}.json"
    summary.write_text(json.dumps({"probe": args.probe.name, "results": results}, indent=2), encoding="utf-8")
    print(f"Spent {sum(r['calls'] for r in results)} call(s). Results: {summary}")
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main())
