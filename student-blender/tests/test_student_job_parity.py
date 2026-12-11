"""The student package's stdlib job builder (student-blender/render_kit/core.py) must write the same
job.json as the queue (renderq.cli.spec_for_glb + renderq.scene.build_blender_job) for the same GLB,
setup file, and choices. If the queue's job format changes, these fail until core.py follows."""

from __future__ import annotations

import copy
import json
import sys
from pathlib import Path
from typing import Any

import pytest

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[1]
sys.path.insert(0, str(HERE.parent))  # student-blender/, for render_kit.core
sys.path.insert(0, str(REPO / "render-queue" / "tests"))  # glbgen

from glbgen import Cube, palette_linear, sample_cubes, write_glb  # noqa: E402
from renderq.cli import spec_for_glb  # noqa: E402
from renderq.config import Config  # noqa: E402
from renderq.glb import read_gltf_json  # noqa: E402
from renderq.models import Sidecar  # noqa: E402
from renderq.presets import load_presets  # noqa: E402
from renderq.scene import build_blender_job  # noqa: E402
from renderq.shading import resolve_gltf  # noqa: E402

from render_kit import core  # noqa: E402

SHARED = REPO / "shared"
PRESETS = load_presets(SHARED)
STUDENT_PRESETS = core.Presets.load(SHARED / "presets")
VECTORS: list[dict[str, Any]] = json.loads((SHARED / "sidecar" / "vectors" / "shadows.json").read_text())["cases"]
UP_VECTORS: list[dict[str, Any]] = json.loads((SHARED / "sidecar" / "vectors" / "up_axis.json").read_text())["cases"]
LIGHT_VECTORS: list[dict[str, Any]] = json.loads((SHARED / "sidecar" / "vectors" / "lighting.json").read_text())[
    "cases"
]

# booth/README.md's example as serialize() writes it, with depth of field, transparency, and an
# up-axis override on.
BOOTH_FILE: dict[str, Any] = {
    "format": "renderbooth",
    "schemaVersion": 2,
    "boothVersion": "0.1.0",
    "savedAt": "2026-11-24T12:00:00.000Z",
    "overrides": {
        "Bracket": {"family": "steel", "tint": None, "level": None},
        "Base Plate": {"family": "wood_maple", "tint": "natural", "level": None},
        "No Such Part": {"family": "plastic_matte", "tint": "red", "level": None},
    },
    "colorOverrides": {"#7b2d43": {"family": "plastic_matte", "tint": "red", "level": None}},
    "camera": {
        "view": "hero",
        "azimuthDeg": 35,
        "elevationDeg": 20,
        "focalLengthMm": 50,
        "margin": 0.08,
        "dof": {"enabled": True, "fStop": 2.8, "focusDistanceM": 0.412, "focusPoint": [0.01, -0.02, 0.03]},
    },
    "environment": {
        "id": "studio_soft",
        "rotationDeg": 15,
        "backdrop": {"enabled": True, "rgb": [240, 230, 220]},
        "shadowCatcher": False,
        "groundShadow": True,
        "background": "transparent",
    },
    "output": {"id": "portfolio_4x5", "quality": "final"},
    "model": {"upAxis": "+Z"},
}


def _variant(**changes: Any) -> dict[str, Any]:
    data = copy.deepcopy(BOOTH_FILE)
    for path, value in changes.items():
        node = data
        keys = path.split("__")
        for k in keys[:-1]:
            node = node[k]
        if value is _DELETE:
            node.pop(keys[-1], None)
        else:
            node[keys[-1]] = value
    return data


_DELETE = object()

SIDECARS: dict[str, dict[str, Any] | None] = {
    "no setup file": None,
    "booth file": BOOTH_FILE,
    "dof off": _variant(camera__dof__enabled=False),
    "dof bad fstop, bad focus point": _variant(camera__dof__fStop=-1, camera__dof__focusPoint=[1, "x", 2]),
    "camera on iso, angles kept": _variant(camera__view="iso"),
    "camera view only": {"camera": {"view": "top"}},
    "sweep, catcher on": _variant(environment__background="sweep", environment__shadowCatcher=True),
    "unknown background": _variant(environment__background="checkerboard"),
    "no output": _variant(output=_DELETE),
    "dark studio, no backdrop": _variant(environment__id="studio_dark", environment__backdrop__enabled=False),
    "empty object": {},
    "version 1 file, no model": _variant(schemaVersion=1, model=_DELETE),
    "up axis -X": _variant(model__upAxis="-X"),
    "unknown up axis": _variant(model__upAxis="sideways"),
    "model not an object": _variant(model=[1, 2]),
    **{f"vector: {c['name']}": c["file"] for c in VECTORS},
    **{f"up vector: {c['name']}": c["file"] for c in UP_VECTORS},
    **{f"light vector: {c['name']}": c["file"] for c in LIGHT_VECTORS},
}

CHOICES: dict[str, core.Choices] = {
    "setup file's choices": core.Choices(),
    "student picks": core.Choices(views=["front", "iso"], output="square", quality="draft"),
    "quick test size": core.Choices(views=["hero", "top"], quality="draft", width=640, height=360),
}


@pytest.fixture
def scene(tmp_path: Path) -> dict[str, Any]:
    """A GLB with a wood part, a fake asset cache holding some (not all) of the queue variants."""
    cubes = [*sample_cubes(), Cube("Shelf", (0.0, 0.12, 0.0), 0.05, palette_linear("plywood_birch.natural"))]
    glb = write_glb(tmp_path / "Rivera-Gearbox.glb", cubes)
    cache = tmp_path / "cache"
    (cache / "queue").mkdir(parents=True)
    for name in ("hdri_studio_soft.exr", "tex_wood_maple.zip"):  # studio_dark and plywood stay missing
        (cache / "queue" / name).write_bytes(b"x")
    return {"glb": glb, "cache": cache, "job_dir": tmp_path / "job"}


def queue_job(scene: dict[str, Any], sidecar: dict[str, Any] | None, choices: core.Choices) -> dict[str, Any]:
    glb: Path = scene["glb"]
    if sidecar is not None:
        glb.with_suffix(".renderbooth.json").write_text(json.dumps(sidecar))
    spec = spec_for_glb(
        glb,
        PRESETS,
        # The queue's own default views are hero/front/iso; the student default is the standard
        # set. That is a choice, not a format difference, so pass it explicitly.
        views=choices.views or STUDENT_PRESETS.standard_views(),
        env=None,
        output=choices.output,
        quality=choices.quality,
        turntable=False,
        class_name=None,
        student=None,
        single_in_folder=True,
    )
    spec = spec.model_copy(update={"width": choices.width, "height": choices.height})
    overrides = Sidecar.model_validate(sidecar).overrides if sidecar is not None else {}
    resolved = resolve_gltf(read_gltf_json(glb), overrides)
    config = Config(assets_cache=str(scene["cache"]))
    return build_blender_job(spec, PRESETS, config, scene["job_dir"], glb, resolved)


def student_job(scene: dict[str, Any], sidecar: dict[str, Any] | None, choices: core.Choices) -> dict[str, Any]:
    glb: Path = scene["glb"]
    setup = core.read_setup(sidecar)
    plan = core.plan_job(setup, STUDENT_PRESETS, choices)
    # The student package resolves with the very same renderq.shading, fed core.Override objects.
    resolved = resolve_gltf(read_gltf_json(glb), setup.overrides)
    assets = core.AssetStore.load(scene["cache"], "queue", SHARED / "assets" / "manifest.json")
    return core.build_job(
        plan,
        STUDENT_PRESETS,
        assets,
        glb_path=glb,
        output_dir=scene["job_dir"] / "render",
        texture_dir=scene["job_dir"] / "scene" / "textures",
        resolved=resolved,
    )


@pytest.mark.parametrize("choice", list(CHOICES), ids=list(CHOICES))
@pytest.mark.parametrize("sidecar", list(SIDECARS), ids=list(SIDECARS))
def test_same_job_json(scene: dict[str, Any], sidecar: str, choice: str) -> None:
    want = queue_job(scene, SIDECARS[sidecar], CHOICES[choice])
    got = student_job(scene, SIDECARS[sidecar], CHOICES[choice])
    # Byte-for-byte, so ints and floats can't drift apart (35 vs 35.0) either.
    assert json.dumps(got, sort_keys=True, indent=1) == json.dumps(want, sort_keys=True, indent=1)


def test_parity_cases_cover_the_interesting_paths(scene: dict[str, Any]) -> None:
    job = student_job(scene, BOOTH_FILE, core.Choices())
    assert job["dof"] is not None and job["environment"]["background"] == "transparent"
    assert job["environment"]["hdriPath"] is not None
    assert job["textures"]["tex_wood_maple"]["zip"] is not None
    assert job["textures"]["tex_plywood_birch"]["zip"] is None
    assert job["materials"]["unmatchedOverrides"] == ["No Such Part"]
    assert job["views"][0]["azimuthDeg"] == 35.0
    assert job["upAxis"] == "+Z"


@pytest.mark.parametrize("case", UP_VECTORS, ids=[c["name"] for c in UP_VECTORS])
def test_up_axis_vectors(case: dict[str, Any]) -> None:
    assert core.read_setup(case["file"]).up_axis == case["expected"]["upAxis"]


@pytest.mark.parametrize("case", LIGHT_VECTORS, ids=[c["name"] for c in LIGHT_VECTORS])
def test_lighting_vectors(case: dict[str, Any]) -> None:
    setup = core.read_setup(case["file"])
    env = STUDENT_PRESETS.environment(setup.env_id or STUDENT_PRESETS.default_environment)
    ev, key = core.lighting(setup, STUDENT_PRESETS, env)
    assert {"intensityEv": ev, "keyLight": key} == case["expected"]


@pytest.mark.parametrize("case", VECTORS, ids=[c["name"] for c in VECTORS])
def test_shadow_vectors(case: dict[str, Any]) -> None:
    setup = core.read_setup(case["file"])
    want = case["expected"]
    got = {
        "background": setup.background or "sweep",  # the vectors' environments default to the sweep
        "groundShadow": setup.ground_shadow,
        "shadowCatcher": "preset" if setup.sweep_shadow_catcher is None else setup.sweep_shadow_catcher,
    }
    assert got == want


@pytest.mark.parametrize(
    "data, message",
    [
        ([], "expected a JSON object"),
        ({"overrides": {"Arm": {"tint": "red"}}}, "has no family"),
        ({"camera": {"azimuthDeg": "left"}}, "should be a number"),
        ({"environment": {"backdrop": {"rgb": [1, 2]}}}, "three whole numbers"),
    ],
)
def test_bad_setup_files_say_what_is_wrong(data: Any, message: str) -> None:
    with pytest.raises(core.SetupError, match=message):
        core.read_setup(data)


def test_unknown_names_are_rejected_like_the_queue() -> None:
    with pytest.raises(core.SetupError, match="unknown view 'sideways'"):
        core.plan_job(core.Setup(), STUDENT_PRESETS, core.Choices(views=["sideways"]))
    with pytest.raises(core.SetupError, match="not a still output"):
        core.plan_job(core.Setup(), STUDENT_PRESETS, core.Choices(output="turntable"))
    with pytest.raises(core.SetupError, match="unknown environment"):
        core.plan_job(core.Setup(env_id="moon"), STUDENT_PRESETS, core.Choices())


def test_default_views_are_the_standard_set() -> None:
    plan = core.plan_job(core.Setup(), STUDENT_PRESETS, core.Choices())
    assert plan.views == [v.id for v in PRESETS.views.values()]
    assert len(plan.views) == 6
