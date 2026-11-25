"""Spike S4: the cheapest reliable export for a link (docs/plan.md, Phase 0 spikes).

    uv run --project render-queue python spikes/s4/run_s4.py                       # dry run: the plan
    uv run --project render-queue python spikes/s4/run_s4.py \\
        --partstudio RK-01=<url> --partstudio RK-04-studio=<url> --assembly RK-04-assembly=<url>
    uv run --project render-queue python spikes/s4/run_s4.py --live ...            # spends calls

Compares the export methods plan.md names, per fixture link:

  gltf         synchronous glTF export: GET /api/{partstudios|assemblies}/d/../e/{eid}/gltf (307 + download)
  translation  asynchronous translation: POST .../translations, poll /api/translations/{tid} with the
               client's 5, 10, 20, 40 s backoff, then GET /api/documents/d/{did}/externaldata/{fid}
  tessellated  tessellated faces, as glinscott/onshape_exporter builds a model: GET .../tessellatedfaces
               and GET /api/parts/d/../e/{eid} per Part Studio; an assembly first reads its definition
               to find its Part Studios, including linked documents and Standard Content

A workspace link is pinned to its current microversion first (one call per document), so every
later call addresses an immutable microversion and a rerun comes from the cache for free.

Without `--live` nothing is sent: the same code runs against a dry-run OnshapeClient and prints
each method's planned call count. With `--live` it asks first (unless --yes), lowers the client's
cap so the run can't pass `--budget`, measures calls (from the ledger), bytes, names kept, and
failures, saves downloads under <RENDERKIT_HOME>/spikes/s4/, and records scrubbed cassettes in
fixtures/cassettes/s4/ (bodies too big or binary for git are left out, with their size and SHA-256).
"""

from __future__ import annotations

import argparse
import json
import struct
import sys
import time
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any

import httpx

from renderq.config import Paths, load_config
from renderq.onshape.client import OnshapeClient, OnshapeError, PlannedCall
from renderq.onshape.links import DocRef, ElementKind
from renderq.onshape.spike import (
    SpikeClient,
    Target,
    check_hosts,
    open_client,
    parse_target,
    placeholder_ref,
    write_cassette,
)

BUDGET = 40
"""docs/plan.md gives S4 about 40 calls."""
METHODS = ("gltf", "translation", "tessellated")
EXPECTED_POLLS = 3
"""Dry-run guess for translation polls (5 + 10 + 20 s). The live run measures the real number."""
ASSEMBLY_STUDIOS = 3
"""Dry-run guess for an assembly's Part Studios: RK-04's own, the linked standoff, and Standard Content."""

GLB_MAGIC = 0x46546C67
PLACEHOLDER_FID = "f" * 24
PLACEHOLDER_TID = "c" * 24


@dataclass
class Model:
    target: Target
    kind: ElementKind
    methods: tuple[str, ...]

    @property
    def api_kind(self) -> str:
        return "assemblies" if self.kind is ElementKind.ASSEMBLY else "partstudios"


@dataclass
class Outcome:
    model: str
    method: str
    planned: int = 0
    calls: int = 0
    bytes: int = 0
    seconds: float = 0.0
    names: list[str] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)
    error: str | None = None
    saved: str | None = None
    cassette: str | None = None


def default_models() -> list[Model]:
    rk01 = placeholder_ref(1)
    rk04_studio = placeholder_ref(4)
    rk04_asm = DocRef(rk04_studio.did, "w", rk04_studio.wvmid, "04" + "a" * 22, rk04_studio.host)
    return [
        Model(Target("RK-01", rk01, True), ElementKind.PART_STUDIO, METHODS),
        Model(Target("RK-04-studio", rk04_studio, True), ElementKind.PART_STUDIO, ("gltf", "tessellated")),
        Model(Target("RK-04-assembly", rk04_asm, True), ElementKind.ASSEMBLY, METHODS),
    ]


# -- pinning ----------------------------------------------------------------------------------


def pin(client: OnshapeClient, ref: DocRef, pins: dict[tuple[str, str], str]) -> DocRef:
    """A workspace link becomes its current microversion (one call per document workspace)."""
    if ref.wvm != "w":
        return ref
    key = (ref.did, ref.wvmid)
    if key not in pins:
        # VERIFY: the answer is {"microversion": "<24 hex>"}.
        data = client.get_json(f"/api/documents/d/{ref.did}/w/{ref.wvmid}/currentmicroversion", note="pin microversion")
        mid = data.get("microversion") if isinstance(data, dict) else None
        pins[key] = str(mid) if mid else "0" * 24
    return DocRef(ref.did, "m", pins[key], ref.eid, ref.host, ref.kind)


# -- methods ----------------------------------------------------------------------------------


def run_gltf(client: OnshapeClient, model: Model, ref: DocRef, out: Outcome) -> bytes:
    # VERIFY: the Accept type picks GLB over glTF JSON, and the endpoint answers 307 to a download URL.
    # VERIFY: parameter names (outputFaceAppearances) on both the Part Studio and the assembly endpoint.
    resp = client.request(
        "GET",
        ref.api_path(model.api_kind, "/gltf"),
        params={"outputFaceAppearances": True},
        accept="model/gltf-binary",
        expected_hops=2,
        note=f"sync glTF export ({model.api_kind})",
    )
    return resp.content


def run_translation(client: OnshapeClient, model: Model, link: DocRef, out: Outcome) -> bytes:
    # VERIFY: translations are addressed by workspace or version (wv), not microversion, so this uses
    # the link as given. VERIFY: formatName "GLTF" and storeInDocument false give a downloadable GLB.
    ref = link
    started = client.post_json(
        ref.api_path(model.api_kind, "/translations"),
        {"formatName": "GLTF", "storeInDocument": False, "flattenAssemblies": False},
        note="start async translation",
    )
    tid = str(started.get("id")) if isinstance(started, dict) and started.get("id") else PLACEHOLDER_TID
    if client.dry_run:
        for _ in range(EXPECTED_POLLS):
            client.request("GET", f"/api/translations/{tid}", note="translation poll (estimate)")
        fids = [PLACEHOLDER_FID]
    else:
        state = client.poll_translation(tid)
        fids = [str(f) for f in state.get("resultExternalDataIds") or []]
        out.notes.append(f"translation finished; {len(fids)} result file(s)")
        if not fids:
            raise OnshapeError("translation DONE without resultExternalDataIds")
    # VERIFY: externaldata answers with the file (or a 307 to it); expected_hops=2 reserves the worst case.
    resp = client.request(
        "GET",
        f"/api/documents/d/{ref.did}/externaldata/{fids[0]}",
        accept="application/octet-stream",
        expected_hops=2,
        note="download translation result",
    )
    return resp.content


TESS_PARAMS: dict[str, str | int | bool] = {
    # VERIFY: names and defaults of the tessellatedfaces options.
    "outputFaceAppearances": True,
    "outputVertexNormals": True,
    "outputFacetNormals": False,
    "outputTextureCoordinates": False,
    "outputIndexTable": False,
}


def tessellate_studio(client: OnshapeClient, ref: DocRef, label: str, out: Outcome) -> int:
    faces = client.request(
        "GET", ref.api_path("partstudios", "/tessellatedfaces"), params=TESS_PARAMS, note=f"tessellated faces {label}"
    )
    parts = client.request("GET", ref.api_path("parts", ""), note=f"parts list {label}")
    data = parts.json()
    if isinstance(data, list):
        out.names += [str(p.get("name")) for p in data if isinstance(p, dict) and p.get("name")]
    return len(faces.content) + len(parts.content)


def assembly_studios(definition: Any) -> list[DocRef]:
    """Unique Part Studios an assembly definition references (VERIFY the field names)."""
    found: dict[tuple[str, str, str], DocRef] = {}
    if not isinstance(definition, dict):
        return []
    for p in definition.get("parts") or []:
        if not isinstance(p, dict):
            continue
        did, mid, eid = p.get("documentId"), p.get("documentMicroversion"), p.get("elementId")
        if isinstance(did, str) and isinstance(mid, str) and isinstance(eid, str):
            found.setdefault((did, mid, eid), DocRef(did, "m", mid, eid, kind=ElementKind.PART_STUDIO))
    return list(found.values())


def run_tessellated(client: OnshapeClient, model: Model, ref: DocRef, out: Outcome) -> bytes:
    if model.kind is not ElementKind.ASSEMBLY:
        out.bytes = tessellate_studio(client, ref, model.target.name, out)
        return b""
    definition = client.request("GET", ref.api_path("assemblies", ""), note="assembly definition")
    studios = assembly_studios(definition.json())
    if client.dry_run:
        studios = [placeholder_ref(90 + i) for i in range(ASSEMBLY_STUDIOS)]
    out.bytes = len(definition.content)
    out.notes.append(f"{len(studios)} Part Studio(s) referenced")
    for i, studio in enumerate(studios):
        linked = studio.did != ref.did
        try:
            out.bytes += tessellate_studio(client, studio, f"{model.target.name} studio {i + 1}", out)
        except OnshapeError as e:
            # The linked-document question: Standard Content and other documents may refuse.
            out.notes.append(f"studio {i + 1} ({'linked' if linked else 'same document'}) failed: {e}")
    return b""


RUNNERS: dict[str, Callable[[OnshapeClient, Model, DocRef, Outcome], bytes]] = {
    "gltf": run_gltf,
    "translation": run_translation,
    "tessellated": run_tessellated,
}


# -- measuring --------------------------------------------------------------------------------


def glb_node_names(blob: bytes) -> list[str] | None:
    if len(blob) < 20 or struct.unpack_from("<I", blob)[0] != GLB_MAGIC:
        return None
    chunk_len = struct.unpack_from("<I", blob, 12)[0]
    gltf = json.loads(blob[20 : 20 + chunk_len].decode("utf-8"))
    return [str(n["name"]) for n in gltf.get("nodes", []) if "name" in n]


def run_one(
    sc: SpikeClient, model: Model, method: str, pins: dict[tuple[str, str], str], out_dir: Path | None, stamp: str
) -> Outcome:
    client = sc.client
    out = Outcome(model.target.name, method)
    used_before, planned_before, t0 = client.used(), len(client.planned), time.monotonic()
    try:
        ref = model.target.ref if method == "translation" else pin(client, model.target.ref, pins)
        blob = RUNNERS[method](client, model, ref, out)
        if blob:
            out.bytes = len(blob)
            names = glb_node_names(blob)
            out.names = names if names is not None else out.names
            if names is None:
                out.notes.append("download is not a GLB")
            if out_dir is not None:
                path = out_dir / f"{stamp}-{model.target.name}-{method}.glb"
                path.write_bytes(blob)
                out.saved = str(path)
    except OnshapeError as e:
        out.error = str(e)
    out.seconds = round(time.monotonic() - t0, 2)
    out.calls = client.used() - used_before
    out.planned = sum(c.hops for c in client.planned[planned_before:])
    return out


def plan_models(sc: SpikeClient, models: list[Model]) -> list[Outcome]:
    pins: dict[tuple[str, str], str] = {}
    return [run_one(sc, m, method, pins, None, "") for m in models for method in m.methods]


def print_plan(outcomes: list[Outcome], planned_calls: list[PlannedCall]) -> None:
    print(f"{'model':<18} {'method':<12} calls")
    for o in outcomes:
        print(f"{o.model:<18} {o.method:<12} {o.planned:>5}")
    print("\nBy method (pin calls go to the first method that needs a document):")
    for method in METHODS:
        n = sum(o.planned for o in outcomes if o.method == method)
        if n:
            print(f"  {method:<12} {n:>4}")
    print("\nEvery planned call:")
    for c in planned_calls:
        print(f"  {c.hops}  {c.method:<5} {c.endpoint}  ({c.note})")


# -- main -------------------------------------------------------------------------------------


def parse_models(args: argparse.Namespace) -> list[Model]:
    methods = tuple(args.methods.split(",")) if args.methods else METHODS
    unknown = set(methods) - set(METHODS)
    if unknown:
        raise ValueError(f"unknown method(s) {', '.join(sorted(unknown))}; choose from {', '.join(METHODS)}")
    models = [
        Model(parse_target(t, f"studio{i + 1}"), ElementKind.PART_STUDIO, methods)
        for i, t in enumerate(args.partstudio or [])
    ]
    models += [
        Model(parse_target(t, f"assembly{i + 1}"), ElementKind.ASSEMBLY, methods)
        for i, t in enumerate(args.assembly or [])
    ]
    if not models:
        models = [Model(m.target, m.kind, tuple(x for x in m.methods if x in methods)) for m in default_models()]
    return models


def main(
    argv: Sequence[str] | None = None,
    *,
    transport: httpx.BaseTransport | None = None,
    confirm: Callable[[str], bool] | None = None,
) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--partstudio", action="append", metavar="NAME=URL", help="A Part Studio link; repeat")
    ap.add_argument("--assembly", action="append", metavar="NAME=URL", help="An assembly link; repeat")
    ap.add_argument("--methods", help=f"Comma list from {','.join(METHODS)} (default all)")
    ap.add_argument("--live", action="store_true", help="Spend calls. Without it, print the plan only")
    ap.add_argument("--yes", action="store_true", help="With --live, don't ask first")
    ap.add_argument("--budget", type=int, default=BUDGET, help=f"Most calls this run may spend (default {BUDGET})")
    ap.add_argument("--no-record", action="store_true", help="Don't write cassettes")
    ap.add_argument("--cassettes", type=Path, help="Cassette folder (default fixtures/cassettes/s4)")
    args = ap.parse_args(argv)

    paths = Paths()
    paths.ensure()
    config = load_config(paths)
    try:
        models = parse_models(args)
        check_hosts([m.target for m in models], config.api.base_url)
    except ValueError as e:
        print(f"s4: {e}", file=sys.stderr)
        return 2
    if args.live and any(m.target.placeholder for m in models):
        print("s4: --live needs real links (--partstudio/--assembly NAME=URL)", file=sys.stderr)
        return 2

    plan = open_client(paths, config, live=False, budget=args.budget, spike="s4")
    planned = plan_models(plan, models)
    est = plan.client.estimate()
    placeholder = any(m.target.placeholder for m in models)
    print("S4 plan" + (" (placeholder links for RK-01 and RK-04)" if placeholder else "") + ":")
    print_plan(planned, plan.client.planned)
    print(
        f"\nPlanned calls: {est.planned} (S4 budget about {BUDGET}; translation polls and assembly studios are guesses)"
    )
    print(f"Budget: {est.used} of {est.cap} used, {est.remaining} left.")
    if est.planned > args.budget or not est.fits:
        print("s4: the plan is over budget; nothing sent", file=sys.stderr)
        return 1
    if not args.live:
        print("Dry run: nothing sent. Add --live (and real links) to spend these calls.")
        return 0

    ask = confirm or (lambda q: input(q).strip().lower() in ("y", "yes"))
    if not args.yes and not ask(f"Spend up to {args.budget} Onshape API calls on S4 (planned {est.planned})? [y/N] "):
        print("Nothing sent.")
        return 1

    sc = open_client(paths, config, live=True, budget=args.budget, spike="s4", transport=transport)
    out_dir = paths.root / "spikes" / "s4"
    out_dir.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    pins: dict[tuple[str, str], str] = {}
    planned_by = {(o.model, o.method): o.planned for o in planned}
    results: list[Outcome] = []
    try:
        for m in models:
            for method in m.methods:
                o = run_one(sc, m, method, pins, out_dir, stamp)
                o.planned = planned_by.get((o.model, o.method), 0)
                if not args.no_record:
                    c = write_cassette(
                        sc, "s4", f"{m.target.name}-{method}", f"S4 {method} on {m.target.name}", args.cassettes
                    )
                    o.cassette = str(c) if c else None
                results.append(o)
                status = "FAILED " + (o.error or "") if o.error else "ok"
                head = f"{o.model:<18} {o.method:<12} calls {o.calls:>3} (planned {o.planned:>2})"
                print(f"{head}  {o.bytes:>10} B  {o.seconds:>6.1f} s  {status}")
                for n in o.notes:
                    print(f"    {n}")
    finally:
        sc.close()
    summary = out_dir / f"s4-results-{stamp}.json"
    summary.write_text(
        json.dumps({"planned": est.planned, "results": [o.__dict__ for o in results]}, indent=2), encoding="utf-8"
    )
    print(f"Spent {sum(o.calls for o in results)} call(s) (planned {est.planned}). Results: {summary}")
    return 1 if any(o.error for o in results) else 0


if __name__ == "__main__":
    sys.exit(main())
