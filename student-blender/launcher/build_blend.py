"""Write RenderKit.blend (Option B). Runs inside Blender; student-blender/build.py calls it:

    blender -b --factory-startup --python-exit-code 1 -P build_blend.py -- <stage> <launcher.py> <build id> <out.blend>

<stage> holds the built render_kit/ package (code, presets, booth assets). Text files become text
blocks and binary assets become packed images, each tagged with an "rk_path" property that
RenderKit.py uses to write them back out. Wood zips are packed as their three JPG maps
("rk_member") and re-zipped on extraction, because only images can be packed.
"""

import sys
import tempfile
import zipfile
from pathlib import Path

import bpy

TEXT_SUFFIXES = {".py", ".json", ".toml", ".md"}


def args():
    argv = sys.argv
    return argv[argv.index("--") + 1 :]


def pack_image(path, name, rel, member=None):
    img = bpy.data.images.load(str(path), check_existing=False)
    img.name = name
    img.pack()
    img.use_fake_user = True
    img["rk_path"] = rel
    if member:
        img["rk_member"] = member
    return img


def main():
    stage, launcher, build_id, out = args()
    stage = Path(stage)
    for obj in list(bpy.data.objects):  # the factory cube, camera, and light
        bpy.data.objects.remove(obj, do_unlink=True)

    n_text = n_img = 0
    tmp = Path(tempfile.mkdtemp(prefix="rk-blend-"))
    for path in sorted(stage.rglob("*")):
        if not path.is_file() or "__pycache__" in path.parts:
            continue
        rel = path.relative_to(stage).as_posix()
        if path.suffix in TEXT_SUFFIXES:
            n_text += 1
            text = bpy.data.texts.new(f"rk:{n_text:03d}")
            text.from_string(path.read_text(encoding="utf-8"))
            text.use_fake_user = True
            text["rk_path"] = rel
        elif path.suffix == ".zip":
            with zipfile.ZipFile(path) as zf:
                for member in zf.namelist():
                    n_img += 1
                    extracted = tmp / f"{n_img:03d}{Path(member).suffix}"
                    extracted.write_bytes(zf.read(member))
                    pack_image(extracted, f"rk:{n_img:03d}", rel, member)
        else:
            n_img += 1
            pack_image(path, f"rk:{n_img:03d}", rel)

    source = Path(launcher).read_text(encoding="utf-8").replace("@BUILD_ID@", build_id)
    text = bpy.data.texts.new("RenderKit.py")
    text.from_string(source)
    text.use_fake_user = True

    # The file opens on the Layout workspace (a background Blender can't switch the window's
    # workspace: that waits for an event loop). So turn Layout's big 3D Viewport into a Text
    # Editor showing the launcher, with its Run Script button, and point Properties at the Render
    # tab, where the Render Kit panel appears. The Scripting workspace shows the launcher too.
    shown = 0
    for ws in bpy.data.workspaces:
        for screen in ws.screens:
            for area in screen.areas:
                if ws.name == "Layout" and area.type == "VIEW_3D":
                    area.type = "TEXT_EDITOR"
                if area.type == "TEXT_EDITOR" and ws.name in ("Layout", "Scripting"):
                    space = area.spaces.active
                    space.text = text
                    space.show_word_wrap = True
                    space.top = 0
                    shown += 1
                if area.type == "PROPERTIES" and ws.name == "Layout":
                    area.spaces.active.context = "RENDER"
    print(f"RK_BUILD texts={n_text} images={n_img} launcher_shown_in={shown}")
    bpy.ops.wm.save_as_mainfile(filepath=out, compress=True, check_existing=False)


main()
