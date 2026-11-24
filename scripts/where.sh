#!/usr/bin/env bash
# SessionStart hook: tells Claude Code where it is running. Plain stdout becomes session context.
# Never prints secrets. Always exits 0 so a failed check never blocks a session.

root="${CLAUDE_PROJECT_DIR:-$(pwd)}"
os="$(uname -s 2>/dev/null || echo unknown)"

echo "== Render Kit environment check =="
if [ "$os" = "Darwin" ]; then
  echo "Environment: macOS, so this is Bill's M5 (local). M5-only steps are allowed."
else
  echo "Environment: $os, so this is a cloud session or CI. Do not start M5-only steps."
  echo "See 'Where each task runs' in docs/plan.md. Write M5 steps to docs/handoff/<branch>.md."
fi

# Blender
blender_bin=""
if [ -x "/Applications/Blender.app/Contents/MacOS/Blender" ]; then
  blender_bin="/Applications/Blender.app/Contents/MacOS/Blender"
elif command -v blender >/dev/null 2>&1; then
  blender_bin="$(command -v blender)"
fi
if [ -n "$blender_bin" ]; then
  ver="$("$blender_bin" --version 2>/dev/null | head -n 1)"
  echo "Blender: found (${ver:-version unknown})"
else
  echo "Blender: not found"
fi

# Metal GPU (macOS only)
if [ "$os" = "Darwin" ]; then
  if system_profiler SPDisplaysDataType 2>/dev/null | grep -qi "metal"; then
    echo "Metal GPU: present"
  else
    echo "Metal GPU: not detected"
  fi
  # Onshape key in the Keychain: report presence only
  if security find-generic-password -s "renderkit-onshape" >/dev/null 2>&1; then
    echo "Onshape key in Keychain (service renderkit-onshape): present"
  else
    echo "Onshape key in Keychain (service renderkit-onshape): absent"
  fi
else
  echo "Metal GPU: not available here"
  echo "Onshape key: never available here, by design"
fi

# ffmpeg for turntables
if command -v ffmpeg >/dev/null 2>&1; then echo "ffmpeg: found"; else echo "ffmpeg: not found"; fi

# Handoff notes left by cloud sessions
if ls "$root"/docs/handoff/*.md >/dev/null 2>&1; then
  echo "Handoff notes waiting in docs/handoff/:"
  for f in "$root"/docs/handoff/*.md; do echo "  - $(basename "$f")"; done
else
  echo "Handoff notes: none"
fi

exit 0
