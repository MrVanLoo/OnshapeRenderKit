"""Failure paths with the real Blender, headless: the add-on registered in `blender -b
--factory-startup`, the panel's operators called through bpy.ops, and a real background render
started from bpy.app.binary_path. Skips when Blender isn't installed (CI's main job), like
render-queue/tests/test_real_blender.py.

Blender: $RENDERKIT_TEST_BLENDER, else the installed Blender of the queue's pinned LTS line
(any app name, e.g. "Blender5.2 LTS.app"). To confirm on IT's 5.3:
    RENDERKIT_TEST_BLENDER=/Applications/Blender.app/Contents/MacOS/Blender \
        uv run --project render-queue pytest student-blender/tests/test_student_blender_failures.py

In -b mode the render operator waits for the render instead of starting its modal timer, so
"Stop" is pressed from a helper thread (RenderRun.cancel touches no bpy). The modal timer, the
panel and the real Stop button still need a person (student-blender/README.md).
"""

from __future__ import annotations

import json
import os
import signal
import subprocess
import sys
import time
from pathlib import Path
from typing import Any

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))
import rk_testkit as kit  # noqa: E402
from renderq.blender import find_pinned_blender  # noqa: E402
from renderq.config import PINNED_BLENDER_VERSION  # noqa: E402


def find_blender() -> str | None:
    env = os.environ.get("RENDERKIT_TEST_BLENDER")
    if env and Path(env).exists():
        return env
    if sys.platform != "darwin":
        return None  # the extension is macOS only (blender_manifest.toml)
    return find_pinned_blender(PINNED_BLENDER_VERSION)


BLENDER = find_blender()
pytestmark = [
    pytest.mark.blender,
    pytest.mark.skipif(BLENDER is None, reason="Blender is not installed"),
]

DRIVER = r"""
import json, os, subprocess, sys, threading, time, traceback
args = sys.argv[sys.argv.index("--") + 1:]
pkg_parent, scenario, glb = args[0], args[1], args[2]
sys.path.insert(0, pkg_parent)
import bpy
import render_kit
from render_kit import app, runner, ui
render_kit.register()
out = {"binary": bpy.app.binary_path, "version": bpy.app.version_string}
s = bpy.context.scene.render_kit

def emit():
    print("RK_RESULT " + json.dumps(out), flush=True)

def operator():
    try:
        out["result"] = sorted(bpy.ops.renderkit.render())
    except RuntimeError as e:  # an ERROR report raises in background mode
        out["result"] = ["CANCELLED"]
        out["raised"] = str(e)
    p = ui.STATE.progress
    out["state"] = p.state if p else None
    out["message"] = p.message if p else None
    out["error"] = ui.STATE.error
    out["running"] = ui.STATE.running()
    out["can_render_again"] = bpy.ops.renderkit.render.poll()
    if ui.STATE.prepared is not None:
        out["out_dir"] = str(ui.STATE.prepared.out_dir)
        out["job"] = str(ui.STATE.prepared.job_path)
        out["command"] = ui.STATE.prepared.command

def when_rendering(action, need_done=0):
    def go():
        while ui.STATE.run is None or len(ui.STATE.run._done) < need_done or not ui.STATE.run._scene_ready:
            time.sleep(0.05)
        time.sleep(0.3)
        action(ui.STATE.run)
    threading.Thread(target=go, daemon=True).start()

def start_without_waiting():
    # What the modal operator leaves behind in the GUI: a run in STATE, still going.
    prepared = app.prepare(app.Path(glb), ui.choices_from(s), bpy.app.binary_path)
    ui.STATE.prepared, ui.STATE.run = prepared, prepared.start()
    out["job"] = str(prepared.job_path)
    while not ui.STATE.run._scene_ready:
        time.sleep(0.05)
        if not ui.STATE.run.running():
            break

try:
    s.glb_path = glb
    s.views = {"hero", "iso", "front", "right"}
    if scenario == "render":
        s.quality = "draft"
        s.quick_test = True
        s.views = {"hero"}
        operator()
    elif scenario == "cancel":
        s.quality = "good"
        when_rendering(lambda run: run.cancel(), need_done=1)
        operator()
    elif scenario == "kill-child":
        s.quality = "good"
        # macOS caffeinate execs the utility in the process it was started as (and forks a child
        # that holds the power assertion), so run.pid is the background Blender itself.
        when_rendering(lambda run: os.kill(run.pid, 9))
        operator()
    elif scenario == "bad-glb":
        s.quality = "draft"
        s.quick_test = True
        operator()
    elif scenario == "double":
        s.quality = "good"
        start_without_waiting()
        out["poll_while_running"] = bpy.ops.renderkit.render.poll()
        try:
            bpy.ops.renderkit.render()
            out["second"] = "started"
        except RuntimeError as e:
            out["second"] = str(e)
        try:
            app.prepare(app.Path(glb), ui.choices_from(s), bpy.app.binary_path)
            out["second_prepare"] = "started"
        except app.core.SetupError as e:
            out["second_prepare"] = str(e)
        # The panel's timer, as the modal operator runs it: time each poll on this thread.
        slowest, polls = 0.0, 0
        t_stop = time.monotonic()
        ui.STATE.run.cancel()
        while True:
            t = time.monotonic()
            p = ui.STATE.poll()
            slowest, polls = max(slowest, time.monotonic() - t), polls + 1
            if p.state in ui.END_STATES:
                break
            time.sleep(0.02)
        out["slowest_poll"], out["polls"], out["state"] = slowest, polls, p.state
        out["stop_seconds"] = time.monotonic() - t_stop
        out["can_render_again"] = bpy.ops.renderkit.render.poll()
    elif scenario == "unregister":
        s.quality = "good"
        start_without_waiting()
        run = ui.STATE.run
        t = time.monotonic()
        render_kit.unregister()
        out["unregister_seconds"] = time.monotonic() - t
        out["group_alive_after"] = runner._group_alive(run.pid)
        out["left"] = subprocess.run(["pgrep", "-g", str(run.pid)], capture_output=True, text=True).stdout.split()
    elif scenario == "quit":
        s.quality = "good"
        start_without_waiting()
        emit()
        bpy.ops.wm.quit_blender()
    elif scenario == "hang":
        s.quality = "good"
        start_without_waiting()
        emit()
        time.sleep(120)  # the test SIGKILLs this Blender
except Exception:
    out["exception"] = traceback.format_exc()
emit()
"""


@pytest.fixture(scope="module")
def pkg_parent() -> Path:
    return kit.vendored_package().parent


@pytest.fixture
def home(tmp_path: Path) -> Any:
    h = tmp_path / "rk-home"
    yield h
    kit.kill_leftovers(str(h))


def drive(
    pkg_parent: Path,
    home: Path,
    scenario: str,
    glb: Path,
    *,
    blender: str | None = None,
    timeout: float = 300,
) -> dict[str, Any]:
    driver = home.parent / "driver.py"
    driver.write_text(DRIVER)
    env = {k: v for k, v in os.environ.items() if not k.startswith("BLENDER_USER")}
    env["RENDERKIT_STUDENT_HOME"] = str(home)
    res = subprocess.run(
        [
            blender or str(BLENDER),
            "-b",
            "--factory-startup",
            "--python-exit-code",
            "1",
            "-P",
            str(driver),
            "--",
            str(pkg_parent),
            scenario,
            str(glb),
        ],
        capture_output=True,
        text=True,
        env=env,
        timeout=timeout,
        stdin=subprocess.DEVNULL,
    )
    lines = [ln for ln in res.stdout.splitlines() if ln.startswith("RK_RESULT ")]
    assert lines, res.stdout[-3000:] + res.stderr[-2000:]
    out: dict[str, Any] = json.loads(lines[-1][len("RK_RESULT ") :])
    assert "exception" not in out, out["exception"]
    assert "Traceback" not in res.stdout + res.stderr, res.stdout[-3000:]
    return out


def test_render_from_a_renamed_app(pkg_parent: Path, home: Path, tmp_path: Path) -> None:
    """A student's Blender at an odd path (spaces, parentheses, not called Blender.app): the
    background render runs that same binary, by bpy.app.binary_path."""
    assert BLENDER is not None
    real_app = Path(BLENDER).parents[2]
    odd = tmp_path / "Apps" / "My Blender (old copy) 5.x.app"
    odd.parent.mkdir()
    odd.symlink_to(real_app)
    binary = odd / "Contents" / "MacOS" / "Blender"
    glb = kit.synth_glb(tmp_path / "Student Work" / "Bracket.glb")
    out = drive(pkg_parent, home, "render", glb, blender=str(binary))
    assert out["binary"] == str(binary)
    assert str(binary) in out["command"]
    assert out["state"] == "done", out
    assert (Path(out["out_dir"]) / "hero.png").is_file()
    assert out["can_render_again"] is True


def test_cancel_mid_render(pkg_parent: Path, home: Path, tmp_path: Path) -> None:
    glb = kit.synth_glb(tmp_path / "Student Work" / "Bracket.glb")
    out = drive(pkg_parent, home, "cancel", glb)
    assert out["state"] == "cancelled", out
    assert out["result"] == ["CANCELLED"]
    assert out["running"] is False and out["can_render_again"] is True  # back to idle
    assert kit.wait_until_gone(out["job"], 2) == []  # Blender and caffeinate both gone
    folder = Path(out["out_dir"])
    assert not list(folder.glob("*.part.png"))
    assert len(list(folder.glob("*.png"))) >= 1  # the finished view(s) stay
    assert "finished view" in out["message"]


def test_child_killed(pkg_parent: Path, home: Path, tmp_path: Path) -> None:
    glb = kit.synth_glb(tmp_path / "Student Work" / "Bracket.glb")
    out = drive(pkg_parent, home, "kill-child", glb)
    assert out["state"] == "failed", out
    assert "Blender stopped while rendering" in out["error"] and "it was killed (signal 9)" in out["error"], out[
        "error"
    ]
    assert "Log:" in out["error"]
    assert kit.wait_until_gone(out["job"], 2) == []
    assert not list(Path(out["out_dir"]).glob("*.part.png"))


@pytest.mark.parametrize(
    ("make", "expect"),
    [
        (lambda d: d / "Missing.glb", "Can't find Missing.glb"),
        (lambda d: (d / "Notes.glb").write_text("not a glb") and d / "Notes.glb", "couldn't be read as a GLB"),
        (lambda d: kit.truncated_glb(d / "Cut.glb"), "Blender couldn't load the model"),
    ],
    ids=["missing", "not-a-glb", "truncated"],
)
def test_bad_glb_is_a_message(pkg_parent: Path, home: Path, tmp_path: Path, make: Any, expect: str) -> None:
    folder = tmp_path / "Student Work"
    folder.mkdir()
    out = drive(pkg_parent, home, "bad-glb", make(folder))
    assert out["result"] == ["CANCELLED"]
    assert expect in out["error"], out["error"]
    assert out["can_render_again"] is True


def test_double_start_refused_and_poll_does_not_block(pkg_parent: Path, home: Path, tmp_path: Path) -> None:
    glb = kit.synth_glb(tmp_path / "Student Work" / "Bracket.glb")
    out = drive(pkg_parent, home, "double", glb)
    assert out["poll_while_running"] is False
    assert "poll() failed" in out["second"]
    assert "Another render is already saving into Bracket renders" in out["second_prepare"]
    assert out["state"] == "cancelled" and out["can_render_again"] is True
    assert out["slowest_poll"] < 0.15, out
    print(
        f"Blender {out['version']}: stopped in {out['stop_seconds']:.2f} s, "
        f"slowest poll {out['slowest_poll'] * 1000:.1f} ms"
    )
    assert kit.wait_until_gone(out["job"], 2) == []


def test_unregister_stops_the_render(pkg_parent: Path, home: Path, tmp_path: Path) -> None:
    glb = kit.synth_glb(tmp_path / "Student Work" / "Bracket.glb")
    out = drive(pkg_parent, home, "unregister", glb)
    assert out["unregister_seconds"] < 6
    assert out["group_alive_after"] is False and out["left"] == [], out  # gone before Blender quit


def test_quit_stops_the_render(pkg_parent: Path, home: Path, tmp_path: Path) -> None:
    glb = kit.synth_glb(tmp_path / "Student Work" / "Bracket.glb")
    out = drive(pkg_parent, home, "quit", glb)
    assert kit.wait_until_gone(out["job"], 1) == []  # atexit, not the watchdog's 1 s poll


def test_crashed_student_blender_leaves_no_render(pkg_parent: Path, home: Path, tmp_path: Path) -> None:
    """Blender crashing or being force-quit runs no Python at all; the watchdog ends the render."""
    glb = kit.synth_glb(tmp_path / "Student Work" / "Bracket.glb")
    driver = home.parent / "driver.py"
    driver.write_text(DRIVER)
    env = {k: v for k, v in os.environ.items() if not k.startswith("BLENDER_USER")}
    env["RENDERKIT_STUDENT_HOME"] = str(home)
    parent = subprocess.Popen(
        [str(BLENDER), "-b", "--factory-startup", "-P", str(driver), "--", str(pkg_parent), "hang", str(glb)],
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
        env=env,
        stdin=subprocess.DEVNULL,
    )
    try:
        assert parent.stdout is not None
        job = None
        deadline = time.monotonic() + 120
        for line in parent.stdout:
            if line.startswith("RK_RESULT "):
                job = json.loads(line[len("RK_RESULT ") :])["job"]
                break
            assert time.monotonic() < deadline
        assert job is not None
        assert kit.processes_with(job)  # rendering
        parent.send_signal(signal.SIGKILL)
        parent.wait(timeout=10)
        assert kit.wait_until_gone(job, 8) == []
    finally:
        if parent.poll() is None:
            parent.kill()
