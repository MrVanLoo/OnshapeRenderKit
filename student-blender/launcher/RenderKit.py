# Render Kit launcher (spike S11, Option B).
#
#   Press  Run Script  (the ▶ button above this text, or Alt+P with the mouse over it).
#   A file picker opens: choose the GLB you exported from Onshape.
#   The Render Kit panel is then in Properties → Render, and in the 3D Viewport sidebar (N).
#
# This file carries the Render Kit package as text blocks and packed images ("rk:" names).
# Running it copies them to ~/Library/Application Support/RenderKit/student-blender/launcher/
# and loads the same panel the Render Kit extension (Option A) adds. Nothing is installed in
# Blender's preferences, and nothing runs until you press Run Script.

import os
import shutil
import sys
import zipfile
from pathlib import Path

import bpy

BUILD_ID = "@BUILD_ID@"  # build.py fills this in: one folder per build, reused on every run


def work_root():
    env = os.environ.get("RENDERKIT_STUDENT_HOME")
    if env:
        return Path(env)
    if sys.platform == "darwin":
        return Path.home() / "Library" / "Application Support" / "RenderKit" / "student-blender"
    return Path.home() / ".renderkit" / "student-blender"


def extract(dest):
    """Write the packed package to dest. Paths come from our own rk_path properties, checked to
    stay inside dest."""
    tmp = dest.with_name(dest.name + ".part")
    shutil.rmtree(tmp, ignore_errors=True)
    root = tmp.resolve()

    def target(rel):
        p = (tmp / rel).resolve()
        if root not in p.parents:
            raise RuntimeError(f"bad packed path {rel!r}")
        p.parent.mkdir(parents=True, exist_ok=True)
        return p

    for text in bpy.data.texts:
        rel = text.get("rk_path")
        if rel:
            target(rel).write_text(text.as_string(), encoding="utf-8")
    zips = {}
    for image in bpy.data.images:
        rel = image.get("rk_path")
        if not rel or image.packed_file is None:
            continue
        data = bytes(image.packed_file.data)
        member = image.get("rk_member")
        if member:
            zips.setdefault(rel, []).append((member, data))
        else:
            target(rel).write_bytes(data)
    for rel, members in zips.items():
        with zipfile.ZipFile(target(rel), "w", zipfile.ZIP_STORED) as zf:
            for name, data in sorted(members):
                zf.writestr(name, data)
    shutil.rmtree(dest, ignore_errors=True)
    tmp.rename(dest)


def extension_installed():
    return any(
        name.split(".")[-1] == "render_kit" and name != "render_kit" for name in bpy.context.preferences.addons.keys()
    )


def main():
    if extension_installed():
        print("Render Kit: the Render Kit extension is installed; use its panel instead.")
        return
    dest = work_root() / "launcher" / BUILD_ID
    if not (dest / "render_kit" / "__init__.py").is_file():
        extract(dest)
    ns = bpy.app.driver_namespace
    old = ns.get("render_kit_unregister")
    if old is not None:  # Run Script pressed again: swap the old panel out
        try:
            old()
        except Exception as e:  # noqa: BLE001 - keep going with a fresh register
            print("Render Kit: unregister failed:", e)
    for name in [n for n in sys.modules if n == "render_kit" or n.startswith("render_kit.")]:
        del sys.modules[name]
    if str(dest) not in sys.path:
        sys.path.insert(0, str(dest))
    import render_kit

    render_kit.register()
    ns["render_kit_unregister"] = render_kit.unregister
    print(f"Render Kit: ready ({dest})")
    if not bpy.app.background:
        bpy.ops.renderkit.pick_glb("INVOKE_DEFAULT")


main()
