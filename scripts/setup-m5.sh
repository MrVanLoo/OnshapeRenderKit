#!/usr/bin/env bash
# One-time setup of the dev tools Render Kit needs on Bill's M5.
# Installs uv, Python 3.12, and pnpm with Homebrew, skipping anything already present,
# then installs project dependencies and runs the same checks CI runs.
# Safe to rerun. Never touches Onshape keys or student data.
#
# Usage: bash scripts/setup-m5.sh
set -euo pipefail

root="$(cd "$(dirname "$0")/.." && pwd)"
cd "$root"

say() { printf '\n== %s\n' "$*"; }

if [ "$(uname -s)" != "Darwin" ]; then
  echo "This script is for the M5 (macOS). Cloud sessions and CI install tools in .github/workflows/ci.yml." >&2
  exit 1
fi
if ! command -v brew >/dev/null 2>&1; then
  echo "Homebrew is required: https://brew.sh" >&2
  exit 1
fi

brew_install() { # brew_install <formula> <command to check>
  if command -v "$2" >/dev/null 2>&1; then
    echo "$1: already installed ($("$2" --version 2>&1 | head -n 1))"
  else
    echo "$1: installing with Homebrew"
    brew install "$1"
  fi
}

say "Tools"
brew_install uv uv
brew_install python@3.12 python3.12
brew_install pnpm pnpm

# Blender and ffmpeg aren't installed here; report them so nothing is silently missing.
if [ -x /Applications/Blender.app/Contents/MacOS/Blender ]; then
  echo "Blender: $(/Applications/Blender.app/Contents/MacOS/Blender --version 2>/dev/null | head -n 1)"
else
  echo "Blender: NOT FOUND. Install the LTS release from blender.org into /Applications."
fi
command -v ffmpeg >/dev/null 2>&1 && echo "ffmpeg: found" || echo "ffmpeg: NOT FOUND. Run: brew install ffmpeg"

say "Render queue environment (render-queue/.venv, Python 3.12)"
uv python install 3.12
uv sync --directory render-queue

say "Booth packages (pnpm version comes from booth/package.json)"
pnpm -C booth install --frozen-lockfile

say "Checks (same as CI)"
uv run --directory render-queue python "$root/shared/codegen/gen.py" --check
uv run --directory render-queue python -m pytest -q "$root/shared/codegen" "$root/shared/tests"
uv run --directory render-queue ruff check .
uv run --directory render-queue mypy
uv run --directory render-queue pytest
pnpm -C booth typecheck
pnpm -C booth test

say "Done"
echo "Run codegen with: uv run --directory render-queue python shared/codegen/gen.py"
