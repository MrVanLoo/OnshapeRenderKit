"""Render Kit for students (spike S11 prototype).

Renders a GLB exported from Onshape, with the Render Booth setup file beside it, through the same
render-queue/blender/render_job.py the queue runs. One package, two deliveries: the Blender
extension zip (Option A) and the launcher .blend (Option B). See student-blender/README.md.

bpy is imported only in register(), so core.py and runner.py import in plain Python for tests.
"""


def register() -> None:
    from . import ui

    ui.register()


def unregister() -> None:
    from . import ui

    ui.unregister()
