#!/usr/bin/env python3
"""Static sanity checks for the Render Kit FeatureScript sources.

FeatureScript only runs inside Onshape, so this catches typos before a paste session. It is no
substitute for Onshape: it doesn't parse FeatureScript, type-check, or know the std library.

Checks, per .fs file under featurescript/src and featurescript/dev:

  header     first line is `FeatureScript <V>;` and the std import uses version "<V>.0", where V is
             FS_STD_VERSION in shared/codegen/gen.py (docs/adr/0002 pins it). An evaluation lambda
             (first line `// rk-eval-lambda: ...`, POSTed to the FeatureScript endpoint, such as
             dev/S5Probe.fs) instead has no header or imports and starts with `function(`
  brackets   (), {}, [] balance, ignoring strings and comments
  imports    every non-std import is preceded by `// rk-import: <path>` naming a file under
             featurescript/src that exists
  enums      every `Enum.VALUE` names a value of an enum declared in these files, or a std enum we use
  constants  every RENDER_* / RENDER_KIT_* name used is declared with `const` in these files
  presets    RenderRequest.fs mentions every view and environment id and every queue still output id

  python featurescript/tools/lint_fs.py [files...]      exit 1 and list problems if any check fails

Standard library only.
"""

from __future__ import annotations

import json
import re
import sys
from collections.abc import Iterable
from dataclasses import dataclass, field
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
FS_ROOT = ROOT / "featurescript"
SRC = FS_ROOT / "src"
GEN_PY = ROOT / "shared" / "codegen" / "gen.py"
PRESETS = ROOT / "shared" / "presets"

# Std enums the sources use. Add here when a source starts using another one.
STD_ENUMS = {"EntityType", "BodyType", "PropertyType", "DebugColor", "UIHint", "BooleanOperationType"}
# Output presets that are not a Render Request "Output size" choice.
NON_REQUEST_OUTPUTS = {"turntable", "ci"}

MARKER = re.compile(r"^\s*//\s*rk-import:\s*(\S+)\s*$")
IMPORT = re.compile(r'^\s*(?:export\s+)?import\s*\(\s*path\s*:\s*"([^"]*)"\s*,\s*version\s*:\s*"([^"]*)"\s*\)\s*;')
ENUM_DECL = re.compile(r"\benum\s+([A-Z]\w*)\s*\{")
ENUM_REF = re.compile(r"\b([A-Z][A-Za-z0-9]*)\.([A-Z][A-Z0-9_]*)\b")
CONST_DECL = re.compile(r"\bconst\s+([A-Z][A-Z0-9_]*)\b")
RK_CONST_REF = re.compile(r"\b(RENDER_[A-Z0-9_]+)\b")


@dataclass
class Problem:
    path: Path
    line: int
    message: str

    def __str__(self) -> str:
        try:
            rel = self.path.relative_to(ROOT)
        except ValueError:
            rel = self.path
        return f"{rel}:{self.line}: {self.message}"


@dataclass
class Source:
    path: Path
    text: str
    code: str = field(init=False)  # comments blanked, string contents blanked, same line structure

    def __post_init__(self) -> None:
        self.code = strip_comments_and_strings(self.text)

    def line_of(self, offset: int) -> int:
        return self.text.count("\n", 0, offset) + 1


def fs_std_version(gen_py: Path = GEN_PY) -> str:
    m = re.search(r'^FS_STD_VERSION\s*=\s*"([^"]*)"', gen_py.read_text(encoding="utf-8"), re.M)
    if not m:
        raise SystemExit(f"lint_fs: FS_STD_VERSION not found in {gen_py}")
    return m.group(1)


def strip_comments_and_strings(text: str) -> str:
    """Replace comment text and string contents with spaces, keeping newlines and the quotes."""
    out: list[str] = []
    i, n = 0, len(text)
    while i < n:
        ch = text[i]
        if text.startswith("//", i):
            j = text.find("\n", i)
            j = n if j == -1 else j
            out.append(" " * (j - i))
            i = j
        elif text.startswith("/*", i):
            j = text.find("*/", i + 2)
            j = n if j == -1 else j + 2
            out.append(re.sub(r"[^\n]", " ", text[i:j]))
            i = j
        elif ch == '"':
            j = i + 1
            while j < n and text[j] != '"':
                if text[j] == "\\":
                    j += 1
                if j < n and text[j] == "\n":
                    break
                j += 1
            out.append('"' + re.sub(r"[^\n]", " ", text[i + 1 : j]) + ('"' if j < n and text[j] == '"' else ""))
            i = j + 1
        else:
            out.append(ch)
            i += 1
    return "".join(out)


def check_header(src: Source, version: str) -> list[Problem]:
    problems: list[Problem] = []
    lines = src.text.split("\n")
    if not lines or lines[0].strip() != f"FeatureScript {version};":
        problems.append(Problem(src.path, 1, f"first line must be `FeatureScript {version};` (gen.py FS_STD_VERSION)"))
    std = [
        (i, m) for i, line in enumerate(lines, 1) if (m := IMPORT.match(line)) and m.group(1).startswith("onshape/std/")
    ]
    if not std:
        problems.append(Problem(src.path, 1, "missing std import (onshape/std/common.fs)"))
    for i, m in std:
        if m.group(2) != f"{version}.0":
            problems.append(Problem(src.path, i, f'std import version must be "{version}.0", found "{m.group(2)}"'))
    return problems


EVAL_LAMBDA = "// rk-eval-lambda"


def is_eval_lambda(src: Source) -> bool:
    return src.text.startswith(EVAL_LAMBDA)


def check_eval_lambda(src: Source) -> list[Problem]:
    problems: list[Problem] = []
    code = src.code.lstrip()
    if not re.match(r"function\s*\(\s*context\s+is\s+Context\b", code):
        problems.append(Problem(src.path, 1, "an rk-eval-lambda must start with `function(context is Context, ...)`"))
    for i, line in enumerate(src.text.split("\n"), 1):
        if re.match(r"^\s*(export\s+)?import\s*\(", line) or line.startswith("FeatureScript "):
            problems.append(Problem(src.path, i, "an rk-eval-lambda can't have a FeatureScript header or imports"))
    return problems


def check_brackets(src: Source) -> list[Problem]:
    pairs = {")": "(", "]": "[", "}": "{"}
    stack: list[tuple[str, int]] = []
    problems: list[Problem] = []
    for offset, ch in enumerate(src.code):
        if ch in "([{":
            stack.append((ch, offset))
        elif ch in pairs:
            if not stack or stack[-1][0] != pairs[ch]:
                problems.append(Problem(src.path, src.line_of(offset), f"unmatched '{ch}'"))
                return problems
            stack.pop()
    for ch, offset in stack:
        problems.append(Problem(src.path, src.line_of(offset), f"unclosed '{ch}'"))
    return problems


def check_imports(src: Source) -> list[Problem]:
    problems: list[Problem] = []
    lines = src.text.split("\n")
    for i, line in enumerate(lines):
        m = IMPORT.match(line)
        marker = MARKER.match(line)
        if marker:
            target = SRC / marker.group(1)
            if not target.is_file():
                problems.append(
                    Problem(src.path, i + 1, f"rk-import target featurescript/src/{marker.group(1)} not found")
                )
            if i + 1 >= len(lines) or not IMPORT.match(lines[i + 1]):
                problems.append(Problem(src.path, i + 1, "rk-import marker must sit directly above an import line"))
        if m and not m.group(1).startswith("onshape/std/"):
            if i == 0 or not MARKER.match(lines[i - 1]):
                problems.append(Problem(src.path, i + 1, "non-std import needs a `// rk-import: <path>` line above it"))
        elif not m and re.match(r"^\s*(export\s+)?import\s*\(", line):
            problems.append(
                Problem(src.path, i + 1, 'import line not in the form import(path : "...", version : "...");')
            )
    return problems


def declared_enums(sources: Iterable[Source]) -> dict[str, set[str]]:
    enums: dict[str, set[str]] = {}
    for src in sources:
        for m in ENUM_DECL.finditer(src.code):
            # Walk to the enum's own closing brace; annotation { ... } blocks nest inside it.
            depth, i = 1, m.end()
            while i < len(src.code) and depth:
                depth += {"{": 1, "}": -1}.get(src.code[i], 0)
                i += 1
            body = re.sub(r"\bannotation\s*\{[^{}]*\}", " ", src.code[m.end() : i - 1])
            enums[m.group(1)] = set(re.findall(r"\b([A-Z][A-Z0-9_]*)\b", body))
    return enums


def check_enums(src: Source, enums: dict[str, set[str]]) -> list[Problem]:
    problems: list[Problem] = []
    for m in ENUM_REF.finditer(src.code):
        name, value = m.group(1), m.group(2)
        if name in STD_ENUMS:
            continue
        if name not in enums:
            problems.append(Problem(src.path, src.line_of(m.start()), f"unknown enum {name} (in {name}.{value})"))
        elif value not in enums[name]:
            problems.append(Problem(src.path, src.line_of(m.start()), f"{name} has no value {value}"))
    return problems


def check_constants(src: Source, consts: set[str]) -> list[Problem]:
    problems: list[Problem] = []
    for m in RK_CONST_REF.finditer(src.code):
        if m.group(1) not in consts:
            problems.append(Problem(src.path, src.line_of(m.start()), f"{m.group(1)} is not declared in any .fs file"))
    return problems


def check_presets(src: Source, presets: Path = PRESETS) -> list[Problem]:
    problems: list[Problem] = []
    strings = set(re.findall(r'"([^"\n]*)"', src.text))
    wanted: list[tuple[str, str]] = []
    for kind in ("views", "environments", "outputs"):
        data = json.loads((presets / f"{kind}.json").read_text(encoding="utf-8"))
        for item in data[kind]:
            if kind == "outputs" and item["id"] in NON_REQUEST_OUTPUTS:
                continue
            wanted.append((kind, item["id"]))
    for kind, pid in wanted:
        if pid not in strings:
            problems.append(Problem(src.path, 1, f'{kind}.json id "{pid}" is missing from Render Request'))
    return problems


def default_files() -> list[Path]:
    return sorted(SRC.rglob("*.fs")) + sorted((FS_ROOT / "dev").glob("*.fs"))


def lint(files: list[Path], context_files: list[Path] | None = None) -> list[Problem]:
    """Lint `files`. Enum and constant declarations come from `context_files` (default: all sources) too."""
    version = fs_std_version()
    targets = [Source(p, p.read_text(encoding="utf-8")) for p in files]
    known = {s.path.resolve() for s in targets}
    context = targets + [
        Source(p, p.read_text(encoding="utf-8"))
        for p in (context_files if context_files is not None else default_files())
        if p.resolve() not in known
    ]
    enums = declared_enums(context)
    consts = {m.group(1) for s in context for m in CONST_DECL.finditer(s.code)}

    problems: list[Problem] = []
    for src in targets:
        problems += check_eval_lambda(src) if is_eval_lambda(src) else check_header(src, version)
        problems += check_brackets(src)
        problems += check_imports(src)
        problems += check_enums(src, enums)
        problems += check_constants(src, consts)
        if src.path.name == "RenderRequest.fs":
            problems += check_presets(src)
    return problems


def main(argv: list[str] | None = None) -> int:
    args = sys.argv[1:] if argv is None else argv
    files = [Path(a).resolve() for a in args] if args else default_files()
    problems = lint(files)
    for p in problems:
        print(p)
    if problems:
        print(f"lint_fs: {len(problems)} problem(s) in {len(files)} file(s)", file=sys.stderr)
        return 1
    print(f"lint_fs: {len(files)} file(s) OK (static checks only; Onshape is the real test)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
