"""Tests for spike_docs.py and the --write-docs options of the S1/S2 tools."""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))

import check_palette  # noqa: E402
import inspect_glb  # noqa: E402
import spike_docs  # noqa: E402
import synth  # noqa: E402

ROOT = Path(__file__).resolve().parents[3]


def test_committed_docs_have_every_template_block() -> None:
    for spike, template in spike_docs.TEMPLATES.items():
        committed = (ROOT / "docs/spikes" / f"{spike}.md").read_text(encoding="utf-8")
        assert spike_docs.block_names(committed) == spike_docs.block_names(template), spike


def test_section_builders_cover_the_templates(tmp_path: Path) -> None:
    glb = synth.write_glb(tmp_path / "RK-02_medium_zup.glb", synth.rk02())
    s1 = inspect_glb.s1_sections([inspect_glb.inspect_file(glb)])
    s2 = check_palette.s2_sections([check_palette.check_file(glb)])
    assert set(s1) | {"generated"} == set(spike_docs.block_names(spike_docs.S1_TEMPLATE))
    assert set(s2) | {"generated"} == set(spike_docs.block_names(spike_docs.S2_TEMPLATE))


def test_fill_replaces_only_blocks() -> None:
    text = "intro\n" + spike_docs.block("a") + "\nmiddle\n" + spike_docs.block("b") + "\nend\n"
    out = spike_docs.fill(text, {"a": "AAA"})
    assert "<!-- generated:a -->\nAAA\n<!-- /generated:a -->" in out
    assert spike_docs.PLACEHOLDER in out  # b untouched
    assert out.startswith("intro\n") and "\nmiddle\n" in out and out.endswith("end\n")
    with pytest.raises(KeyError):
        spike_docs.fill(text, {"nope": "x"})


def test_init_writes_templates_once(tmp_path: Path) -> None:
    assert sorted(p.name for p in spike_docs.init(tmp_path)) == ["S1.md", "S2.md"]
    (tmp_path / "S1.md").write_text("mine", encoding="utf-8")
    assert spike_docs.init(tmp_path) == []
    assert (tmp_path / "S1.md").read_text(encoding="utf-8") == "mine"


def test_write_docs_end_to_end_keeps_bills_edits(tmp_path: Path) -> None:
    glb_dir = tmp_path / "glb"
    synth.write_fixture_set(glb_dir, ("RK-01", "RK-02"))
    docs = tmp_path / "docs"

    assert inspect_glb.main([str(glb_dir), "--write-docs", "--docs-dir", str(docs)]) == 0
    assert check_palette.main([str(glb_dir), "--write-docs", "--docs-dir", str(docs)]) == 0
    s1 = (docs / "S1.md").read_text(encoding="utf-8")
    s2 = (docs / "S2.md").read_text(encoding="utf-8")
    assert spike_docs.PLACEHOLDER not in s1 and spike_docs.PLACEHOLDER not in s2
    assert "| RK-01_medium_yup.glb | medium | yup / yup |" in s1
    assert "| RK-02_medium_zup.glb | S5 | S5 | 201, 60, 60 | 201, 60, 60 | +0, +0, +0 | 0 | yes | yes |" in s2
    assert "**distinguishable**" in s2

    # Bill writes his decision; a rerun with a drifted export refreshes tables and keeps it.
    s2 = s2.replace("- Match tolerance: keep 2 / change to:", "- Match tolerance: keep 2 (Bill)")
    (docs / "S2.md").write_text(s2, encoding="utf-8")
    synth.write_glb(glb_dir / "RK-02_medium_zup.glb", synth.rk02(overrides={"S5": (200, 60, 60)}))
    assert check_palette.main([str(glb_dir / "RK-02_medium_zup.glb"), "--write-docs", "--docs-dir", str(docs)]) == 0
    s2 = (docs / "S2.md").read_text(encoding="utf-8")
    assert "- Match tolerance: keep 2 (Bill)" in s2
    assert "**NOT distinguishable**" in s2
    assert "RK-02_fine_yup.glb" not in s2
