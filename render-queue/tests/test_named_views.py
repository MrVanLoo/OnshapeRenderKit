"""Onshape named views from Render Request: parsing, angles, the call, and the job they become."""

from __future__ import annotations

import importlib.util
import math
from datetime import UTC, datetime
from pathlib import Path
from types import ModuleType

import pytest
from cassette import Cassette

from renderq.models import NamedViewAngles
from renderq.onshape.client import OnshapeClient, plan_link_job
from renderq.onshape.keys import ApiKeys
from renderq.onshape.ledger import ApiLedger
from renderq.onshape.links import DocRef, ElementKind, parse_link
from renderq.onshape.namedviews import (
    NamedView,
    NamedViewError,
    fetch_named_views,
    find_view,
    named_view_ids,
    named_views_path,
    parse_named_views,
    request_named_views,
    resolve_named_views,
    view_angles,
)

DID = "0123456789abcdef01234567"
WID = "2222222222222222bbbbbbbb"
EID = "eeeeeeeeeeeeeeee00000001"
NOW = datetime(2026, 12, 10, 12, 0, tzinfo=UTC)

RENDER_JOB = Path(__file__).resolve().parents[1] / "blender" / "render_job.py"


def _render_job() -> ModuleType:
    spec = importlib.util.spec_from_file_location("render_job_nv", RENDER_JOB)
    assert spec and spec.loader
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


rj = _render_job()


def rotate_xyz(euler: tuple[float, float, float], v: tuple[float, float, float]) -> tuple[float, float, float]:
    """Blender's XYZ Euler (X, then Y, then Z) applied to a vector."""
    x, y, z = v
    a, b, c = euler
    y, z = y * math.cos(a) - z * math.sin(a), y * math.sin(a) + z * math.cos(a)
    x, z = x * math.cos(b) + z * math.sin(b), -x * math.sin(b) + z * math.cos(b)
    x, y = x * math.cos(c) - y * math.sin(c), x * math.sin(c) + y * math.cos(c)
    return x, y, z


def blender_view_matrix(az: float, el: float, scale: float = 1.0) -> list[float]:
    """The row-major model-to-view matrix of the camera render_job builds for (az, el)."""
    euler = rj.camera_euler(az, el)
    right = rotate_xyz(euler, (1.0, 0.0, 0.0))
    up = rotate_xyz(euler, (0.0, 1.0, 0.0))
    back = rotate_xyz(euler, (0.0, 0.0, 1.0))  # a Blender camera looks down -Z: +Z points at the viewer
    m: list[float] = []
    for row, t in zip((right, up, back), (0.3, -0.1, 2.0), strict=True):
        m += [scale * c for c in row] + [t]
    return [*m, 0.0, 0.0, 0.0, 1.0]


def close_angles(got: tuple[float, float], az: float, el: float) -> None:
    daz = (got[0] - az + 180.0) % 360.0 - 180.0
    assert abs(daz) < 1e-3 and abs(got[1] - el) < 1e-3, (got, az, el)


# -- angles -----------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("az", "el"),
    [(0, 0), (90, 0), (35, 20), (45, 35.264), (215, 20), (300, -15), (0, 90), (75, 90), (130, -90), (0, -90)],
)
def test_angles_invert_the_render_camera(az: float, el: float) -> None:
    """A named view saved from exactly the camera render_job would build comes back as the same angles,
    including straight down and straight up, where the up vector sets the azimuth."""
    close_angles(view_angles(blender_view_matrix(az, el)), az, el)


def test_angles_ignore_zoom_and_pan() -> None:
    close_angles(view_angles(blender_view_matrix(35, 20, scale=4.2)), 35, 20)


def test_onshape_front_and_top() -> None:
    # Front: right = +X, up = +Z, toward the viewer = -Y. Top: identity.
    close_angles(view_angles([1, 0, 0, 0, 0, 0, 1, 0, 0, -1, 0, 0, 0, 0, 0, 1]), 0, 0)
    close_angles(view_angles([1, 0, 0, 0, 0, 1, 0, 0, 0, 0, 1, 0]), 0, 90)


def test_angles_reject_a_zero_axis() -> None:
    with pytest.raises(NamedViewError, match="zero axis"):
        view_angles([0.0] * 16)


# -- parsing and names ------------------------------------------------------------------------


def test_parse_skips_unusable_entries() -> None:
    views = parse_named_views(
        {
            "namedViews": {
                "Ok": {"viewMatrix": [1, 0, 0, 0, 0, 1, 0, 0, 0, 0, 1, 0]},
                "Short": {"viewMatrix": [1]},
                "Nan": {"viewMatrix": [math.nan] * 16},
                "None": {},
            }
        }
    )
    assert list(views) == ["Ok"]
    with pytest.raises(NamedViewError):
        parse_named_views({"nope": 1})


def test_find_view_exact_then_loose() -> None:
    m = (1.0, 0.0, 0.0, 0.0, 0.0, 1.0, 0.0, 0.0, 0.0, 0.0, 1.0, 0.0)
    views = {
        "Show Side": NamedView("Show Side", m),
        "show side": NamedView("show side", m),
        "Top  Down": NamedView("Top  Down", m),
    }
    assert find_view("show side", views).name == "show side"
    assert find_view("top down", views).name == "Top  Down"
    with pytest.raises(NamedViewError, match='"Missing".*"Show Side", "Top  Down", "show side"'):
        find_view("Missing", views)
    with pytest.raises(NamedViewError):
        find_view("SHOW SIDE", views)  # two loose matches: ambiguous


def test_request_named_views() -> None:
    assert request_named_views({"views": ["hero"]}) == []  # requests from before the field existed
    assert request_named_views({"namedViews": [" A ", "", 3, "B"]}) == ["A", "B"]
    assert request_named_views({"namedViews": "A"}) == []
    assert request_named_views(None) == []


def test_named_view_ids_are_file_safe_and_unique() -> None:
    assert named_view_ids(["Show side", "show/side", "!!!"], taken=["hero"]) == [
        "named_show_side",
        "named_show_side_2",
        "named_view",
    ]


# -- the call ---------------------------------------------------------------------------------


def test_named_views_path() -> None:
    assert named_views_path(DID, EID, ElementKind.PART_STUDIO) == f"/api/partstudios/d/{DID}/e/{EID}/namedViews"
    assert named_views_path(DID, EID, ElementKind.ASSEMBLY) == f"/api/assemblies/d/{DID}/e/{EID}/namedViews"
    with pytest.raises(ValueError):
        named_views_path(DID, EID, ElementKind.UNKNOWN)


def test_plan_adds_one_call() -> None:
    ws = parse_link(f"https://cad.onshape.com/documents/{DID}/w/{WID}/e/{EID}")
    assert sum(c.hops for c in plan_link_job(ws, named_views=True)) == 5
    assert plan_link_job(ws, named_views=True)[-1].endpoint.endswith("/namedViews")


def test_fetch_and_resolve_from_cassette(tmp_path: Path) -> None:
    ledger = ApiLedger(tmp_path / "ledger.sqlite")
    cas = Cassette("synthetic/named_views")
    client = OnshapeClient(
        ledger,
        tmp_path / "cache",
        transport=cas.transport(),
        cap=2000,
        keys=ApiKeys("AKfakeAccessKey0123456789", "SKfakeSecretKey9876543210-DO-NOT-LEAK"),
        clock=lambda: NOW,
        sleep=lambda s: None,
    )
    ref = DocRef(DID, "w", WID, EID, kind=ElementKind.PART_STUDIO)
    views = fetch_named_views(client, ref)
    assert cas.done and ledger.used(NOW) == 1
    assert sorted(views) == ["Front check", "Low back", "Show side"]
    got = resolve_named_views(["front check", "Show side", "Low back"], views)
    assert [g.name for g in got] == ["Front check", "Show side", "Low back"]
    close_angles((got[0].azimuth_deg, got[0].elevation_deg), 0, 0)
    close_angles((got[1].azimuth_deg, got[1].elevation_deg), 120, 25)
    close_angles((got[2].azimuth_deg, got[2].elevation_deg), 200, -10)
    with pytest.raises(NamedViewError, match="Broken"):
        resolve_named_views(["Broken"], views)


# -- into the job -----------------------------------------------------------------------------


def test_named_views_reach_the_blender_job(tmp_path: Path) -> None:
    from renderq.config import REPO_ROOT
    from renderq.models import JobSpec
    from renderq.presets import load_presets
    from renderq.scene import render_plan, resolve_views

    presets = load_presets(REPO_ROOT / "shared")
    spec = JobSpec(
        source="https://cad.onshape.com/documents/x",
        kind="link",
        student="s",
        views=["hero"],
        named_views=[NamedViewAngles(name="Show side", azimuth_deg=120, elevation_deg=25)],
        environment=presets.default_environment,
        output=presets.default_output,
        quality="good",
    )
    plan = render_plan(spec, presets)
    assert plan.view_count == 2
    views = resolve_views(spec, presets, plan.view_ids, plan.named_views)
    assert [v["id"] for v in views] == ["hero", "named_show_side"]
    hero = presets.view("hero")
    assert views[1] == {
        "id": "named_show_side",
        "label": "Show side",
        "azimuthDeg": 120,
        "elevationDeg": 25,
        "focalLengthMm": hero.focal_length_mm,
        "margin": hero.margin,
        "namedView": "Show side",
    }
    assert render_plan(spec, presets, "ci").view_count == 1  # CI renders hero only

    # A job queued before named views existed still loads.
    old = JobSpec.model_validate_json(
        spec.model_copy(update={"named_views": []}).model_dump_json(exclude={"named_views"})
    )
    assert old.named_views == []


def test_named_views_need_auto_up_axis() -> None:
    from renderq.cli import validate_spec
    from renderq.config import REPO_ROOT
    from renderq.models import JobSpec
    from renderq.presets import load_presets

    presets = load_presets(REPO_ROOT / "shared")
    spec = JobSpec(
        source="x",
        student="s",
        views=["hero"],
        environment=presets.default_environment,
        output=presets.default_output,
        quality="good",
        up_axis="+Y",
        named_views=[NamedViewAngles(name="A", azimuth_deg=0, elevation_deg=0)],
    )
    with pytest.raises(ValueError, match="up axis"):
        validate_spec(spec, presets)
    validate_spec(spec.model_copy(update={"up_axis": "auto"}), presets)
