"""renderq command line."""

from __future__ import annotations

import re
import shutil
from pathlib import Path
from typing import Annotated
from urllib.parse import urlparse

import keyring.errors
import typer

from renderq.config import Config, Paths, load_config
from renderq.doctor import FAIL, run_doctor
from renderq.estimate import RunEstimate, estimate_job, fmt_duration, needs_confirm
from renderq.models import BACKGROUNDS, JobSpec, JobStatus, LinkRef, Sidecar
from renderq.onshape import make_client, make_ledger
from renderq.onshape.client import plan_link_job
from renderq.onshape.keys import ApiKeys, delete_keys, store_keys
from renderq.onshape.links import DocRef, parse_link
from renderq.pipeline import Pipeline, StageError, job_age_cutoff
from renderq.presets import Presets, load_presets
from renderq.queue import JobQueue
from renderq.scene import RUN_PRESETS

app = typer.Typer(
    help="Render Kit render queue: GLBs and Onshape links to Blender Cycles renders.", no_args_is_help=True
)

DEFAULT_VIEWS = ["hero", "front", "iso"]


class Ctx:
    def __init__(self) -> None:
        self.paths = Paths()
        self.paths.ensure()
        self.config: Config = load_config(self.paths)
        self._presets: Presets | None = None
        self._queue: JobQueue | None = None

    @property
    def presets(self) -> Presets:
        if self._presets is None:
            self._presets = load_presets(Path(self.config.shared_dir))
        return self._presets

    @property
    def queue(self) -> JobQueue:
        if self._queue is None:
            self._queue = JobQueue(self.paths.queue_db)
        return self._queue


def fail(msg: str) -> typer.Exit:
    typer.secho(msg, fg=typer.colors.RED, err=True)
    return typer.Exit(1)


# -- doctor -----------------------------------------------------------------------------------


@app.command()
def doctor() -> None:
    """Check Blender, the Metal GPU, ffmpeg, the Onshape key, fetched assets, and the API budget."""
    ctx = Ctx()
    typer.echo(f"RenderKit home: {ctx.paths.root}")
    failed = False
    for c in run_doctor(ctx.paths, ctx.config):
        color = {"ok": typer.colors.GREEN, "warn": typer.colors.YELLOW}.get(c.status, typer.colors.RED)
        typer.echo(typer.style(f"[{c.status:>4}] ", fg=color) + f"{c.name}: {c.detail}")
        failed |= c.status == FAIL
    if failed:
        raise typer.Exit(1)


# -- intake -----------------------------------------------------------------------------------


_SIDECAR = ".renderbooth.json"
# Browsers add " (1)", " (2)", … when a file of the same name is already in Downloads.
_DUPLICATE_SUFFIX = re.compile(r" \(\d+\)$")


def _base_stem(stem: str) -> str:
    return _DUPLICATE_SUFFIX.sub("", stem)


def find_sidecar(glb: Path, single_in_folder: bool) -> Path | None:
    """The booth names a setup file after its GLB (Name.glb -> Name.renderbooth.json).

    Exact names win. Next, a browser's duplicate suffix on either file is ignored
    ("Name (1).renderbooth.json" pairs with "Name.glb"), but only when exactly one setup file
    matches that way. Last, a folder with one GLB pairs with its only setup file.
    """
    for cand in (glb.with_suffix(_SIDECAR), glb.with_name(glb.name + _SIDECAR)):
        if cand.is_file():
            return cand
    base = _base_stem(glb.stem)
    near = [
        p
        for p in sorted(glb.parent.glob("*" + _SIDECAR))
        if p.is_file() and _base_stem(p.name[: -len(_SIDECAR)]) == base
    ]
    if len(near) == 1:
        return near[0]
    if single_in_folder:
        loose = sorted(glb.parent.glob("*.renderbooth.json")) + [glb.parent / ".renderbooth.json"]
        loose = [p for p in loose if p.is_file()]
        if len(loose) == 1:
            return loose[0]
    return None


def spec_for_glb(
    glb: Path,
    presets: Presets,
    *,
    views: list[str] | None,
    env: str | None,
    output: str | None,
    quality: str | None,
    turntable: bool,
    class_name: str | None,
    student: str | None,
    single_in_folder: bool,
    background: str | None = None,
    fstop: float | None = None,
    ground_shadow: bool | None = None,
) -> JobSpec:
    """Flags beat the sidecar, and the sidecar beats the presets' defaults."""
    sidecar_path = find_sidecar(glb, single_in_folder)
    sc = Sidecar.load(sidecar_path) if sidecar_path else Sidecar()
    sc_env = sc.environment
    sc_out = sc.output
    sc_dof = sc.camera.dof if sc.camera else None
    if background is not None and background not in BACKGROUNDS:
        raise ValueError(f"unknown background {background!r}; choose from {', '.join(BACKGROUNDS)}")
    if fstop is not None and not (0 <= fstop < float("inf")):
        raise ValueError(f"--fstop must be a positive number (0 turns depth of field off), got {fstop}")
    sc_background = sc_env.background if sc_env and sc_env.background else "sweep"
    bg = background or sc_background
    # job.json keeps one `shadowCatcher` key: the ground shadow for a transparent job, the sweep
    # catcher otherwise. The sidecar keeps them apart (`groundShadow`, `shadowCatcher`).
    shadow: bool | None
    if bg == "transparent":
        shadow = ground_shadow if ground_shadow is not None else (sc_env.keep_ground_shadow() if sc_env else True)
    else:
        shadow = sc_env.sweep_shadow_catcher() if sc_env else None
    dof_fstop = sc_dof.f_stop if sc_dof and sc_dof.enabled else None
    if fstop is not None:
        dof_fstop = fstop or None
    focus_point = sc_dof.focus_point if sc_dof and dof_fstop is not None else None
    spec = JobSpec(
        source=str(glb.resolve()),
        kind="glb",
        student=student or glb.stem,
        class_name=class_name or "unsorted",
        views=views or DEFAULT_VIEWS,
        environment=env or (sc_env.id if sc_env and sc_env.id else presets.default_environment),
        output=output or (sc_out.id if sc_out and sc_out.id else presets.default_output),
        quality=quality or (sc_out.quality if sc_out and sc_out.quality else "good"),
        turntable=turntable,
        overrides=sc.overrides,
        camera=sc.camera.model_copy(update={"dof": None}) if sc.camera else None,
        env_rotation_deg=sc_env.rotation_deg if sc_env else None,
        backdrop_enabled=sc_env.backdrop.enabled if sc_env and sc_env.backdrop else None,
        backdrop_rgb=sc_env.backdrop.rgb if sc_env and sc_env.backdrop else None,
        shadow_catcher=shadow,
        background=bg,
        dof_fstop=dof_fstop,
        dof_focus_point=focus_point,
        sidecar=str(sidecar_path.resolve()) if sidecar_path else None,
    )
    validate_spec(spec, presets)
    return spec


def validate_spec(spec: JobSpec, presets: Presets) -> None:
    for v in spec.views:
        presets.view(v)
    if spec.camera and spec.camera.view:
        presets.view(spec.camera.view)
    presets.environment(spec.environment)
    out = presets.output(spec.output)
    if "queue" not in out.consumers or out.turntable or out.ci:
        raise ValueError(f"output {spec.output!r} is not a still output for the queue")
    presets.quality_samples(spec.quality)


@app.command("add-glb")
def add_glb(
    path: Annotated[Path, typer.Argument(help="A .glb file, or a folder searched for .glb files")],
    view: Annotated[list[str] | None, typer.Option("--view", "-v", help="View id; repeat for more")] = None,
    env: Annotated[str | None, typer.Option("--env", help="Environment id")] = None,
    output: Annotated[str | None, typer.Option("--output", help="Output id")] = None,
    quality: Annotated[str | None, typer.Option("--quality", help="draft, good, or final")] = None,
    turntable: Annotated[bool, typer.Option("--turntable", help="Also render a turntable MP4")] = False,
    class_name: Annotated[str | None, typer.Option("--class", help="Class name for the outbox")] = None,
    student: Annotated[str | None, typer.Option("--student", help="Student name (default: file name)")] = None,
    background: Annotated[
        str | None,
        typer.Option("--background", help="sweep, or transparent (RGBA PNG stills; turntables keep the sweep)"),
    ] = None,
    ground_shadow: Annotated[
        bool | None,
        typer.Option(
            "--ground-shadow/--no-ground-shadow",
            help="With a transparent background, keep the ground shadow (sidecar groundShadow)",
        ),
    ] = None,
    fstop: Annotated[
        float | None,
        typer.Option("--fstop", help="Depth of field for stills at this f-stop (0 turns it off)"),
    ] = None,
) -> None:
    """Queue GLB files. Zero API calls. Settings come from flags, then a .renderbooth.json sidecar."""
    ctx = Ctx()
    if path.is_dir():
        files = sorted(p for p in path.rglob("*") if p.suffix.lower() == ".glb" and p.is_file())
    elif path.is_file():
        files = [path]
    else:
        raise fail(f"not found: {path}")
    if not files:
        raise fail(f"no .glb files in {path}")
    for glb in files:
        single = sum(1 for p in glb.parent.iterdir() if p.suffix.lower() == ".glb") == 1
        try:
            spec = spec_for_glb(
                glb,
                ctx.presets,
                views=view,
                env=env,
                output=output,
                quality=quality,
                turntable=turntable,
                class_name=class_name,
                student=student,
                single_in_folder=single,
                background=background,
                fstop=fstop,
                ground_shadow=ground_shadow,
            )
        except ValueError as e:
            raise fail(f"{glb.name}: {e}") from e
        job = ctx.queue.add(spec)
        side = f" (sidecar {Path(spec.sidecar).name})" if spec.sidecar else ""
        typer.echo(f"queued job {job.id}: {glb.name} for {spec.student}{side}")


def link_spec(ref: DocRef, presets: Presets, *, student: str | None, class_name: str | None) -> JobSpec:
    """A link job's spec. Views and look are the presets' defaults until the Phase 5b fetch reads
    the Render Request, which replaces them."""
    return JobSpec(
        source=ref.url,
        kind="link",
        link=LinkRef(did=ref.did, wvm=ref.wvm, wvmid=ref.wvmid, eid=ref.eid, host=ref.host, kind=ref.kind.value),
        student=student or "unnamed",
        class_name=class_name or "unsorted",
        views=list(DEFAULT_VIEWS),
        environment=presets.default_environment,
        output=presets.default_output,
        quality="good",
    )


_CAD_HOSTS = {"cad.onshape.com", "onshape.com", "www.onshape.com"}


def check_link_host(ref: DocRef, base_url: str) -> None:
    """Calls go to `[api] base_url`, never to the link's host, so an enterprise link needs a matching base_url."""
    if ref.host is None:
        return
    api_host = (urlparse(base_url).hostname or "").lower()
    same = ref.host == api_host or (ref.host in _CAD_HOSTS and api_host in _CAD_HOSTS)
    if not same:
        raise ValueError(
            f"the link is on {ref.host}, but API calls go to {base_url}. "
            f'For that Onshape, set base_url = "https://{ref.host}" under [api] in config.toml'
        )


def queue_links(
    ctx: Ctx,
    links: list[tuple[DocRef, str | None]],
    *,
    class_name: str | None,
    dry_run: bool,
    deliver: bool,
    show_calls: bool,
) -> None:
    """Estimate the calls the Phase 5b fetch will spend, then queue the links. Makes no calls."""
    for ref, _ in links:
        check_link_host(ref, ctx.config.api.base_url)
    client = make_client(ctx.paths, ctx.config, dry_run=True)
    est = client.rehearse(call for ref, _ in links for call in plan_link_job(ref, deliver=deliver))
    if show_calls:
        typer.echo("Planned calls for the Phase 5b fetch (placeholder until spike S4):")
        for c in client.planned:
            typer.echo(f"  {c.hops}  {c.method:<5} {c.endpoint}  ({c.note})")
    per_job = est.planned / len(links)
    typer.echo(f"{len(links)} link(s), about {per_job:g} API calls each (placeholder until spike S4)")
    typer.echo(f"Estimated calls: {est.planned}. Budget: {est.used} of {est.cap} used, {est.remaining} left.")
    if not est.fits:
        raise fail("That would pass the cap. Nothing queued.")
    if dry_run:
        typer.echo("Dry run: nothing queued.")
        return
    waiting = {j.spec.source: j.id for j in ctx.queue.jobs(JobStatus.NEEDS_FETCH)}
    for ref, student in links:
        if ref.url in waiting:
            typer.echo(f"already queued as job {waiting[ref.url]}: {ref.url}")
            continue
        job = ctx.queue.add(
            link_spec(ref, ctx.presets, student=student, class_name=class_name), status=JobStatus.NEEDS_FETCH
        )
        waiting[ref.url] = job.id
        typer.echo(f"queued job {job.id}: {ref.describe()} for {job.spec.student} [{job.status.value}]")
    typer.echo("No API calls were made. Phase 5b fetches these links and asks before spending calls.")


@app.command()
def add(
    url: Annotated[str, typer.Argument(help="Onshape Part Studio or assembly link")],
    student: Annotated[str | None, typer.Option("--student", help="Student name for the outbox")] = None,
    class_name: Annotated[str | None, typer.Option("--class", help="Class name for the outbox")] = None,
    dry_run: Annotated[bool, typer.Option("--dry-run", help="Print the API-call estimate and stop")] = False,
    deliver: Annotated[bool, typer.Option("--deliver", help="Include Onshape delivery uploads (S6)")] = False,
) -> None:
    """Queue an Onshape link (link road). Zero API calls now: it waits as "needs fetch (Phase 5b)"."""
    ctx = Ctx()
    try:
        ref = parse_link(url)
        queue_links(ctx, [(ref, student)], class_name=class_name, dry_run=dry_run, deliver=deliver, show_calls=True)
    except ValueError as e:
        raise fail(str(e)) from e


def read_batch(file: Path) -> list[tuple[DocRef, str | None]]:
    """`<link> [student name]` per line; blank lines and # comments are skipped."""
    out: list[tuple[DocRef, str | None]] = []
    for n, raw in enumerate(file.read_text(encoding="utf-8").splitlines(), 1):
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        link, _, student = line.partition(" ")
        try:
            out.append((parse_link(link), student.strip() or None))
        except ValueError as e:
            raise ValueError(f"line {n}: {e}") from e
    return out


@app.command("add-batch")
def add_batch(
    file: Annotated[Path, typer.Argument(help="Text file: one link per line, optional student name")],
    class_name: Annotated[str | None, typer.Option("--class", help="Class name for the outbox")] = None,
    dry_run: Annotated[bool, typer.Option("--dry-run", help="Print the API-call estimate and stop")] = False,
    deliver: Annotated[bool, typer.Option("--deliver", help="Include Onshape delivery uploads (S6)")] = False,
    yes: Annotated[bool, typer.Option("--yes", "-y", hidden=True, help="Kept for scripts; nothing is asked")] = False,
) -> None:
    """Queue many Onshape links after an API-call estimate. Makes no calls itself."""
    ctx = Ctx()
    try:
        links = read_batch(file)
    except (OSError, ValueError) as e:
        raise fail(f"{file}: {e}") from e
    if not links:
        raise fail(f"no links in {file}")
    try:
        queue_links(ctx, links, class_name=class_name, dry_run=dry_run, deliver=deliver, show_calls=False)
    except ValueError as e:
        raise fail(f"{file}: {e}") from e


# -- run --------------------------------------------------------------------------------------


@app.command()
def run(
    max_jobs: Annotated[int | None, typer.Option("--max", help="Process at most N jobs")] = None,
    dry_run: Annotated[bool, typer.Option("--dry-run", help="Print the estimate and stop")] = False,
    preset: Annotated[str | None, typer.Option("--preset", help=f"Run preset: {', '.join(RUN_PRESETS)}")] = None,
    yes: Annotated[bool, typer.Option("--yes", "-y", help="Don't ask before long or turntable batches")] = False,
) -> None:
    """Render queued jobs, one at a time."""
    ctx = Ctx()
    if preset is not None and preset not in RUN_PRESETS:
        raise fail(f"unknown preset {preset!r}; choose from {', '.join(RUN_PRESETS)}")
    recovered = ctx.queue.recover_stale()
    if recovered:
        typer.echo(f"{recovered} interrupted job(s) put back in the queue")
    jobs = ctx.queue.pending(max_jobs)
    if not jobs:
        typer.echo("nothing queued")
        return
    est = RunEstimate([estimate_job(j.spec, ctx.presets, ctx.config.estimate, j.id, preset) for j in jobs])
    typer.echo("Estimated render time (from spike S9 on the M5; see docs/spikes/S9.md):")
    for e in est.jobs:
        tt = (
            f", turntable {e.turntable_frames} frames {fmt_duration(e.turntable_seconds)}" if e.turntable_frames else ""
        )
        typer.echo(f"  job {e.job_id}: {e.views} view(s) {fmt_duration(e.view_seconds)}{tt}")
    typer.echo(f"  total: {fmt_duration(est.total)}")
    if dry_run:
        return
    if needs_confirm(est, ctx.config.estimate) and not yes:
        if not typer.confirm("Start this batch?", default=False):
            raise typer.Exit(1)
    pipe = Pipeline(ctx.paths, ctx.config, ctx.presets, ctx.queue, run_preset=preset, echo=typer.echo)
    failures = 0
    for job in jobs:
        typer.echo(f"job {job.id}: {Path(job.spec.source).name} ({job.spec.student})")
        try:
            out = pipe.run_job(job)
        except StageError as e:
            failures += 1
            typer.secho(f"  {e}", fg=typer.colors.RED)
            continue
        typer.echo(f"  done: {out}")
    if failures:
        raise typer.Exit(1)


# -- status, retry, purge ---------------------------------------------------------------------


@app.command()
def status(all_jobs: Annotated[bool, typer.Option("--all", help="Include finished jobs")] = False) -> None:
    """List jobs."""
    ctx = Ctx()
    jobs = ctx.queue.jobs()
    if not all_jobs:
        jobs = [j for j in jobs if j.status != JobStatus.DONE]
    if not jobs:
        typer.echo("no jobs" if all_jobs else "no open jobs (use --all to see finished ones)")
        return
    for j in jobs:
        name = j.spec.source if j.spec.kind == "link" else Path(j.spec.source).name
        line = f"{j.id:>5}  {j.status.value:<7} {j.last_stage or '-':<8} {j.spec.student}  {name}"
        if j.spec.turntable:
            line += "  +turntable"
        typer.echo(line)
        if j.error:
            typer.echo(f"         error: {j.error}")
    counts = {s: sum(1 for j in ctx.queue.jobs() if j.status == s) for s in JobStatus}
    typer.echo("  ".join(f"{s.value}: {n}" for s, n in counts.items()))


@app.command()
def retry(job_id: Annotated[int, typer.Argument(help="Job id")]) -> None:
    """Queue a failed job again. It resumes at its first unfinished stage."""
    ctx = Ctx()
    try:
        job = ctx.queue.retry(job_id)
    except (KeyError, ValueError) as e:
        raise fail(str(e)) from e
    typer.echo(f"job {job.id} queued again (last finished stage: {job.last_stage or 'none'})")


def parse_days(text: str) -> int:
    m = re.fullmatch(r"(\d+)d?", text.strip())
    if not m:
        raise typer.BadParameter("use a number of days, like 120d")
    return int(m.group(1))


@app.command()
def purge(
    older_than: Annotated[str, typer.Option("--older-than", help="Age in days, like 120d")],
    yes: Annotated[bool, typer.Option("--yes", "-y", help="Don't ask")] = False,
) -> None:
    """Delete old jobs: their folders, copied GLBs, renders, and outbox folders. The API ledger stays."""
    ctx = Ctx()
    days = parse_days(older_than)
    old = [j for j in ctx.queue.older_than(job_age_cutoff(days)) if j.status != JobStatus.RUNNING]
    if not old:
        typer.echo(f"no jobs older than {days} days")
        return
    typer.echo(f"{len(old)} job(s) older than {days} days: {', '.join(str(j.id) for j in old)}")
    if not yes and not typer.confirm("Delete them and their renders? This cannot be undone.", default=False):
        raise typer.Exit(1)
    for j in old:
        shutil.rmtree(ctx.paths.job_dir(j.id), ignore_errors=True)
        if j.outbox and Path(j.outbox).resolve().is_relative_to(ctx.paths.outbox.resolve()):
            shutil.rmtree(j.outbox, ignore_errors=True)
        ctx.queue.delete(j.id)
    typer.echo(f"deleted {len(old)} job(s)")


@app.command()
def budget() -> None:
    """Onshape API calls used against the cap, by endpoint and month."""
    ctx = Ctx()
    ledger = make_ledger(ctx.paths, ctx.config)
    api = ctx.config.api
    cap = api.effective_cap()
    y = ledger.year()
    used = ledger.used()
    typer.echo(f"Budget year {y.start} to {y.end} (year_start {api.year_start})")
    typer.echo(
        f"Render Kit budget {api.annual_allocation} (of the organization's {api.org_allocation}), cap {cap}. "
        f"Used {used}, left {max(0, cap - used)}."
    )
    typer.echo("Other AAPS users share the organization's pool; Onshape's usage page shows the total.")
    endpoints = ledger.by_endpoint()
    if not endpoints:
        typer.echo("No calls recorded this year.")
        return
    typer.echo("\nBy endpoint:")
    for method, endpoint, n in endpoints:
        typer.echo(f"  {n:>5}  {method:<6} {endpoint}")
    typer.echo("\nBy month:")
    for month, n in ledger.by_month():
        typer.echo(f"  {month}  {n:>5}")


keys_app = typer.Typer(help="Onshape API keys in the Keychain (service renderkit-onshape).", no_args_is_help=True)
app.add_typer(keys_app, name="keys")


@keys_app.command("set")
def keys_set(
    profile: Annotated[str | None, typer.Option("--profile", help="Keyring username (default from config)")] = None,
) -> None:
    """Store an access key and secret key from hidden prompts. Values are never printed."""
    ctx = Ctx()
    prof = profile or ctx.config.api.key_profile
    access = typer.prompt("Onshape access key", hide_input=True)
    secret = typer.prompt("Onshape secret key", hide_input=True)
    store_keys(ApiKeys(access.strip(), secret.strip()), prof)
    typer.echo(f"stored in keyring (renderkit-onshape / {prof})")


@keys_app.command("delete")
def keys_delete(
    profile: Annotated[str | None, typer.Option("--profile", help="Keyring username (default from config)")] = None,
) -> None:
    """Remove a stored key from the Keychain."""
    ctx = Ctx()
    prof = profile or ctx.config.api.key_profile
    if not typer.confirm(f"Delete the Onshape key for profile {prof!r}?", default=False):
        raise typer.Exit(1)
    try:
        delete_keys(prof)
    except keyring.errors.PasswordDeleteError as e:
        raise fail(f"no key for profile {prof!r}") from e
    typer.echo("deleted")


def main() -> None:
    app()
