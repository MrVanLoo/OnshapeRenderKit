"""Run Blender headless on a job.json, with a watchdog timeout per view and a log in the job folder.

render_job.py prints progress lines starting with RENDERQ_MARK. Each one resets the watchdog, so
the timeout applies per view (and per turntable frame), not to the whole job.
"""

from __future__ import annotations

import os
import re
import shutil
import signal
import subprocess
import sys
import threading
import time
from dataclasses import dataclass, field
from pathlib import Path

BLENDER_DIR = Path(__file__).resolve().parents[2] / "blender"
RENDER_JOB = BLENDER_DIR / "render_job.py"
MARK = "RENDERQ_MARK"


class BlenderError(RuntimeError):
    pass


class BlenderTimeout(BlenderError):
    pass


@dataclass
class BlenderResult:
    returncode: int
    log_path: Path
    marks: list[str] = field(default_factory=list)
    seconds: float = 0.0


def caffeinate_prefix(enabled: bool) -> list[str]:
    if enabled and sys.platform == "darwin" and Path("/usr/bin/caffeinate").exists():
        return ["/usr/bin/caffeinate", "-i"]
    return []


def blender_command(blender: str, job_json: Path, caffeinate: bool, render_job: Path = RENDER_JOB) -> list[str]:
    """The command line the queue runs. student-blender/ vendors this module and passes its own
    copy of render_job.py, so both roads launch Blender the same way."""
    return [
        *caffeinate_prefix(caffeinate),
        blender,
        "-b",
        "--factory-startup",
        "--python-exit-code",
        "1",
        "-P",
        str(render_job),
        "--",
        str(job_json),
    ]


def run_blender(
    blender: str,
    job_json: Path,
    log_path: Path,
    *,
    scene_timeout: float,
    view_timeout: float,
    caffeinate: bool = True,
) -> BlenderResult:
    cmd = blender_command(blender, job_json, caffeinate)
    log_path.parent.mkdir(parents=True, exist_ok=True)
    marks: list[str] = []
    state = {"deadline": time.monotonic() + scene_timeout}
    lock = threading.Lock()
    start = time.monotonic()

    with log_path.open("w", encoding="utf-8") as log:
        log.write("$ " + " ".join(cmd) + "\n")
        log.flush()
        proc = subprocess.Popen(
            cmd,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            stdin=subprocess.DEVNULL,
            text=True,
            errors="replace",
            start_new_session=True,
        )

        def pump() -> None:
            assert proc.stdout is not None
            for line in proc.stdout:
                log.write(line)
                log.flush()
                if line.startswith(MARK):
                    with lock:
                        marks.append(line[len(MARK) :].strip())
                        state["deadline"] = time.monotonic() + view_timeout

        reader = threading.Thread(target=pump, daemon=True)
        reader.start()
        timed_out = False
        while proc.poll() is None:
            with lock:
                late = time.monotonic() > state["deadline"]
            if late:
                timed_out = True
                _kill(proc)
                break
            time.sleep(0.1)
        proc.wait()
        reader.join(timeout=5)
        elapsed = time.monotonic() - start
        if timed_out:
            log.write(f"\nrenderq: killed Blender after a timeout (last mark: {marks[-1] if marks else 'none'})\n")
            raise BlenderTimeout(f"Blender timed out; see {log_path}")
    result = BlenderResult(proc.returncode, log_path, marks, elapsed)
    if proc.returncode != 0:
        raise BlenderError(f"Blender exited with code {proc.returncode}; see {log_path}")
    return result


def _kill(proc: subprocess.Popen[str]) -> None:
    try:
        os.killpg(proc.pid, signal.SIGTERM)
        proc.wait(timeout=10)
    except (ProcessLookupError, subprocess.TimeoutExpired):
        try:
            os.killpg(proc.pid, signal.SIGKILL)
        except ProcessLookupError:
            pass


VERSION_RE = re.compile(r"Blender\s+(\d+\.\d+(?:\.\d+)?)")


def blender_version(blender: str, timeout: float = 60) -> str | None:
    try:
        out = subprocess.run(
            [blender, "--version"], capture_output=True, text=True, timeout=timeout, stdin=subprocess.DEVNULL
        )
    except (OSError, subprocess.TimeoutExpired):
        return None
    m = VERSION_RE.search(out.stdout)
    return m.group(1) if m else None


def blender_candidates(search_dirs: list[Path] | None = None) -> list[str]:
    """Every Blender binary in the usual macOS places (any `Blender*.app`), then `blender` on PATH."""
    dirs = search_dirs if search_dirs is not None else [Path("/Applications"), Path.home() / "Applications"]
    found: list[str] = []
    for d in dirs:
        for app in sorted(d.glob("Blender*.app")):
            binary = app / "Contents" / "MacOS" / "Blender"
            if binary.exists():
                found.append(str(binary))
    on_path = shutil.which("blender")
    if on_path and on_path not in found:
        found.append(on_path)
    return found


def find_pinned_blender(pin: str, search_dirs: list[Path] | None = None) -> str | None:
    """The first installed Blender whose version starts with `pin` (for example "5.2"), or None.
    Lets the pinned LTS sit next to other Blender versions under any app name."""
    for cand in blender_candidates(search_dirs):
        version = blender_version(cand)
        if version is not None and (version == pin or version.startswith(pin + ".")):
            return cand
    return None


METAL_PROBE = (
    "import bpy\n"
    "p = bpy.context.preferences.addons['cycles'].preferences\n"
    "try:\n"
    "    p.compute_device_type = 'METAL'\n"
    "    p.get_devices()\n"
    "    names = [d.name for d in p.devices if d.type == 'METAL']\n"
    "except Exception as e:\n"
    "    names = []\n"
    "    print('RENDERQ_METAL_ERROR', e)\n"
    "print('RENDERQ_METAL', '|'.join(names))\n"
)


def metal_devices(blender: str, timeout: float = 120) -> list[str] | None:
    """Metal device names Cycles sees, or None if the probe could not run."""
    try:
        out = subprocess.run(
            [blender, "-b", "--factory-startup", "--python-exit-code", "1", "--python-expr", METAL_PROBE],
            capture_output=True,
            text=True,
            timeout=timeout,
            stdin=subprocess.DEVNULL,
        )
    except (OSError, subprocess.TimeoutExpired):
        return None
    for line in out.stdout.splitlines():
        if line.startswith("RENDERQ_METAL "):
            rest = line[len("RENDERQ_METAL ") :].strip()
            return [n for n in rest.split("|") if n]
    return None
