"""Failure paths of the student background render, without Blender (runs in CI).

The vendored package (render_kit/app.py and runner.py) is driven directly, with a fake Blender
(rk_testkit.FAKE_BLENDER) that speaks render_job.py's RENDERQ_MARK protocol. On macOS the real
`caffeinate -i` wraps it, exactly as for a real render, so "caffeinate dies too" is tested for
real. The same paths with the real Blender and the real operators are in
test_student_blender_failures.py.
"""

from __future__ import annotations

import errno
import json
import os
import signal
import subprocess
import sys
import time
from collections.abc import Iterator
from pathlib import Path
from types import ModuleType
from typing import Any

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))
import rk_testkit as kit  # noqa: E402

pytestmark = pytest.mark.skipif(sys.platform == "win32", reason="process groups are POSIX")

CAFFEINATE = Path("/usr/bin/caffeinate").exists()


@pytest.fixture(scope="module")
def rk() -> ModuleType:
    return kit.import_package()


@pytest.fixture
def home(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[Path]:
    h = tmp_path / "rk-home"
    monkeypatch.setenv("RENDERKIT_STUDENT_HOME", str(h))
    yield h
    kit.kill_leftovers(str(h))


@pytest.fixture
def glb(tmp_path: Path) -> Path:
    return kit.synth_glb(tmp_path / "Student Work" / "Bracket.glb")


def choices(rk: ModuleType, views: list[str] | None = None) -> Any:
    from rk_under_test import core

    return core.Choices(views=views or ["hero", "iso", "front"], quality="draft")


def start(rk: ModuleType, glb: Path, blender: Path) -> tuple[Any, Any]:
    prepared = rk.app.prepare(glb, choices(rk), str(blender))
    return prepared, prepared.start()


def wait_for(cond: Any, timeout: float = 15) -> None:
    deadline = time.monotonic() + timeout
    while not cond():
        if time.monotonic() > deadline:
            raise AssertionError("timed out")
        time.sleep(0.02)


def finish(run: Any, timeout: float = 20) -> Any:
    deadline = time.monotonic() + timeout
    while True:
        p = run.progress()
        if p.state in ("done", "failed", "cancelled"):
            return p
        assert time.monotonic() < deadline, f"still {p.state}: {p.message}"
        time.sleep(0.05)


# -- the happy path, as a baseline --------------------------------------------------------------


def test_fake_render_completes(rk: ModuleType, home: Path, glb: Path, tmp_path: Path) -> None:
    prepared, run = start(rk, glb, kit.fake_blender(tmp_path / "bin" / "blender"))
    if CAFFEINATE:
        assert prepared.command[:2] == ["/usr/bin/caffeinate", "-i"]
    p = finish(run)
    assert p.state == "done", p.message
    assert sorted(x.name for x in prepared.out_dir.iterdir()) == [
        "blender_info.json",
        "front.png",
        "hero.png",
        "iso.png",
    ]
    assert not run.lock or not run.lock.held
    assert kit.processes_with(str(home)) == []


# -- cancel -------------------------------------------------------------------------------------


@pytest.mark.parametrize("mode", ["ok", "ignore_term"])
def test_cancel_mid_render(rk: ModuleType, home: Path, glb: Path, tmp_path: Path, mode: str) -> None:
    """Stop: Blender and caffeinate both end (SIGKILL if SIGTERM is ignored), Stop itself returns
    at once, the finished view stays, the half-written one is removed, and the folder is free
    for the next render."""
    prepared, run = start(
        rk, glb, kit.fake_blender(tmp_path / "bin" / "blender", mode, view_seconds=1.0 if mode == "ok" else 6.0)
    )
    wait_for(lambda: "hero" in run.progress().done_views)
    wait_for(lambda: (prepared.out_dir / "iso.png.part.png").exists())
    assert len(kit.processes_with(str(prepared.job_path))) == (2 if CAFFEINATE else 1)

    t = time.monotonic()
    run.cancel()
    assert time.monotonic() - t < 0.2  # never blocks the UI thread
    p = finish(run, timeout=rk.runner.KILL_AFTER + 5)
    assert p.state == "cancelled"
    assert "1 finished view" in p.message
    assert kit.wait_until_gone(str(prepared.job_path), 2) == []
    assert not run.running()
    assert (prepared.out_dir / "hero.png").exists()
    assert not list(prepared.out_dir.glob("*.part.png"))
    again = rk.app.prepare(glb, choices(rk), str(tmp_path / "bin" / "blender"))  # lock released
    again.release()


def test_cancel_after_finish_is_harmless(rk: ModuleType, home: Path, glb: Path, tmp_path: Path) -> None:
    _, run = start(rk, glb, kit.fake_blender(tmp_path / "bin" / "blender"))
    assert finish(run).state == "done"
    run.cancel()
    assert run.progress().state == "done"


# -- two renders at once ------------------------------------------------------------------------


def test_second_render_into_same_folder_is_refused(rk: ModuleType, home: Path, glb: Path, tmp_path: Path) -> None:
    blender = kit.fake_blender(tmp_path / "bin" / "blender", view_seconds=0.5)
    prepared, run = start(rk, glb, blender)
    wait_for(lambda: "hero" in run.progress().done_views)
    with pytest.raises(rk.core.SetupError, match="already saving into Bracket renders"):
        rk.app.prepare(glb, choices(rk), str(blender))
    assert (prepared.out_dir / "hero.png").exists()  # the refused second render cleared nothing
    assert finish(run).state == "done"
    rk.app.prepare(glb, choices(rk), str(blender)).release()


def test_second_render_from_another_process_is_refused(rk: ModuleType, home: Path, glb: Path, tmp_path: Path) -> None:
    """Two Blenders (say 5.2 and 5.3 both open) on the same GLB: the lock is an flock, so it
    holds across processes."""
    blender = kit.fake_blender(tmp_path / "bin" / "blender", view_seconds=0.5)
    _, run = start(rk, glb, blender)
    code = (
        "import sys; sys.path.insert(0, sys.argv[1])\n"
        "from pathlib import Path\n"
        "from rk_under_test import app, core\n"
        "try:\n"
        "    app.prepare(Path(sys.argv[2]), core.Choices(views=['hero'], quality='draft'), sys.argv[3])\n"
        "except core.SetupError as e:\n"
        "    print('REFUSED', e)\n"
    )
    pkg_root = str(Path(sys.modules["rk_under_test"].__file__ or "").parent.parent)
    res = subprocess.run([sys.executable, "-c", code, pkg_root, str(glb), str(blender)], capture_output=True, text=True)
    assert "REFUSED Another render is already saving" in res.stdout, res.stdout + res.stderr
    assert finish(run).state == "done"


def test_same_name_in_two_folders_gets_two_job_folders(rk: ModuleType, home: Path, tmp_path: Path) -> None:
    blender = kit.fake_blender(tmp_path / "bin" / "blender", view_seconds=0.3)
    a = kit.synth_glb(tmp_path / "period1" / "Bracket.glb")
    b = kit.synth_glb(tmp_path / "period2" / "Bracket.glb")
    pa, ra = start(rk, a, blender)
    pb, rb = start(rk, b, blender)
    assert pa.job_path != pb.job_path and pa.log_path != pb.log_path
    assert finish(ra).state == "done" and finish(rb).state == "done"


# -- the GLB and the output folder --------------------------------------------------------------


def refused(rk: ModuleType, glb: Path, blender: Path) -> str:
    with pytest.raises(rk.core.SetupError) as info:
        rk.app.prepare(glb, choices(rk), str(blender))
    msg = str(info.value)
    assert "Traceback" not in msg and "Errno" not in msg, msg
    return msg


def test_glb_problems_are_sentences(rk: ModuleType, home: Path, glb: Path, tmp_path: Path) -> None:
    blender = kit.fake_blender(tmp_path / "bin" / "blender")
    assert "Choose a GLB first" in refused(rk, Path(""), blender)
    assert "Can't find Gone.glb. Was it moved" in refused(rk, tmp_path / "Gone.glb", blender)
    moved = kit.synth_glb(tmp_path / "Moved.glb")
    moved.rename(tmp_path / "Elsewhere.glb")
    assert "Can't find Moved.glb" in refused(rk, moved, blender)
    (tmp_path / "Folder.glb").mkdir()
    assert "is a folder" in refused(rk, tmp_path / "Folder.glb", blender)
    step = tmp_path / "Bracket.step"
    step.write_text("ISO-10303-21;")
    assert "isn't a .glb" in refused(rk, step, blender)
    fake = tmp_path / "Renamed.glb"
    fake.write_bytes(b"PK\x03\x04 this is a zip, not a GLB" * 4)
    assert "couldn't be read as a GLB" in refused(rk, fake, blender)
    empty = tmp_path / "Empty.glb"
    empty.write_bytes(b"")
    assert "couldn't be read as a GLB" in refused(rk, empty, blender)
    assert not (tmp_path / "Renamed renders").exists()  # nothing made for a GLB we can't read


@pytest.mark.skipif(os.geteuid() == 0, reason="root reads everything")
def test_unreadable_glb(rk: ModuleType, home: Path, glb: Path, tmp_path: Path) -> None:
    glb.chmod(0)
    try:
        assert "isn't allowed to read Bracket.glb" in refused(rk, glb, kit.fake_blender(tmp_path / "bin" / "blender"))
    finally:
        glb.chmod(0o644)


@pytest.mark.skipif(os.geteuid() == 0, reason="root writes everywhere")
def test_output_folder_not_writable(rk: ModuleType, home: Path, glb: Path, tmp_path: Path) -> None:
    blender = kit.fake_blender(tmp_path / "bin" / "blender")
    glb.parent.chmod(0o555)  # can't make "Bracket renders"
    try:
        assert "isn't allowed to make the folder Bracket renders" in refused(rk, glb, blender)
    finally:
        glb.parent.chmod(0o755)
    out = glb.parent / "Bracket renders"
    out.mkdir()
    out.chmod(0o555)  # the folder is there but read-only
    try:
        assert "isn't allowed to save renders in Bracket renders" in refused(rk, glb, blender)
    finally:
        out.chmod(0o755)
    rk.app.prepare(glb, choices(rk), str(blender)).release()  # and the lock wasn't left held


def test_renders_folder_name_taken_by_a_file(rk: ModuleType, home: Path, glb: Path, tmp_path: Path) -> None:
    (glb.parent / "Bracket renders").write_text("oops")
    assert "There's a file called Bracket renders" in refused(rk, glb, kit.fake_blender(tmp_path / "bin" / "blender"))


def test_disk_nearly_full(
    rk: ModuleType, home: Path, glb: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import shutil

    usage = shutil._ntuple_diskusage(100_000_000_000, 99_995_000_000, 5_000_000)  # type: ignore[attr-defined]
    monkeypatch.setattr(rk.app.shutil, "disk_usage", lambda _p: usage)
    msg = refused(rk, glb, kit.fake_blender(tmp_path / "bin" / "blender"))
    assert "The disk is nearly full (5 MB free" in msg
    assert not (glb.parent / "Bracket renders" / ".renderkit-write-test").exists()


def test_disk_full_while_writing(
    rk: ModuleType, home: Path, glb: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    real = Path.write_bytes

    def full(self: Path, data: bytes) -> int:
        if self.name == ".renderkit-write-test":
            raise OSError(errno.ENOSPC, "No space left on device")
        return real(self, data)

    monkeypatch.setattr(Path, "write_bytes", full)
    assert "The disk is full" in refused(rk, glb, kit.fake_blender(tmp_path / "bin" / "blender"))


def test_friendly_os_errors(rk: ModuleType) -> None:
    f = rk.app.friendly_os_error
    assert "macOS didn't let Blender read X" in f(PermissionError(errno.EPERM, "Operation not permitted"), "read X")
    assert "Privacy & Security" in f(PermissionError(errno.EPERM, "Operation not permitted"), "read X")
    assert "disk is full" in f(OSError(errno.ENOSPC, "No space"), "save")
    assert f(OSError(errno.EIO, "Input/output error"), "read X") == "Render Kit couldn't read X (Input/output error)."


# -- which Blender ------------------------------------------------------------------------------


def test_blender_in_a_renamed_app(rk: ModuleType, home: Path, glb: Path, tmp_path: Path) -> None:
    """IT's install is "Blender5.2 LTS.app"; a student may rename theirs. bpy.app.binary_path is
    the path inside whatever the app is called, and it goes into the command unquoted and whole."""
    app_dir = tmp_path / "Applications" / "Blender5.2 LTS (old) copy.app"
    binary = kit.fake_blender(app_dir / "Contents" / "MacOS" / "Blender")
    prepared, run = start(rk, glb, binary)
    assert str(binary) in prepared.command
    assert finish(run).state == "done"
    assert rk.app.resolve_blender(str(app_dir)) == str(binary)  # the .app itself also works


def test_blender_moved_while_open(rk: ModuleType, home: Path, glb: Path, tmp_path: Path) -> None:
    for path in ("", str(tmp_path / "Blender.app" / "Contents" / "MacOS" / "Blender")):
        assert "quit Blender and open it again" in refused(rk, glb, Path(path))
    not_exe = tmp_path / "bin" / "Blender"
    not_exe.parent.mkdir()
    not_exe.write_text("")
    assert "can't find the Blender program" in refused(rk, glb, not_exe)


# -- the child failing --------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("mode", "expect"),
    [
        (
            "crash",
            "Blender stopped while rendering iso: it exited with code 1. "
            "Last message: Error: fake render crash. 1 finished",
        ),
        ("segv", "Blender stopped while rendering iso: it crashed (signal 11)"),
        ("load_error", "Blender couldn't load the model: it exited with code 1. Last message: Error: could not import"),
        ("no_all_done", "Blender stopped after the last view: it exited with code 0"),
        ("lose_png", "Blender finished, but hero.png is missing"),
    ],
)
def test_child_fails(rk: ModuleType, home: Path, glb: Path, tmp_path: Path, mode: str, expect: str) -> None:
    prepared, run = start(rk, glb, kit.fake_blender(tmp_path / "bin" / "blender", mode))
    p = finish(run)
    assert p.state == "failed"
    assert expect in p.message, p.message
    assert not list(prepared.out_dir.glob("*.part.png"))
    assert not run.lock or not run.lock.held
    assert kit.wait_until_gone(str(prepared.job_path), 2) == []


def test_child_killed_from_outside(rk: ModuleType, home: Path, glb: Path, tmp_path: Path) -> None:
    """The Mac's memory killer (or Activity Monitor) ends the background Blender."""
    prepared, run = start(rk, glb, kit.fake_blender(tmp_path / "bin" / "blender", view_seconds=1.0))
    wait_for(lambda: run.progress().state == "rendering")
    rows = [r for r in kit.processes_with(str(prepared.job_path)) if "caffeinate" not in r]
    os.kill(int(rows[0].split()[0]), signal.SIGKILL)
    p = finish(run)
    assert p.state == "failed"
    assert "it was killed (signal 9)" in p.message, p.message
    assert kit.wait_until_gone(str(prepared.job_path), 2) == []


# -- the student's Blender going away ----------------------------------------------------------

PARENT = r"""
import atexit, os, sys, time
sys.path.insert(0, sys.argv[1])
from pathlib import Path
from rk_under_test import app, core, runner
if sys.argv[4] == "atexit":
    atexit.register(runner.kill_all)  # what ui.register() does
p = app.prepare(Path(sys.argv[2]), core.Choices(views=["hero", "iso"], quality="draft"), sys.argv[3])
run = p.start()
while run.progress().state != "rendering":
    time.sleep(0.05)
print("STARTED", flush=True)
if sys.argv[4] == "crash":
    os.kill(os.getpid(), 9)  # like Blender crashing or being force-quit: no atexit, no unregister
sys.exit(0)
"""


@pytest.mark.parametrize("how", ["atexit", "crash"])
def test_student_blender_goes_away(rk: ModuleType, home: Path, glb: Path, tmp_path: Path, how: str) -> None:
    blender = kit.fake_blender(tmp_path / "bin" / "blender", view_seconds=30)
    pkg_root = str(Path(sys.modules["rk_under_test"].__file__ or "").parent.parent)
    env = {**os.environ, "RENDERKIT_STUDENT_HOME": str(home)}
    res = subprocess.run(
        [sys.executable, "-c", PARENT, pkg_root, str(glb), str(blender), how], capture_output=True, text=True, env=env
    )
    assert "STARTED" in res.stdout, res.stderr
    # atexit ends the group at once; after a crash the watchdog notices within WATCHDOG_PERIOD
    # and allows Blender 3 s to take SIGTERM before SIGKILL.
    left = kit.wait_until_gone(str(home / "jobs"), 2 if how == "atexit" else 8)
    assert left == []
    assert kit.wait_until_gone("renderkit-watchdog", 3) == [] or all(
        str(home) not in r for r in kit.processes_with("renderkit-watchdog")
    )


def test_watchdog_exits_with_the_render(rk: ModuleType, home: Path, glb: Path, tmp_path: Path) -> None:
    _, run = start(rk, glb, kit.fake_blender(tmp_path / "bin" / "blender"))
    assert finish(run).state == "done"
    wd = run._watchdog
    if wd is not None:
        assert wd.wait(timeout=rk.runner.WATCHDOG_PERIOD + 3) == 0


# -- the UI thread ------------------------------------------------------------------------------


def test_progress_never_blocks(rk: ModuleType, home: Path, glb: Path, tmp_path: Path) -> None:
    """progress() runs on Blender's UI thread every half second; it must not wait on the child,
    even when Blender has exited but a leftover process still holds its output pipe."""
    _, run = start(rk, glb, kit.fake_blender(tmp_path / "bin" / "blender", "grandchild", view_seconds=0.3))
    slowest = 0.0
    t0 = time.monotonic()
    while True:
        t = time.monotonic()
        p = run.progress()
        slowest = max(slowest, time.monotonic() - t)
        if p.state in ("done", "failed", "cancelled"):
            break
        assert time.monotonic() - t0 < 6
        time.sleep(0.01)
    assert p.state == "failed"
    assert slowest < 0.15, slowest  # the old code waited up to 5 s here
    assert time.monotonic() - t0 < 5  # did not wait for the 8 s leftover


def test_log_write_failure_does_not_hang_blender(
    rk: ModuleType, home: Path, glb: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """If the log can't be written (disk full), the reader must keep draining Blender's output:
    otherwise Blender blocks on a full pipe and the render never ends."""

    class FullLog:
        def __init__(self) -> None:
            self.n = 0

        def write(self, s: str) -> int:
            self.n += 1
            if self.n > 3:
                raise OSError(errno.ENOSPC, "No space left on device")
            return len(s)

        def flush(self) -> None:
            pass

        def close(self) -> None:
            pass

    monkeypatch.setattr(rk.runner.RenderRun, "_open_log", lambda self: FullLog())
    _, run = start(rk, glb, kit.fake_blender(tmp_path / "bin" / "blender", "chatty"))
    p = finish(run, timeout=20)
    assert p.state == "done", p.message
    assert run._log_error and "No space" in run._log_error


def test_kill_all_ends_every_run(rk: ModuleType, home: Path, tmp_path: Path) -> None:
    blender = kit.fake_blender(tmp_path / "bin" / "blender", view_seconds=30)
    runs = [start(rk, kit.synth_glb(tmp_path / f"m{i}" / "M.glb"), blender)[1] for i in range(2)]
    wait_for(lambda: all(r.progress().state == "rendering" for r in runs))
    t = time.monotonic()
    rk.runner.kill_all()
    assert time.monotonic() - t < rk.runner.KILL_AFTER + 2
    assert all(r.progress().state == "cancelled" for r in runs)
    assert kit.processes_with(str(home / "jobs")) == []


def test_job_json_still_matches_after_prepare_changes(rk: ModuleType, home: Path, glb: Path, tmp_path: Path) -> None:
    """The new checks don't touch the job itself (test_student_build.py compares it with the
    queue's): outputDir is the renders folder and the command is the queue's."""
    p = rk.app.prepare(glb, choices(rk), str(kit.fake_blender(tmp_path / "bin" / "blender")))
    p.release()
    job = json.loads(p.job_path.read_text())
    assert job["outputDir"] == str(p.out_dir)
    assert p.command[-2:] == ["--", str(p.job_path)]
