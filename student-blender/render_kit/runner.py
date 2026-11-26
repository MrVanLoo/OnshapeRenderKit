"""Run render_job.py in a background Blender and follow its progress. Standard library only.

The command line is the queue's own (renderq.blender.blender_command, vendored), pointed at the
vendored render_job.py: `<this Blender> -b --factory-startup --python-exit-code 1 -P render_job.py
-- job.json`. A reader thread copies Blender's output to a log and counts RENDERQ_MARK lines; the
panel polls `progress()` from a timer, so the student's Blender window stays usable.
"""

from __future__ import annotations

import os
import signal
import subprocess
import threading
import time
from collections import deque
from dataclasses import dataclass, field
from pathlib import Path
from typing import TextIO

MARK = "RENDERQ_MARK"


@dataclass
class Progress:
    state: str  # "starting", "rendering", "done", "failed", "cancelled"
    fraction: float
    message: str
    done_views: list[str] = field(default_factory=list)


class RenderRun:
    def __init__(self, command: list[str], view_ids: list[str], log_path: Path) -> None:
        self.command = command
        self.view_ids = view_ids
        self.log_path = log_path
        self._lock = threading.Lock()
        self._done: list[str] = []
        self._scene_ready = False
        self._all_done = False
        self._tail: deque[str] = deque(maxlen=40)
        self._cancelled = False
        self._proc: subprocess.Popen[str] | None = None
        self._reader: threading.Thread | None = None
        self.started = 0.0
        self.returncode: int | None = None

    def start(self) -> None:
        self.log_path.parent.mkdir(parents=True, exist_ok=True)
        self.started = time.monotonic()
        log = self.log_path.open("w", encoding="utf-8")
        log.write("$ " + " ".join(self.command) + "\n")
        log.flush()
        self._proc = subprocess.Popen(
            self.command,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            stdin=subprocess.DEVNULL,
            text=True,
            errors="replace",
            start_new_session=True,
        )
        self._reader = threading.Thread(target=self._pump, args=(log,), daemon=True)
        self._reader.start()

    def _pump(self, log: TextIO) -> None:
        proc = self._proc
        assert proc is not None and proc.stdout is not None
        with log:
            for line in proc.stdout:
                log.write(line)
                log.flush()
                with self._lock:
                    self._tail.append(line.rstrip())
                    if line.startswith(MARK):
                        parts = line[len(MARK) :].split()
                        if parts and parts[0] == "scene-ready":
                            self._scene_ready = True
                        elif parts and parts[0] in ("view-done", "view-skip") and len(parts) > 1:
                            self._done.append(parts[1])
                        elif parts and parts[0] == "all-done":
                            self._all_done = True

    def running(self) -> bool:
        return self._proc is not None and self._proc.poll() is None

    def progress(self) -> Progress:
        proc = self._proc
        code = proc.poll() if proc is not None else None
        with self._lock:
            done = list(self._done)
            ready = self._scene_ready
            all_done = self._all_done
        total = max(1, len(self.view_ids))
        if code is None:
            if not ready:
                return Progress("starting", 0.05, "Loading the model and building the scene…", done)
            nxt = next((v for v in self.view_ids if v not in done), None)
            frac = 0.1 + 0.9 * len(done) / total
            label = f"Rendering {nxt} ({len(done) + 1} of {total})…" if nxt else "Finishing…"
            return Progress("rendering", frac, label, done)
        if self._reader is not None:
            self._reader.join(timeout=5)
        self.returncode = code
        secs = time.monotonic() - self.started
        if self._cancelled:
            return Progress("cancelled", 0.0, f"Cancelled after {len(done)} of {total} views.", done)
        if code == 0 and all_done:
            return Progress("done", 1.0, f"Rendered {len(done)} views in {secs:.0f} s.", done)
        return Progress("failed", 0.0, self.failure_message(code, done), done)

    def failure_message(self, code: int, done: list[str]) -> str:
        nxt = next((v for v in self.view_ids if v not in done), None)
        with self._lock:
            tail = list(self._tail)
        detail = next(
            (ln for ln in reversed(tail) if "Error" in ln or "error:" in ln or "Exception" in ln),
            tail[-1] if tail else "no output",
        )
        where = f"while rendering {nxt}" if nxt and self._scene_ready else "while loading the model"
        return f"Blender stopped {where} (exit code {code}): {detail.strip()[:200]}"

    def wait(self, poll: float = 0.5) -> Progress:
        while self.running():
            time.sleep(poll)
        return self.progress()

    def cancel(self) -> None:
        proc = self._proc
        if proc is None or proc.poll() is not None:
            return
        self._cancelled = True
        try:
            os.killpg(proc.pid, signal.SIGTERM)
            proc.wait(timeout=10)
        except (ProcessLookupError, subprocess.TimeoutExpired):
            try:
                os.killpg(proc.pid, signal.SIGKILL)
            except ProcessLookupError:
                pass
