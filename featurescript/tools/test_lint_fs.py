"""Tests for lint_fs.py. Run: python -m pytest featurescript/tools"""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))

import lint_fs  # noqa: E402

V = lint_fs.fs_std_version()
HEADER = f'FeatureScript {V};\nimport(path : "onshape/std/common.fs", version : "{V}.0");\n'
IMPORT_RM = '// rk-import: RenderMaterial.fs\nimport(path : "X", version : "Y");\n'


def lint_text(tmp_path: Path, text: str, name: str = "Probe.fs") -> list[str]:
    path = tmp_path / name
    path.write_text(text, encoding="utf-8")
    return [p.message for p in lint_fs.lint([path])]


def test_repo_sources_pass() -> None:
    problems = lint_fs.lint(lint_fs.default_files())
    assert problems == [], "\n".join(map(str, problems))


def test_repo_has_the_expected_files() -> None:
    names = {p.name for p in lint_fs.default_files()}
    assert {
        "RenderKitMaterials.fs",
        "RenderMaterial.fs",
        "RenderRequest.fs",
        "RenderCheck.fs",
        "CalibrationScene.fs",
        "SwatchBoard.fs",
        "S5Probe.fs",
    } <= names


def test_clean_probe_passes(tmp_path: Path) -> None:
    text = HEADER + IMPORT_RM + 'const a = { "family" : RenderFamily.STEEL, "x" : RENDER_PALETTE["steel.natural"] };\n'
    assert lint_text(tmp_path, text) == []


def test_wrong_header_version(tmp_path: Path) -> None:
    text = 'FeatureScript 9999;\nimport(path : "onshape/std/common.fs", version : "9999.0");\n'
    messages = lint_text(tmp_path, text)
    assert any("first line" in m for m in messages)
    assert any("std import version" in m for m in messages)


@pytest.mark.parametrize(
    "snippet, expected",
    [
        ("function f() { return [1, 2; }", "unmatched '}'"),
        ("function f() { if (true) { }", "unclosed '{'"),
        ("const x = (1 + 2));", "unmatched ')'"),
    ],
)
def test_unbalanced(tmp_path: Path, snippet: str, expected: str) -> None:
    messages = lint_text(tmp_path, HEADER + snippet + "\n")
    assert any(expected in m for m in messages), messages


def test_brackets_in_strings_and_comments_are_ignored(tmp_path: Path) -> None:
    text = HEADER + '// a ( comment {\n/* block ] */\nconst s = "text with ) and }";\n'
    assert lint_text(tmp_path, text) == []


def test_unknown_enum_value(tmp_path: Path) -> None:
    messages = lint_text(tmp_path, HEADER + IMPORT_RM + "const a = AnodizedColor.CHARTREUSE;\n")
    assert messages == ["AnodizedColor has no value CHARTREUSE"]


def test_misspelled_enum(tmp_path: Path) -> None:
    messages = lint_text(tmp_path, HEADER + IMPORT_RM + "const a = RenderFamly.STEEL;\n")
    assert messages == ["unknown enum RenderFamly (in RenderFamly.STEEL)"]


def test_enum_in_comment_is_ignored(tmp_path: Path) -> None:
    assert lint_text(tmp_path, HEADER + "// RenderFamly.STEEL is fine in a comment\n") == []


def test_std_enum_allowed(tmp_path: Path) -> None:
    assert lint_text(tmp_path, HEADER + "const q = EntityType.BODY;\n") == []


def test_unknown_render_constant(tmp_path: Path) -> None:
    messages = lint_text(tmp_path, HEADER + "const a = RENDER_PALLETE;\n")
    assert messages == ["RENDER_PALLETE is not declared in any .fs file"]


def test_import_without_marker(tmp_path: Path) -> None:
    messages = lint_text(tmp_path, HEADER + 'import(path : "abc", version : "def");\n')
    assert any("needs a `// rk-import" in m for m in messages)


def test_import_marker_to_missing_file(tmp_path: Path) -> None:
    text = HEADER + '// rk-import: Nope.fs\nimport(path : "abc", version : "def");\n'
    assert any("Nope.fs not found" in m for m in lint_text(tmp_path, text))


def test_marker_without_import(tmp_path: Path) -> None:
    text = HEADER + "// rk-import: RenderMaterial.fs\nconst a = 1;\n"
    assert any("directly above an import" in m for m in lint_text(tmp_path, text))


def test_render_request_must_cover_presets(tmp_path: Path) -> None:
    real = (lint_fs.SRC / "RenderRequest.fs").read_text(encoding="utf-8")
    broken = real.replace('"studio_night"', '"studio_nite"')
    messages = lint_text(tmp_path, broken, name="RenderRequest.fs")
    assert messages == ['environments.json id "studio_night" is missing from Render Request']


def test_main_exit_codes(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    assert lint_fs.main([]) == 0
    bad = tmp_path / "Bad.fs"
    bad.write_text(HEADER + "const a = (;\n", encoding="utf-8")
    assert lint_fs.main([str(bad)]) == 1
    assert "Bad.fs:3" in capsys.readouterr().out


def test_eval_lambda_needs_no_header(tmp_path: Path) -> None:
    text = "// rk-eval-lambda: test\nfunction(context is Context, queries is map)\n{\n    return PropertyType.NAME;\n}\n"
    assert lint_text(tmp_path, text) == []


def test_eval_lambda_rejects_header_and_non_function(tmp_path: Path) -> None:
    text = f"// rk-eval-lambda: test\n{HEADER}const x = 1;\n"
    messages = lint_text(tmp_path, text)
    assert any("must start with `function(" in m for m in messages)
    assert any("can't have a FeatureScript header" in m for m in messages)
