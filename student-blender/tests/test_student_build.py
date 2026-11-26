"""build.py's vendoring step, and the vendored package end to end without Blender: pair the setup
file, read the GLB, resolve, and write job.json, in a Python where pydantic can't be imported."""

from __future__ import annotations

import importlib.util
import json
import shutil
import subprocess
import sys
from pathlib import Path
from typing import Any

import pytest

HERE = Path(__file__).resolve().parent
STUDENT = HERE.parent
REPO = STUDENT.parent
sys.path.insert(0, str(REPO / "render-queue" / "tests"))  # glbgen

from glbgen import sample_cubes, write_glb  # noqa: E402
from renderq.cli import spec_for_glb  # noqa: E402
from renderq.config import Config  # noqa: E402
from renderq.glb import read_gltf_json  # noqa: E402
from renderq.models import Sidecar  # noqa: E402
from renderq.presets import load_presets  # noqa: E402
from renderq.scene import build_blender_job  # noqa: E402
from renderq.shading import resolve_gltf  # noqa: E402

_spec = importlib.util.spec_from_file_location("student_build", STUDENT / "build.py")
assert _spec is not None and _spec.loader is not None
build = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(build)


@pytest.fixture(scope="module")
def pkg(tmp_path_factory: pytest.TempPathFactory) -> Path:
    """A copy of render_kit/ vendored with no asset cache (as in CI)."""
    root = tmp_path_factory.mktemp("built")
    dest = root / "render_kit"
    shutil.copytree(STUDENT / "render_kit", dest, ignore=shutil.ignore_patterns("_vendor", "__pycache__"))
    missing = build.vendor(None, dest)  # also runs the blocked-pydantic import check
    assert "hdri_studio_soft" in missing
    return dest


def test_relative_imports() -> None:
    src = "from renderq.generated.materials import LIBRARY\n    from renderq.models import X\n"
    assert build.relative_imports(src, 0) == "from .generated.materials import LIBRARY\n    from .models import X\n"
    assert build.relative_imports("from renderq.glb import a\n", 1) == "from ..glb import a\n"
    with pytest.raises(SystemExit):
        build.relative_imports("import renderq.glb\n", 0)


def test_vendor_copies_the_queue_sources(pkg: Path) -> None:
    vendored = pkg / "_vendor"
    assert (vendored / "render_job.py").read_bytes() == (
        REPO / "render-queue" / "blender" / "render_job.py"
    ).read_bytes()
    for name in ("environments.json", "views.json", "outputs.json", "look.json"):
        assert (vendored / "presets" / name).is_file()
    shading = (vendored / "renderq" / "shading.py").read_text()
    assert "from renderq" not in shading and "from .resolver import" in shading


def test_slim_wood_zip_keeps_three_maps(tmp_path: Path) -> None:
    import zipfile

    src = tmp_path / "in.zip"
    with zipfile.ZipFile(src, "w") as zf:
        for name in ("W_Color.jpg", "W_Roughness.jpg", "W_NormalGL.jpg", "W_NormalDX.jpg", "W.blend", "W.usdc"):
            zf.writestr(name, name)
    out = tmp_path / "out.zip"
    build.slim_wood_zip(src, out, {"color": "Color", "roughness": "Roughness", "normal": "NormalGL"})
    assert sorted(zipfile.ZipFile(out).namelist()) == ["W_Color.jpg", "W_NormalGL.jpg", "W_Roughness.jpg"]


PREPARE = """
import json, sys
for name in ("pydantic", "typer", "keyring", "PIL", "bpy"):
    sys.modules[name] = None
sys.path.insert(0, sys.argv[1])
from pathlib import Path
from render_kit import app, core
p = app.prepare(Path(sys.argv[2]), core.Choices(views=["hero", "iso"], quality="draft"), sys.argv[3])
print(json.dumps({"job": str(p.job_path), "sidecar": p.sidecar.name if p.sidecar else None,
                  "out": str(p.out_dir), "command": p.command, "notes": p.notes}))
"""


def test_prepare_in_a_python_without_pydantic(pkg: Path, tmp_path: Path) -> None:
    folder = tmp_path / "Downloads"
    folder.mkdir()
    glb = write_glb(folder / "Rivera-Gearbox.glb", sample_cubes())
    write_glb(folder / "Other.glb", sample_cubes())  # two GLBs: no single-file pairing
    sidecar: dict[str, Any] = {
        "camera": {"view": "hero", "azimuthDeg": 40},
        "environment": {"id": "workshop", "background": "transparent"},
        "overrides": {"Bracket": {"family": "steel"}},
    }
    # The browser renamed the setup file on download; it still pairs (renderq.pairing).
    (folder / "Rivera-Gearbox (1).renderbooth.json").write_text(json.dumps(sidecar))
    (folder / "Rivera-Gearbox renders").mkdir()
    (folder / "Rivera-Gearbox renders" / "hero.png").write_bytes(b"old")
    (folder / "Rivera-Gearbox renders" / "notes.txt").write_text("keep me")

    env = {"RENDERKIT_STUDENT_HOME": str(tmp_path / "home"), "PATH": "/usr/bin:/bin"}
    res = subprocess.run(
        [sys.executable, "-I", "-c", PREPARE, str(pkg.parent), str(glb), sys.executable],
        capture_output=True,
        text=True,
        env=env,
    )
    assert res.returncode == 0, res.stderr
    out = json.loads(res.stdout)
    assert out["sidecar"] == "Rivera-Gearbox (1).renderbooth.json"
    assert out["out"] == str(folder.resolve() / "Rivera-Gearbox renders")
    assert not (folder / "Rivera-Gearbox renders" / "hero.png").exists()  # re-rendered, so cleared
    assert (folder / "Rivera-Gearbox renders" / "notes.txt").exists()  # nothing else touched
    assert out["command"][-2:] == ["--", out["job"]]
    assert out["command"][out["command"].index("-P") + 1] == str(pkg / "_vendor" / "render_job.py")
    assert "--factory-startup" in out["command"]
    assert any("plain gray" in n for n in out["notes"])  # no assets vendored in this test

    got = json.loads(Path(out["job"]).read_text())
    presets = load_presets(REPO / "shared")
    spec = spec_for_glb(
        glb.resolve(),
        presets,
        views=["hero", "iso"],
        env=None,
        output=None,
        quality="draft",
        turntable=False,
        class_name=None,
        student=None,
        single_in_folder=False,
    )
    resolved = resolve_gltf(read_gltf_json(glb), Sidecar.model_validate(sidecar).overrides)
    want = build_blender_job(
        spec, presets, Config(assets_cache=str(tmp_path / "empty")), tmp_path / "job", glb.resolve(), resolved
    )
    for job in (got, want):  # where files go differs by design; everything else must match
        job.pop("outputDir")
        job.pop("textureDir")
    assert json.dumps(got, sort_keys=True) == json.dumps(want, sort_keys=True)
