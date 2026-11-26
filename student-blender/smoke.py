"""Headless smoke test of both student deliveries in real Blenders, without touching anyone's prefs.

    python student-blender/smoke.py --scratch DIR --blender /Applications/Blender.app/Contents/MacOS/Blender \
        --model path/to/Model.glb[=path/to/setup.renderbooth.json] ... [--version-change OLD_BLENDER]

Everything happens under --scratch: GLBs are copied there (renders land beside the copy), and each
Blender runs with BLENDER_USER_RESOURCES pointing into it, so the real
~/Library/Application Support/Blender/ is never read or written. Per Blender:

- Option A: `blender --command extension install-file -r user_default -e dist/render_kit-*.zip`,
  then a background Blender sets the panel's properties and calls bpy.ops.renderkit.render().
- Option B: open dist/RenderKit.blend, run its RenderKit.py text block (what Run Script does),
  then the same operator call.
- Errors: a broken GLB must come back as a clear message, not a traceback.

--version-change OLD installs the extension with OLD in a scratch user folder, then checks whether
each newer --blender sees it in a fresh folder and in a copy made the way "Load <old> Settings"
(preferences.copy_prev) makes one (emulated; see version_change()).

Renders are draft quality at the quick-test size (640 px long side), views hero and iso. Waits
while ~/Library/Application Support/RenderKit/spikes/s11-measuring.lock exists (spike S11 timing).
Writes <scratch>/smoke-results.json.
"""

from __future__ import annotations

import argparse
import json
import os
import shutil
import subprocess
import sys
import time
from pathlib import Path
from typing import Any

HERE = Path(__file__).resolve().parent
LOCK = Path.home() / "Library" / "Application Support" / "RenderKit" / "spikes" / "s11-measuring.lock"

DRIVER = r"""
import bpy, json, sys, time, traceback
args = sys.argv[sys.argv.index("--") + 1:]
mode, glb = args[0], args[1]
out = {"mode": mode, "blender": bpy.app.version_string}
try:
    if mode == "B":
        text = bpy.data.texts["RenderKit.py"]
        exec(compile(text.as_string(), "RenderKit.py", "exec"), {"__name__": "__main__"})
    ui = next(m for n, m in sys.modules.items() if n.endswith("render_kit.ui"))
    out["module"] = ui.__name__
    s = bpy.context.scene.render_kit
    s.glb_path = glb
    out["sidecar"] = ui.STATE.sidecar_line
    s.quality = "draft"
    s.quick_test = True
    s.views = {"hero", "iso"}
    t = time.monotonic()
    try:
        out["result"] = sorted(bpy.ops.renderkit.render())
    except RuntimeError as e:  # an operator that reports ERROR raises in background mode
        out["result"] = ["CANCELLED"]
        out["raised"] = str(e)
    out["seconds"] = round(time.monotonic() - t, 1)
    p = ui.STATE.progress
    out["state"] = p.state if p else None
    out["message"] = p.message if p else None
    out["error"] = ui.STATE.error
    if ui.STATE.prepared is not None:
        out["outDir"] = str(ui.STATE.prepared.out_dir)
        out["notes"] = ui.STATE.prepared.notes
        out["views"] = ui.STATE.prepared.view_ids
        out["log"] = str(ui.STATE.prepared.log_path)
except Exception:
    out["exception"] = traceback.format_exc()
print("RK_RESULT " + json.dumps(out))
"""

PROBE = r"""
import bpy, json, addon_utils
mods = [m.__name__ for m in addon_utils.modules() if m.__name__.endswith("render_kit")]
enabled = [k for k in bpy.context.preferences.addons.keys() if k.endswith("render_kit")]
print("RK_PROBE " + json.dumps({"user": bpy.utils.resource_path("USER"), "found": mods, "enabled": enabled,
    "operator": hasattr(bpy.types, "RENDERKIT_OT_render")}))
"""


def wait_for_lock() -> None:
    if LOCK.exists():
        print(f"waiting for {LOCK} to go away…", flush=True)
    while LOCK.exists():
        time.sleep(15)


def run(cmd: list[str], env: dict[str, str], timeout: float = 900) -> subprocess.CompletedProcess[str]:
    # No BLENDER_USER_* from the caller's shell: each run names its own user folders.
    full = {k: v for k, v in os.environ.items() if not k.startswith("BLENDER_USER")} | env
    return subprocess.run(cmd, capture_output=True, text=True, env=full, stdin=subprocess.DEVNULL, timeout=timeout)


def tagged(stdout: str, tag: str) -> dict[str, Any] | None:
    line = next((ln for ln in stdout.splitlines() if ln.startswith(tag + " ")), None)
    return json.loads(line[len(tag) + 1 :]) if line else None


def blender_version(blender: str) -> str:
    out = run([blender, "--version"], {}).stdout
    return out.splitlines()[0].replace("Blender ", "").strip() if out else "unknown"


def place_model(model: str, dest: Path, suffix_rename: bool) -> Path:
    glb_s, _, sidecar_s = model.partition("=")
    glb = Path(glb_s)
    dest.mkdir(parents=True, exist_ok=True)
    copy = dest / glb.name
    shutil.copy2(glb, copy)
    if sidecar_s:
        # Name the setup file the way a browser does on a second download, to exercise pairing.
        name = f"{glb.stem} (1).renderbooth.json" if suffix_rename else f"{glb.stem}.renderbooth.json"
        shutil.copy2(sidecar_s, dest / name)
    return copy


def render(
    blender: str, mode: str, glb: Path, env: dict[str, str], scratch: Path, blend: Path | None
) -> dict[str, Any]:
    driver = scratch / "driver.py"
    driver.write_text(DRIVER)
    cmd = [blender, "-b"]
    if blend is not None:
        cmd.append(str(blend))
    cmd += ["--python-exit-code", "1", "-P", str(driver), "--", mode, str(glb)]
    wait_for_lock()
    t = time.monotonic()
    res = run(cmd, env)
    result = tagged(res.stdout, "RK_RESULT") or {"exception": res.stdout[-2000:] + res.stderr[-2000:]}
    result["wallSeconds"] = round(time.monotonic() - t, 1)
    result["glb"] = glb.name
    if result.get("outDir"):
        out = Path(result["outDir"])
        result["pngs"] = sorted(p.name for p in out.glob("*.png"))
        info = out / "blender_info.json"
        if info.exists():
            bi = json.loads(info.read_text())
            result["renderDevice"] = bi.get("device")
            result["viewSeconds"] = bi.get("views")
            result["renderBlender"] = bi.get("blender")
            result["world"] = bi.get("world")
            result["wood"] = bi.get("wood", {}).get("textures")
    return result


def test_blender(blender: str, scratch: Path, models: list[str], zip_path: Path, blend: Path) -> dict[str, Any]:
    ver = blender_version(blender)
    root = scratch / ver.replace(" ", "_")
    shutil.rmtree(root, ignore_errors=True)
    out: dict[str, Any] = {"version": ver, "A": [], "B": []}
    wait_for_lock()
    home = {"RENDERKIT_STUDENT_HOME": str(root / "rk-home")}

    env_a = {**home, "BLENDER_USER_RESOURCES": str(root / "user-A")}
    t = time.monotonic()
    res = run(
        [blender, "-b", "--command", "extension", "install-file", "-r", "user_default", "-e", str(zip_path)], env_a
    )
    out["install"] = {"code": res.returncode, "seconds": round(time.monotonic() - t, 1), "tail": res.stdout[-400:]}
    out["probeA"] = tagged(run([blender, "-b", "--python-expr", PROBE], env_a).stdout, "RK_PROBE")
    for i, model in enumerate(models):
        glb = place_model(model, root / "A" / f"m{i}", suffix_rename=i == 0)
        out["A"].append(render(blender, "A", glb, env_a, root, None))
    broken = root / "A" / "broken" / "Broken.glb"
    broken.parent.mkdir(parents=True)
    broken.write_text("not a glb")
    out["errorCase"] = render(blender, "A", broken, env_a, root, None)

    env_b = {**home, "BLENDER_USER_RESOURCES": str(root / "user-B")}
    for i, model in enumerate(models):
        glb = place_model(model, root / "B" / f"m{i}", suffix_rename=False)
        out["B"].append(render(blender, "B", glb, env_b, root, blend))
    return out


def version_change(old: str, new_blenders: list[str], scratch: Path, zip_path: Path) -> dict[str, Any]:
    """What a Blender update does to an installed extension, emulated in scratch folders.

    macOS Blender finds ~/Library/Application Support/Blender/<version>/ without reading $HOME, and
    BLENDER_USER_RESOURCES turns per-version folders (and the "Load Previous Settings" operator)
    off. So: install with OLD into scratch/versions/<old>/, then for each newer Blender probe an
    empty scratch/versions/<new>/ (a fresh update) and a copy of the old folder made the way
    preferences.copy_prev does it (shutil.copytree of the whole version folder; read from
    scripts/startup/bl_operators/userpref.py in Blender 5.3).
    """
    root = scratch / "versions"
    shutil.rmtree(root, ignore_errors=True)
    wait_for_lock()
    old_ver = blender_version(old)
    old_dir = root / "old"
    out: dict[str, Any] = {"old": old_ver, "method": "emulated copy_prev (copytree) under BLENDER_USER_RESOURCES"}
    env_old = {"BLENDER_USER_RESOURCES": str(old_dir)}
    res = run([old, "-b", "--command", "extension", "install-file", "-r", "user_default", "-e", str(zip_path)], env_old)
    out["installOld"] = res.returncode
    out["oldProbe"] = tagged(run([old, "-b", "--python-expr", PROBE], env_old).stdout, "RK_PROBE")
    for new in new_blenders:
        key = blender_version(new)
        if key == old_ver:
            continue
        fresh = root / f"{key}-fresh"
        fresh.mkdir(parents=True)
        copied = root / f"{key}-copied"
        shutil.copytree(old_dir, copied, symlinks=True)
        before = tagged(
            run([new, "-b", "--python-expr", PROBE], {"BLENDER_USER_RESOURCES": str(fresh)}).stdout, "RK_PROBE"
        )
        after = tagged(
            run([new, "-b", "--python-expr", PROBE], {"BLENDER_USER_RESOURCES": str(copied)}).stdout, "RK_PROBE"
        )
        out[key] = {"freshFolder": before, "afterCopyPrev": after}
    return out


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--scratch", type=Path, required=True)
    ap.add_argument("--blender", action="append", required=True)
    ap.add_argument("--model", action="append", required=True, help="GLB[=setup.renderbooth.json]")
    ap.add_argument("--dist", type=Path, default=HERE / "dist")
    ap.add_argument("--version-change", help="older Blender to install the extension with first")
    args = ap.parse_args()
    zip_path = next(args.dist.glob("render_kit-*.zip"))
    blend = args.dist / "RenderKit.blend"
    args.scratch.mkdir(parents=True, exist_ok=True)
    results: dict[str, Any] = {"zipMB": round(zip_path.stat().st_size / 1e6, 1)}
    if blend.exists():
        results["blendMB"] = round(blend.stat().st_size / 1e6, 1)
    for blender in args.blender:
        r = test_blender(blender, args.scratch, args.model, zip_path, blend)
        results[r["version"]] = r
        (args.scratch / "smoke-results.json").write_text(json.dumps(results, indent=2))
    if args.version_change:
        results["versionChange"] = version_change(args.version_change, args.blender, args.scratch, zip_path)
    (args.scratch / "smoke-results.json").write_text(json.dumps(results, indent=2))
    print(json.dumps(results, indent=2))
    ok = all(
        # The booth camera replaces the first view; if its view is also picked, the set shrinks.
        x.get("state") == "done" and sorted(x.get("pngs", [])) == sorted(f"{v}.png" for v in x.get("views", []))
        for r in results.values()
        if isinstance(r, dict) and "A" in r
        for x in r["A"] + r["B"]
    )
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
