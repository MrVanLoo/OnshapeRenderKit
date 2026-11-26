"""Helpers for the student-blender failure tests (test_student_runner.py without Blender,
test_student_blender_failures.py with it). Not a conftest: render-queue/tests imports its own
`conftest` by name, and two modules called conftest on sys.path would shadow each other.

- `vendored_package()` builds render_kit/ with its _vendor/ (no assets, as in CI) in a temp
  folder once per session. `import_package()` imports that copy under another name, so it can't
  collide with the source-tree render_kit that test_student_job_parity.py imports.
- `fake_blender()` writes an executable that behaves like `blender -b -P render_job.py -- job.json`
  as far as the runner can tell: RENDERQ_MARK lines, `<view>.png.part.png` renamed into place,
  blender_info.json, all-done. Each mode fails in one way.
- `synth_glb()` writes a small GLB with shared/glb/tools/synth.py.
- `processes_with()` lists live processes whose command line contains a string (the job path is
  unique per test), to prove nothing was left running.
"""

from __future__ import annotations

import importlib
import os
import shutil
import signal
import stat
import subprocess
import sys
import tempfile
import time
from functools import cache
from pathlib import Path
from types import ModuleType

HERE = Path(__file__).resolve().parent
STUDENT = HERE.parent
REPO = STUDENT.parent
sys.path.insert(0, str(REPO / "shared" / "glb" / "tools"))

import synth  # noqa: E402

FAKE_BLENDER = r"""
import json, os, signal, subprocess, sys, time
MODE = __MODE__
VIEW_SECONDS = __VIEW_SECONDS__
args = sys.argv[1:]
if MODE == "ignore_term":
    signal.signal(signal.SIGTERM, signal.SIG_IGN)
job = json.load(open(args[args.index("--") + 1]))
out = job["outputDir"]
os.makedirs(out, exist_ok=True)
print("Blender 5.2.5 (fake)", flush=True)
if MODE == "load_error":
    print("Error: could not import the GLB (fake)", flush=True)
    sys.exit(1)
if MODE == "chatty":
    for i in range(4000):  # about 400 KB: far more than a pipe holds
        print("fake Blender chatter line %05d ................................................................" % i)
    sys.stdout.flush()
print("RENDERQ_MARK scene-ready CPU", flush=True)
for i, v in enumerate(job["views"]):
    path = os.path.join(out, v["id"] + ".png")
    if os.path.exists(path):
        print("RENDERQ_MARK view-skip", v["id"], flush=True)
        continue
    part = path + ".part.png"
    with open(part, "wb") as f:
        f.write(b"\x89PNG half")
    if i == 1 and MODE == "crash":
        print("Error: fake render crash", flush=True)
        sys.exit(1)
    if i == 1 and MODE == "segv":
        os.kill(os.getpid(), signal.SIGSEGV)
    if i == 1 and MODE == "grandchild":
        # A leftover process that keeps Blender's stdout open after Blender itself exits.
        subprocess.Popen([sys.executable, "-c", "import time; time.sleep(8)"])
        os._exit(1)
    time.sleep(VIEW_SECONDS)
    os.replace(part, path)
    print("RENDERQ_MARK view-done", v["id"], "%.1f" % VIEW_SECONDS, flush=True)
if MODE == "no_all_done":
    sys.exit(0)
if MODE == "lose_png":
    os.remove(os.path.join(out, job["views"][0]["id"] + ".png"))
with open(os.path.join(out, "blender_info.json"), "w") as f:
    json.dump({"blender": "fake"}, f)
print("RENDERQ_MARK all-done", flush=True)
"""


def fake_blender(path: Path, mode: str = "ok", view_seconds: float = 0.05) -> Path:
    """An executable at `path` (any name, spaces welcome) that acts like render_job.py."""
    body = FAKE_BLENDER.replace("__MODE__", repr(mode)).replace("__VIEW_SECONDS__", repr(view_seconds))
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(f"#!{sys.executable}\n{body}", encoding="utf-8")
    path.chmod(path.stat().st_mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)
    return path


@cache
def vendored_package() -> Path:
    """<temp>/render_kit, vendored by build.py with no asset cache. Built once per session."""
    spec = importlib.util.spec_from_file_location("student_build_testkit", STUDENT / "build.py")
    assert spec is not None and spec.loader is not None
    build = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(build)
    root = Path(tempfile.mkdtemp(prefix="rk-pkg-"))
    dest = root / "render_kit"
    shutil.copytree(STUDENT / "render_kit", dest, ignore=shutil.ignore_patterns("_vendor", "__pycache__"))
    build.vendor(None, dest)
    return dest


@cache
def import_package() -> ModuleType:
    """The vendored package imported as `rk_under_test` (render_kit.app and .runner inside)."""
    src = vendored_package()
    root = Path(tempfile.mkdtemp(prefix="rk-import-"))
    shutil.copytree(src, root / "rk_under_test")
    sys.path.insert(0, str(root))
    pkg = importlib.import_module("rk_under_test")
    importlib.import_module("rk_under_test.app")
    importlib.import_module("rk_under_test.runner")
    return pkg


def synth_glb(path: Path) -> Path:
    """A small real GLB (the RK-01 look-alike bracket) from shared/glb/tools/synth.py."""
    return synth.write_glb(path, synth.rk01())


def truncated_glb(path: Path) -> Path:
    """A GLB whose header and JSON chunk are fine but whose binary chunk is cut off: it passes
    the panel's checks and fails inside Blender's importer."""
    whole = synth.build_glb(synth.rk01())
    json_len = int.from_bytes(whole[12:16], "little")
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(whole[: 20 + json_len + 8 + 16])
    return path


def processes_with(token: str) -> list[str]:
    """`pid command` for each live process whose command line contains token."""
    out = subprocess.run(["ps", "-axww", "-o", "pid=,stat=,command="], capture_output=True, text=True).stdout
    me = str(os.getpid())
    rows = []
    for line in out.splitlines():
        pid, _, rest = line.strip().partition(" ")
        state, _, command = rest.strip().partition(" ")
        if token in command and pid != me and not state.startswith("Z") and "ps -axww" not in command:
            rows.append(f"{pid} {command}")
    return rows


def wait_until_gone(token: str, timeout: float) -> list[str]:
    deadline = time.monotonic() + timeout
    left = processes_with(token)
    while left and time.monotonic() < deadline:
        time.sleep(0.1)
        left = processes_with(token)
    return left


def kill_leftovers(token: str) -> None:
    """Test cleanup: SIGKILL anything a failed test left running."""
    for row in processes_with(token):
        try:
            os.kill(int(row.split()[0]), signal.SIGKILL)
        except (ProcessLookupError, PermissionError, ValueError):
            pass
