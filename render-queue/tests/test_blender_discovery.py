"""Finding the pinned Blender among several installs (ADR 0003)."""

from __future__ import annotations

import stat
from pathlib import Path

import pytest

from renderq.blender import blender_candidates, find_pinned_blender
from renderq.config import AUTO, DEFAULT_BLENDER, Config, resolve_blender


def fake_app(apps: Path, name: str, version: str) -> Path:
    binary = apps / name / "Contents" / "MacOS" / "Blender"
    binary.parent.mkdir(parents=True)
    binary.write_text(f'#!/bin/sh\necho "Blender {version}"\necho "build date: fake"\n')
    binary.chmod(binary.stat().st_mode | stat.S_IXUSR)
    return binary


@pytest.fixture
def apps(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    monkeypatch.setenv("PATH", str(tmp_path / "empty-bin"))  # no `blender` on PATH
    d = tmp_path / "Applications"
    d.mkdir()
    return d


def test_pinned_version_wins_over_other_installs(apps: Path) -> None:
    fake_app(apps, "Blender.app", "5.3.0")
    lts = fake_app(apps, "Blender 5.2.app", "5.2.5")
    assert len(blender_candidates([apps])) == 2
    assert find_pinned_blender("5.2", [apps]) == str(lts)
    assert find_pinned_blender("5.3", [apps]) == str(apps / "Blender.app" / "Contents" / "MacOS" / "Blender")


def test_prefix_matches_whole_version_parts(apps: Path) -> None:
    fake_app(apps, "Blender.app", "5.21.0")
    assert find_pinned_blender("5.2", [apps]) is None


def test_no_match_returns_none(apps: Path) -> None:
    fake_app(apps, "Blender.app", "5.3.0")
    assert find_pinned_blender("5.2", [apps]) is None


def test_explicit_path_is_kept() -> None:
    cfg = resolve_blender(Config(blender_path="/opt/blender/blender"))
    assert cfg.blender_path == "/opt/blender/blender"


def test_auto_falls_back_to_default_path(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("renderq.blender.find_pinned_blender", lambda pin, search_dirs=None: None)
    cfg = resolve_blender(Config(blender_path=AUTO, blender_version="9.9"))
    assert cfg.blender_path == DEFAULT_BLENDER
