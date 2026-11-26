"""Run render_job.py in a background Blender and follow its progress. Standard library only.

The command line is the queue's own (renderq.blender.blender_command, vendored), pointed at the
vendored render_job.py: `caffeinate -i <this Blender> -b --factory-startup --python-exit-code 1
-P render_job.py -- job.json`. A reader thread copies Blender's output to a log and counts
RENDERQ_MARK lines; the panel polls `progress()` from a timer, so the student's Blender window
stays usable.

Failure handling (student-blender/README.md, "Failure handling"):

- caffeinate and Blender run in their own process group. Stop sends SIGTERM to the group and
  returns at once; a helper thread sends SIGKILL if the group is still there after KILL_AFTER
  seconds (a Blender stuck in a long operation may not act on SIGTERM).
- A tiny `/bin/sh` watchdog in its own session ends the group if the student's Blender goes away
  without unregistering the add-on (crash, Force Quit). `kill_all()` runs from atexit and
  unregister for the clean cases.
- `progress()` never waits on the child: it is called from the UI thread every half second.
- At most one render per output folder at a time, across Blender processes (`OutputLock`).
- After a stop or a failure, `*.part.png` files render_job.py was writing are removed. PNGs of
  finished views stay (they are complete: render_job.py renames each one into place).
"""

from __future__ import annotations

import os
import signal
import subprocess
import threading
import time
import weakref
from collections import deque
from dataclasses import dataclass, field
from pathlib import Path
from typing import TextIO

try:
    import fcntl
except ImportError:  # pragma: no cover - not macOS or Linux
    fcntl = None  # type: ignore[assignment]

MARK = "RENDERQ_MARK"
KILL_AFTER = 3.0
"""Seconds between SIGTERM and SIGKILL when stopping a render."""
WATCHDOG_PERIOD = 1
"""Seconds between the watchdog's checks that the student's Blender is still running."""

# Every RenderRun still alive, so atexit and unregister can end them all.
_RUNS: weakref.WeakSet[RenderRun] = weakref.WeakSet()

# The watchdog: while the parent (the student's Blender) is alive, wait; if the render's process
# group outlives it, end the group. If the group ends first, exit without signalling anything.
WATCHDOG = """
parent=$1; group=$2; period=$3
while kill -0 "$parent" 2>/dev/null; do
  kill -0 "-$group" 2>/dev/null || exit 0
  sleep "$period"
done
kill -TERM "-$group" 2>/dev/null || exit 0
sleep 3
kill -KILL "-$group" 2>/dev/null
exit 0
"""


@dataclass
class Progress:
    state: str  # "starting", "rendering", "done", "failed", "cancelled"
    fraction: float
    message: str
    done_views: list[str] = field(default_factory=list)


class Busy(RuntimeError):
    """Another render (in this Blender or another one) is writing to the same output folder."""


class OutputLock:
    """An advisory lock (flock) on a file named after the output folder. The OS drops it if the
    process holding it dies, so a crash never leaves a stale lock behind."""

    def __init__(self, path: Path) -> None:
        self.path = path
        self._fd: int | None = None

    def acquire(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        fd = os.open(self.path, os.O_RDWR | os.O_CREAT, 0o644)
        if fcntl is not None:
            try:
                fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError:
                os.close(fd)
                raise Busy(str(self.path)) from None
        self._fd = fd

    def release(self) -> None:
        fd, self._fd = self._fd, None
        if fd is not None:
            os.close(fd)  # closing drops the flock

    @property
    def held(self) -> bool:
        return self._fd is not None


def describe_exit(code: int) -> str:
    """How Blender ended, as the end of "Blender stopped …: ". On macOS the Popen pid is Blender
    itself (`caffeinate -i cmd` execs cmd and forks a helper that holds the power assertion), so
    a signal shows as a negative code; 128 + N is handled too, for a wrapper that reports it so."""
    sig = -code if code < 0 else code - 128 if code > 128 else 0
    if sig == signal.SIGKILL:
        return "it was killed (signal 9); the Mac may have run out of memory, or it was force-quit"
    if sig == signal.SIGSEGV:
        return "it crashed (signal 11)"
    if sig:
        try:
            name = signal.Signals(sig).name
        except ValueError:
            name = f"signal {sig}"
        return f"it was stopped by {name}"
    return f"it exited with code {code}"


class RenderRun:
    def __init__(
        self,
        command: list[str],
        view_ids: list[str],
        log_path: Path,
        *,
        out_dir: Path | None = None,
        lock: OutputLock | None = None,
    ) -> None:
        self.command = command
        self.view_ids = view_ids
        self.log_path = log_path
        self.out_dir = out_dir
        self.lock = lock
        self._lock = threading.Lock()
        self._done: list[str] = []
        self._scene_ready = False
        self._all_done = False
        self._tail: deque[str] = deque(maxlen=40)
        self._cancelled = False
        self._log_error: str | None = None
        self._proc: subprocess.Popen[str] | None = None
        self._reader: threading.Thread | None = None
        self._watchdog: subprocess.Popen[bytes] | None = None
        self._final: Progress | None = None
        self._exit_at: float | None = None
        self.started = 0.0
        self.returncode: int | None = None

    # -- starting ---------------------------------------------------------------------------

    def _open_log(self) -> TextIO:
        self.log_path.parent.mkdir(parents=True, exist_ok=True)
        return self.log_path.open("w", encoding="utf-8")

    def start(self) -> None:
        self.started = time.monotonic()
        try:
            log = self._open_log()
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
        except BaseException:
            self._release()
            raise
        _RUNS.add(self)
        self._reader = threading.Thread(target=self._pump, args=(log,), daemon=True)
        self._reader.start()
        self._start_watchdog()

    def _start_watchdog(self) -> None:
        proc = self._proc
        if proc is None or not Path("/bin/sh").exists():
            return
        try:
            self._watchdog = subprocess.Popen(
                [
                    "/bin/sh",
                    "-c",
                    WATCHDOG,
                    "renderkit-watchdog",
                    str(os.getpid()),
                    str(proc.pid),
                    str(WATCHDOG_PERIOD),
                ],
                stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                start_new_session=True,
            )
        except OSError:
            self._watchdog = None  # atexit and unregister still end the render

    def _pump(self, log: TextIO | None) -> None:
        """Drain Blender's output until it closes. A log that can't be written (disk full) must
        not stop the draining: Blender would block on a full pipe and hang forever."""
        proc = self._proc
        assert proc is not None and proc.stdout is not None
        try:
            for line in proc.stdout:
                if log is not None:
                    try:
                        log.write(line)
                        log.flush()
                    except (OSError, ValueError) as e:
                        self._log_error = str(e)
                        log = None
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
        finally:
            if log is not None:
                try:
                    log.close()
                except OSError:
                    pass

    # -- following --------------------------------------------------------------------------

    @property
    def pid(self) -> int | None:
        return self._proc.pid if self._proc is not None else None

    def running(self) -> bool:
        return self._proc is not None and self._proc.poll() is None

    def progress(self) -> Progress:
        """Never blocks: the panel calls this on Blender's UI thread."""
        if self._final is not None:
            return self._final
        proc = self._proc
        code = proc.poll() if proc is not None else -1
        if code is None:
            return self._live()
        # Blender has exited. Give the reader thread a moment to read the last lines (all-done
        # can arrive just after the exit), but never wait for it: a leftover process can hold
        # the pipe open.
        if self._exit_at is None:
            self._exit_at = time.monotonic()
        if self._reader is not None and self._reader.is_alive() and time.monotonic() - self._exit_at < 2.0:
            return self._live()
        return self._finish(code)

    def _live(self) -> Progress:
        with self._lock:
            done = list(self._done)
            ready = self._scene_ready
        total = max(1, len(self.view_ids))
        if self._cancelled:
            return Progress("rendering", 0.1 + 0.9 * len(done) / total, "Stopping…", done)
        if not ready:
            return Progress("starting", 0.05, "Loading the model and building the scene…", done)
        nxt = next((v for v in self.view_ids if v not in done), None)
        frac = 0.1 + 0.9 * len(done) / total
        label = f"Rendering {nxt} ({len(done) + 1} of {total})…" if nxt else "Finishing…"
        return Progress("rendering", frac, label, done)

    def _finish(self, code: int) -> Progress:
        with self._lock:
            done = list(self._done)
            all_done = self._all_done
        self.returncode = code
        total = max(1, len(self.view_ids))
        secs = time.monotonic() - self.started
        missing = [v for v in done if self.out_dir is not None and not (self.out_dir / f"{v}.png").is_file()]
        if self._cancelled:
            kept = f" The {len(done)} finished view(s) are in the folder." if done else ""
            p = Progress("cancelled", 0.0, f"Stopped after {len(done)} of {total} views.{kept}", done)
        elif code == 0 and all_done and not missing:
            p = Progress("done", 1.0, f"Rendered {len(done)} views in {secs:.0f} s.", done)
        elif code == 0 and all_done:
            p = Progress("failed", 0.0, f"Blender finished, but {', '.join(missing)}.png is missing.", done)
        else:
            p = Progress("failed", 0.0, self.failure_message(code, done), done)
        if self._proc is not None and _group_alive(self._proc.pid):
            # Blender is gone but something it started still holds the group: end it too.
            _signal_group(self._proc.pid, signal.SIGKILL)
        if self._watchdog is not None:
            self._watchdog.poll()  # reap it if it has already seen the group go
        if p.state != "done":
            self._clean_partial()
        self._release()
        self._final = p
        return p

    def failure_message(self, code: int, done: list[str]) -> str:
        nxt = next((v for v in self.view_ids if v not in done), None)
        with self._lock:
            tail = list(self._tail)
        detail = next(
            (ln for ln in reversed(tail) if "Error" in ln or "error:" in ln or "Exception" in ln),
            tail[-1] if tail else "no output",
        )
        why = describe_exit(code)
        last = detail.strip()[:200].rstrip(".")
        if not self._scene_ready:
            return (
                f"Blender couldn't load the model: {why}. Last message: {last}. "
                "Try exporting the GLB from Onshape again."
            )
        where = f"while rendering {nxt}" if nxt else "after the last view"
        kept = f" {len(done)} finished view(s) are in the folder." if done else ""
        return f"Blender stopped {where}: {why}. Last message: {last}.{kept}"

    def wait(self, poll: float = 0.5) -> Progress:
        while True:
            p = self.progress()
            if p.state in ("done", "failed", "cancelled"):
                return p
            time.sleep(poll)

    # -- stopping ---------------------------------------------------------------------------

    def cancel(self, wait: bool = False) -> None:
        """Stop the render. Returns at once (the escalation to SIGKILL runs on a helper thread)
        unless wait=True, which blocks until the group is gone (atexit, unregister)."""
        proc = self._proc
        if proc is None or (proc.poll() is not None and not _group_alive(proc.pid)):
            return
        self._cancelled = True
        _signal_group(proc.pid, signal.SIGTERM)
        if wait:
            self._escalate(proc)
        else:
            threading.Thread(target=self._escalate, args=(proc,), daemon=True).start()

    def _escalate(self, proc: subprocess.Popen[str]) -> None:
        deadline = time.monotonic() + KILL_AFTER
        while time.monotonic() < deadline:
            proc.poll()  # reap caffeinate so its zombie doesn't keep the group alive
            if not _group_alive(proc.pid):
                break
            time.sleep(0.05)
        else:
            _signal_group(proc.pid, signal.SIGKILL)
        try:
            proc.wait(timeout=5)
        except subprocess.TimeoutExpired:
            pass

    def _release(self) -> None:
        _RUNS.discard(self)
        if self.lock is not None:
            self.lock.release()

    def _clean_partial(self) -> None:
        """render_job.py writes `<view>.png.part.png` and renames it when the view is done, so a
        stopped or crashed render can leave one behind. Finished PNGs stay."""
        if self.out_dir is None:
            return
        for v in self.view_ids:
            try:
                (self.out_dir / f"{v}.png.part.png").unlink(missing_ok=True)
            except OSError:
                pass


def _group_alive(pgid: int) -> bool:
    try:
        os.killpg(pgid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    return True


def _signal_group(pgid: int, sig: int) -> None:
    try:
        os.killpg(pgid, sig)
    except (ProcessLookupError, PermissionError):
        pass


def kill_all() -> None:
    """End every render this Blender started (atexit, and the add-on's unregister)."""
    for run in list(_RUNS):
        run.cancel(wait=True)
        run.progress()
