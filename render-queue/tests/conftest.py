"""Shared fixtures. Every test gets a temporary RENDERKIT_HOME, an in-memory keyring, and a
network guard: any attempt to open an internet socket fails the test."""

from __future__ import annotations

import os
import socket
import stat
import sys
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import keyring
import keyring.backend
import pytest

TESTS = Path(__file__).resolve().parent
sys.path.insert(0, str(TESTS))


# -- slow tests -------------------------------------------------------------------------------
#
# @pytest.mark.slow (registered in pytest.ini and pyproject.toml) marks tests that run the real
# Blender many times, such as the end-to-end run on the RK stand-ins. The default `pytest` skips
# them to stay fast. They run when RENDERQ_SLOW=1, and in the CI Blender job, which sets
# RENDERQ_TEST_BLENDER.


def run_slow() -> bool:
    return os.environ.get("RENDERQ_SLOW") == "1" or bool(os.environ.get("RENDERQ_TEST_BLENDER"))


def pytest_collection_modifyitems(config: pytest.Config, items: list[pytest.Item]) -> None:
    if run_slow():
        return
    skip = pytest.mark.skip(reason="slow; set RENDERQ_SLOW=1 to run (the CI Blender job runs it)")
    for item in items:
        if "slow" in item.keywords:
            item.add_marker(skip)


# -- network guard ----------------------------------------------------------------------------


class NetworkBlocked(AssertionError):
    pass


_real_connect = socket.socket.connect
_real_connect_ex = socket.socket.connect_ex


def _is_local_unix(sock: socket.socket) -> bool:
    return getattr(socket, "AF_UNIX", None) is not None and sock.family == socket.AF_UNIX


def _guard_connect(self: socket.socket, address: Any) -> None:
    if _is_local_unix(self):
        return _real_connect(self, address)
    raise NetworkBlocked(f"test tried to open a network socket to {address!r}")


def _guard_connect_ex(self: socket.socket, address: Any) -> int:
    if _is_local_unix(self):
        return _real_connect_ex(self, address)
    raise NetworkBlocked(f"test tried to open a network socket to {address!r}")


def _guard_create_connection(address: Any, *args: Any, **kwargs: Any) -> socket.socket:
    raise NetworkBlocked(f"test tried to open a network connection to {address!r}")


def _guard_getaddrinfo(host: Any, *args: Any, **kwargs: Any) -> Any:
    raise NetworkBlocked(f"test tried to resolve {host!r}")


@pytest.fixture(autouse=True)
def no_network(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(socket.socket, "connect", _guard_connect)
    monkeypatch.setattr(socket.socket, "connect_ex", _guard_connect_ex)
    monkeypatch.setattr(socket, "create_connection", _guard_create_connection)
    monkeypatch.setattr(socket, "getaddrinfo", _guard_getaddrinfo)


# -- keyring ----------------------------------------------------------------------------------


class MemoryKeyring(keyring.backend.KeyringBackend):
    priority = 1  # type: ignore[assignment]

    def __init__(self) -> None:
        super().__init__()
        self.store: dict[tuple[str, str], str] = {}

    def get_password(self, service: str, username: str) -> str | None:
        return self.store.get((service, username))

    def set_password(self, service: str, username: str, password: str) -> None:
        self.store[(service, username)] = password

    def delete_password(self, service: str, username: str) -> None:
        self.store.pop((service, username), None)


@pytest.fixture(autouse=True)
def fake_keyring() -> Iterator[MemoryKeyring]:
    """Tests never read the real macOS Keychain."""
    old = keyring.get_keyring()
    kr = MemoryKeyring()
    keyring.set_keyring(kr)
    yield kr
    keyring.set_keyring(old)


# -- runtime home -----------------------------------------------------------------------------


@pytest.fixture(autouse=True)
def renderkit_home(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    home = tmp_path / "renderkit-home"
    monkeypatch.setenv("RENDERKIT_HOME", str(home))
    return home


# -- fake Blender and ffmpeg ------------------------------------------------------------------

FAKE_BLENDER = r"""
import json, os, sys, time
from pathlib import Path
from PIL import Image

args = sys.argv[1:]
if "--version" in args:
    print("Blender 5.2.5 (fake)")
    sys.exit(0)
if "--python-expr" in args:
    print("RENDERQ_METAL Fake M5 GPU")
    sys.exit(0)

state = Path(os.environ["FAKE_BLENDER_STATE"])
mode = state.read_text().strip() if state.exists() else "ok"
calls = state.with_suffix(".calls")
calls.write_text(str(int(calls.read_text()) + 1 if calls.exists() else 1))

job = json.loads(Path(args[args.index("--") + 1]).read_text())
out = Path(job["outputDir"])
out.mkdir(parents=True, exist_ok=True)
print("RENDERQ_MARK scene-ready CPU", flush=True)
if mode == "hang":
    time.sleep(60)
w, h = job["render"]["width"], job["render"]["height"]
for i, v in enumerate(job["views"]):
    p = out / f"{v['id']}.png"
    if p.exists():
        continue
    if mode == "fail_after_first" and i == 1:
        print("fake crash", flush=True)
        sys.exit(1)
    if mode == "wrong_size":
        w, h = w + 1, h
    Image.new("RGB", (w, h), (120, 30, 30)).save(p)
    print("RENDERQ_MARK view-done", v["id"], "0.1", flush=True)
tt = job.get("turntable")
if tt:
    d = out / "turntable"
    d.mkdir(exist_ok=True)
    for i in range(tt["frames"]):
        Image.new("RGB", (tt["width"], tt["height"]), (30, 30, 120)).save(d / f"frame_{i:04d}.png")
        print("RENDERQ_MARK frame-done", i, flush=True)
(out / "blender_info.json").write_text(json.dumps({"blender": "fake", "views": {}}))
print("RENDERQ_MARK all-done", flush=True)
"""

FAKE_FFMPEG = r"""
import os, sys
if "-version" in sys.argv:
    print("ffmpeg version fake --enable-libx264")
    sys.exit(0)
if os.environ.get("FAKE_FFMPEG_FAIL"):
    print("fake ffmpeg failure")
    sys.exit(1)
open(sys.argv[-1], "wb").write(b"fake mp4")
"""


def _write_exe(path: Path, body: str) -> Path:
    path.write_text(f"#!{sys.executable}\n{body}", encoding="utf-8")
    path.chmod(path.stat().st_mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)
    return path


class Fakes:
    def __init__(self, root: Path) -> None:
        self.root = root
        self.blender = _write_exe(root / "fake_blender.py", FAKE_BLENDER)
        self.ffmpeg = _write_exe(root / "fake_ffmpeg.py", FAKE_FFMPEG)
        self.state = root / "blender.state"

    def mode(self, mode: str) -> None:
        self.state.write_text(mode)

    @property
    def calls(self) -> int:
        p = self.state.with_suffix(".calls")
        return int(p.read_text()) if p.exists() else 0


def write_config(home: Path, **lines: str) -> None:
    home.mkdir(parents=True, exist_ok=True)
    body = "\n".join(f"{k} = {v}" for k, v in lines.items())
    (home / "config.toml").write_text(body + "\n", encoding="utf-8")


@pytest.fixture
def fakes(tmp_path: Path, renderkit_home: Path, monkeypatch: pytest.MonkeyPatch) -> Fakes:
    f = Fakes(tmp_path)
    monkeypatch.setenv("FAKE_BLENDER_STATE", str(f.state))
    write_config(
        renderkit_home,
        blender_path=f'"{f.blender}"',
        ffmpeg_path=f'"{f.ffmpeg}"',
        caffeinate="false",
        assets_cache=f'"{tmp_path / "assets-cache"}"',
    )
    return f


@pytest.fixture
def sample_glb(tmp_path: Path) -> Path:
    from glbgen import sample_cubes, write_glb

    d = tmp_path / "submissions"
    d.mkdir()
    return write_glb(d / "robot_arm.glb", sample_cubes())
