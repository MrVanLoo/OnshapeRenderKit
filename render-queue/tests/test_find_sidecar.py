"""Pairing a booth setup file with its GLB (renderq.cli.find_sidecar)."""

from __future__ import annotations

from pathlib import Path

from renderq.cli import find_sidecar


def _touch(folder: Path, *names: str) -> None:
    for n in names:
        (folder / n).write_text("{}")


def test_booth_name_pairs_exactly(tmp_path: Path) -> None:
    _touch(tmp_path, "Rivera-Gearbox.glb", "Rivera-Gearbox.renderbooth.json", "Other.renderbooth.json")
    assert find_sidecar(tmp_path / "Rivera-Gearbox.glb", False) == tmp_path / "Rivera-Gearbox.renderbooth.json"


def test_glb_dot_name_still_pairs(tmp_path: Path) -> None:
    _touch(tmp_path, "arm.glb", "arm.glb.renderbooth.json")
    assert find_sidecar(tmp_path / "arm.glb", False) == tmp_path / "arm.glb.renderbooth.json"


def test_exact_name_beats_browser_duplicate(tmp_path: Path) -> None:
    _touch(tmp_path, "arm.glb", "arm.renderbooth.json", "arm (1).renderbooth.json")
    assert find_sidecar(tmp_path / "arm.glb", False) == tmp_path / "arm.renderbooth.json"


def test_browser_duplicate_on_setup_file(tmp_path: Path) -> None:
    _touch(tmp_path, "arm.glb", "arm (1).renderbooth.json", "leg.glb", "leg.renderbooth.json")
    assert find_sidecar(tmp_path / "arm.glb", False) == tmp_path / "arm (1).renderbooth.json"


def test_browser_duplicate_on_glb(tmp_path: Path) -> None:
    _touch(tmp_path, "arm (2).glb", "arm.renderbooth.json")
    assert find_sidecar(tmp_path / "arm (2).glb", False) == tmp_path / "arm.renderbooth.json"


def test_two_duplicates_are_ambiguous(tmp_path: Path) -> None:
    _touch(tmp_path, "arm.glb", "arm (1).renderbooth.json", "arm (2).renderbooth.json", "leg.glb")
    assert find_sidecar(tmp_path / "arm.glb", False) is None


def test_different_names_do_not_pair(tmp_path: Path) -> None:
    _touch(tmp_path, "arm.glb", "armature.renderbooth.json", "leg.glb")
    assert find_sidecar(tmp_path / "arm.glb", False) is None


def test_single_in_folder_fallback_unchanged(tmp_path: Path) -> None:
    _touch(tmp_path, "arm.glb", "setup-20261125-1530.renderbooth.json")
    assert find_sidecar(tmp_path / "arm.glb", True) == tmp_path / "setup-20261125-1530.renderbooth.json"
