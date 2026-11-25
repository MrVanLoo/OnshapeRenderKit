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

# Blender: the queue renders with the pinned LTS line (render-queue/src/renderq/config.py, ADR 0003)
pin="$(sed -n 's/^PINNED_BLENDER_VERSION = "\(.*\)"$/\1/p' "$root/render-queue/src/renderq/config.py" 2>/dev/null)"
pin="${pin:-unknown}"
blender_bin=""
found_any=""
for app in /Applications/Blender*.app "$HOME"/Applications/Blender*.app; do
  b="$app/Contents/MacOS/Blender"
  [ -x "$b" ] || continue
  found_any=1
  ver="$("$b" --version 2>/dev/null | head -n 1 | sed 's/^Blender //')"
  case "$ver" in
    "$pin"|"$pin".*) mark=" <- pinned $pin, used by the queue"; [ -z "$blender_bin" ] && blender_bin="$b" ;;
    *) mark="" ;;
  esac
  echo "Blender: ${ver:-version unknown} at $app$mark"
done
if [ -z "$found_any" ] && command -v blender >/dev/null 2>&1; then
  b="$(command -v blender)"
  found_any=1
  ver="$("$b" --version 2>/dev/null | head -n 1 | sed 's/^Blender //')"
  echo "Blender: ${ver:-version unknown} at $b"
  case "$ver" in "$pin"|"$pin".*) blender_bin="$b" ;; esac
fi
if [ -z "$found_any" ]; then
  echo "Blender: not found (the queue needs the $pin LTS)"
elif [ -z "$blender_bin" ]; then
  echo "Blender $pin LTS (pinned): NOT installed. The queue won't find a matching Blender."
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
