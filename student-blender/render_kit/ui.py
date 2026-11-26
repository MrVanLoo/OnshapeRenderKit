"""The Render Kit panel: 3D Viewport sidebar (N) → Render Kit tab, and Properties → Render.

Rendering runs in a background Blender (`bpy.app.binary_path -b --factory-startup -P
render_job.py`), not in this session, because render_job.py clears the scene it runs in and a
render inside this session would freeze the window for each view. A modal timer polls progress.
"""

# No `from __future__ import annotations` here: Blender reads the property annotations on
# PropertyGroup and Operator classes at register time and needs them evaluated.
import atexit
import textwrap
import traceback
from pathlib import Path
from typing import Any

import bpy
from bpy.props import BoolProperty, EnumProperty, PointerProperty, StringProperty
from bpy.types import Operator, Panel, PropertyGroup

from . import app, core, runner
from .runner import Progress, RenderRun

# -- session state (not saved in the .blend) ---------------------------------------------------


class State:
    def __init__(self) -> None:
        self.run: RenderRun | None = None
        self.prepared: app.Prepared | None = None
        self.progress: Progress | None = None
        self.error: str = ""
        self.sidecar_line: str = ""
        self.camera_line: str = ""

    def running(self) -> bool:
        return self.run is not None and self.run.running()

    def poll(self) -> Progress | None:
        if self.run is not None:
            self.progress = self.run.progress()
            if self.progress.state == "failed":
                log = self.prepared.log_path if self.prepared else None
                self.error = self.progress.message + (f"\nLog: {log}" if log else "")
        return self.progress


STATE = State()
END_STATES = ("done", "failed", "cancelled")


def _redraw_all() -> None:
    wm = bpy.context.window_manager
    for window in wm.windows:
        for area in window.screen.areas:
            if area.type in ("VIEW_3D", "PROPERTIES"):
                area.tag_redraw()


# -- settings ----------------------------------------------------------------------------------


def _output_items() -> list[tuple[str, str, str]]:
    return [(o["id"], f"{o['label']} ({o['width']}×{o['height']})", "") for o in app.presets().still_outputs()]


def _quality_items() -> list[tuple[str, str, str]]:
    return [(q["id"], q["label"], f"{q['samples']} samples") for q in app.presets().quality.values()]


def _view_items() -> list[tuple[str, str, str, int]]:
    return [(v["id"], v["label"], "", 1 << i) for i, v in enumerate(app.presets().views.values())]


def _on_glb_changed(self: "RenderKitSettings", _context: Any) -> None:
    """Pair the setup file and take its output and quality as the starting choice."""
    STATE.error = ""
    STATE.sidecar_line = ""
    STATE.camera_line = ""
    glb = Path(bpy.path.abspath(self.glb_path)) if self.glb_path else None
    if glb is None or not glb.is_file():
        return
    try:
        sidecar = app.setup_file_for(glb)
    except OSError as e:
        STATE.error = app.friendly_os_error(e, f"look for the setup file next to {glb.name}")
        return
    if sidecar is None:
        STATE.sidecar_line = "No setup file found: using the standard look."
        return
    try:
        setup = core.load_setup(sidecar)
    except core.SetupError as e:
        STATE.sidecar_line = f"Setup file: {sidecar.name}"
        STATE.error = str(e)
        return
    STATE.sidecar_line = f"Setup file: {sidecar.name}"
    p = app.presets()
    if setup.output_id in {o["id"] for o in p.still_outputs()}:
        self.output = setup.output_id
    if setup.quality in p.quality:
        self.quality = setup.quality
    if setup.camera is not None:
        STATE.camera_line = "First view uses your booth camera."


class RenderKitSettings(PropertyGroup):
    glb_path: StringProperty(
        name="GLB",
        description="The .glb you exported from Onshape. Its .renderbooth.json setup file should sit beside it",
        subtype="FILE_PATH",
        update=_on_glb_changed,
    )
    output: EnumProperty(name="Output", items=_output_items(), default=app.presets().default_output)
    quality: EnumProperty(name="Quality", items=_quality_items(), default="good")
    views: EnumProperty(
        name="Views",
        items=_view_items(),
        options={"ENUM_FLAG"},
        default={v[0] for v in _view_items()},
    )
    quick_test: BoolProperty(
        name="Quick test size",
        description=f"Render small (long side {app.PREVIEW_LONG_SIDE} px) to check the setup before the full size",
        default=False,
    )


def choices_from(s: RenderKitSettings) -> core.Choices:
    p = app.presets()
    order = list(p.views)
    views = sorted(s.views, key=order.index)
    if not views:
        raise core.SetupError("Pick at least one view.")
    width = height = None
    if s.quick_test:
        width, height = app.preview_size(p.output(s.output))
    return core.Choices(views=views, output=s.output, quality=s.quality, width=width, height=height)


# -- operators ---------------------------------------------------------------------------------


class RENDERKIT_OT_pick_glb(Operator):
    """Choose the GLB you exported from Onshape"""

    bl_idname = "renderkit.pick_glb"
    bl_label = "Choose GLB"

    filepath: StringProperty(subtype="FILE_PATH")
    filter_glob: StringProperty(default="*.glb", options={"HIDDEN"})

    def invoke(self, context: Any, _event: Any) -> set[str]:
        context.window_manager.fileselect_add(self)
        return {"RUNNING_MODAL"}

    def execute(self, context: Any) -> set[str]:
        context.scene.render_kit.glb_path = self.filepath
        return {"FINISHED"}


class RENDERKIT_OT_render(Operator):
    """Render the chosen views into a folder next to the GLB"""

    bl_idname = "renderkit.render"
    bl_label = "Render"

    wait: BoolProperty(default=False, options={"HIDDEN", "SKIP_SAVE"})

    _timer: Any = None
    _run: RenderRun | None = None

    @classmethod
    def poll(cls, _context: Any) -> bool:
        return not STATE.running()

    def invoke(self, context: Any, _event: Any) -> set[str]:
        return self.execute(context)

    def execute(self, context: Any) -> set[str]:
        s = context.scene.render_kit
        if STATE.running():  # belt and braces: poll() already greys the button out
            self.report({"WARNING"}, "Render Kit: a render is already running. Stop it first.")
            return {"CANCELLED"}
        STATE.error = ""
        try:
            glb = Path(bpy.path.abspath(s.glb_path)) if s.glb_path else Path("")
            prepared = app.prepare(glb, choices_from(s), bpy.app.binary_path)
            run = prepared.start()  # drops the output folder's lock itself if Blender can't start
        except core.SetupError as e:
            return self._refuse(str(e))
        except OSError as e:
            return self._refuse(app.friendly_os_error(e, "start the background Blender"))
        except Exception:  # noqa: BLE001 - a sentence in the panel, not a traceback dialog
            traceback.print_exc()
            return self._refuse(
                "Render Kit hit a problem it didn't expect. Ask your teacher; "
                "the details are in Blender's system console."
            )
        STATE.prepared, STATE.run = prepared, run
        STATE.progress = run.progress()
        self._run = run
        if self.wait or bpy.app.background or context.window is None:
            return self._finish(run.wait())
        wm = context.window_manager
        self._timer = wm.event_timer_add(0.5, window=context.window)
        wm.modal_handler_add(self)
        return {"RUNNING_MODAL"}

    def _refuse(self, message: str) -> set[str]:
        STATE.error = message
        self.report({"ERROR"}, message)
        return {"CANCELLED"}

    def modal(self, context: Any, event: Any) -> set[str]:
        if event.type == "TIMER":
            if STATE.run is not self._run:  # this render was replaced (add-on reloaded): bow out
                context.window_manager.event_timer_remove(self._timer)
                self._timer = None
                return {"CANCELLED"}
            progress = STATE.poll()  # never blocks (runner.RenderRun.progress)
            _redraw_all()
            if progress is not None and progress.state in END_STATES:
                context.window_manager.event_timer_remove(self._timer)
                self._timer = None
                return self._finish(progress)
        return {"PASS_THROUGH"}

    def cancel(self, context: Any) -> None:
        # Blender calls this when it drops the modal handler (window closed, Blender quitting).
        if self._run is not None:
            self._run.cancel()
        if self._timer is not None:
            context.window_manager.event_timer_remove(self._timer)
            self._timer = None

    def _finish(self, progress: Progress) -> set[str]:
        STATE.progress = progress
        STATE.poll()
        if progress.state == "done":
            self.report({"INFO"}, f"Render Kit: {progress.message}")
            return {"FINISHED"}
        self.report({"ERROR"} if progress.state == "failed" else {"WARNING"}, f"Render Kit: {progress.message}")
        return {"CANCELLED"}


class RENDERKIT_OT_cancel(Operator):
    """Stop the render. Views already finished stay in the folder"""

    bl_idname = "renderkit.cancel"
    bl_label = "Stop"

    @classmethod
    def poll(cls, _context: Any) -> bool:
        return STATE.running()

    def execute(self, _context: Any) -> set[str]:
        if STATE.run is not None:
            STATE.run.cancel()
        return {"FINISHED"}


class RENDERKIT_OT_open_folder(Operator):
    """Open the renders folder in Finder"""

    bl_idname = "renderkit.open_folder"
    bl_label = "Open Renders Folder"

    @classmethod
    def poll(cls, _context: Any) -> bool:
        return STATE.prepared is not None and STATE.prepared.out_dir.is_dir()

    def execute(self, _context: Any) -> set[str]:
        assert STATE.prepared is not None
        bpy.ops.wm.path_open(filepath=str(STATE.prepared.out_dir))
        return {"FINISHED"}


# -- panels ------------------------------------------------------------------------------------


def _wrapped(layout: Any, text: str, icon: str = "NONE", alert: bool = False) -> None:
    col = layout.column(align=True)
    col.alert = alert
    lines = [ln for para in text.split("\n") for ln in (textwrap.wrap(para, 42) or [""])]
    for i, line in enumerate(lines):
        col.label(text=line, icon=icon if i == 0 else "BLANK1")


def draw_panel(layout: Any, context: Any) -> None:
    s = context.scene.render_kit
    row = layout.row(align=True)
    row.prop(s, "glb_path", text="")
    row.operator(RENDERKIT_OT_pick_glb.bl_idname, text="", icon="FILEBROWSER")
    if STATE.sidecar_line:
        _wrapped(layout, STATE.sidecar_line, icon="FILE_TEXT")
    if STATE.camera_line:
        _wrapped(layout, STATE.camera_line, icon="CAMERA_DATA")

    col = layout.column()
    col.prop(s, "output")
    col.prop(s, "quality")
    layout.label(text="Views")
    grid = layout.grid_flow(columns=2, even_columns=True, align=True)
    grid.prop(s, "views")
    layout.prop(s, "quick_test")

    if STATE.running():
        row = layout.row()
        row.scale_y = 1.5
        row.operator(RENDERKIT_OT_cancel.bl_idname, icon="CANCEL")
    else:
        row = layout.row()
        row.scale_y = 1.5
        row.operator(RENDERKIT_OT_render.bl_idname, icon="RENDER_STILL")

    p = STATE.progress
    if p is not None:
        if p.state in ("starting", "rendering"):
            layout.progress(factor=p.fraction, type="BAR", text=p.message)
        elif p.state == "done":
            _wrapped(layout, p.message, icon="CHECKMARK")
        elif p.state == "cancelled":
            _wrapped(layout, p.message, icon="INFO")
    if STATE.prepared is not None:
        for note in STATE.prepared.notes:
            _wrapped(layout, note, icon="INFO")
        layout.operator(RENDERKIT_OT_open_folder.bl_idname, icon="FILE_FOLDER")
    if STATE.error:
        box = layout.box()
        _wrapped(box, STATE.error, icon="ERROR", alert=True)


class VIEW3D_PT_render_kit(Panel):
    bl_label = "Render Kit"
    bl_space_type = "VIEW_3D"
    bl_region_type = "UI"
    bl_category = "Render Kit"

    def draw(self, context: Any) -> None:
        draw_panel(self.layout, context)


class RENDER_PT_render_kit(Panel):
    bl_label = "Render Kit"
    bl_space_type = "PROPERTIES"
    bl_region_type = "WINDOW"
    bl_context = "render"
    bl_order = 0

    def draw(self, context: Any) -> None:
        draw_panel(self.layout, context)


CLASSES = (
    RenderKitSettings,
    RENDERKIT_OT_pick_glb,
    RENDERKIT_OT_render,
    RENDERKIT_OT_cancel,
    RENDERKIT_OT_open_folder,
    VIEW3D_PT_render_kit,
    RENDER_PT_render_kit,
)


def register() -> None:
    for cls in CLASSES:
        bpy.utils.register_class(cls)
    bpy.types.Scene.render_kit = PointerProperty(type=RenderKitSettings)
    # Blender quitting runs atexit (checked headless on 5.2 and 5.3); a crash or Force Quit is
    # left to the runner's watchdog.
    atexit.register(runner.kill_all)


def unregister() -> None:
    # Disabling the add-on (or the launcher's Run Script again) must not leave a render running.
    atexit.unregister(runner.kill_all)
    runner.kill_all()
    STATE.run = None
    del bpy.types.Scene.render_kit
    for cls in reversed(CLASSES):
        bpy.utils.unregister_class(cls)
