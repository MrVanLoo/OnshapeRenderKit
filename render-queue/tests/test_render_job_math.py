"""The pure math in blender/render_job.py, tested without Blender (shared/presets/PRESETS.md)."""

from __future__ import annotations

import importlib.util
import math
from pathlib import Path
from types import ModuleType

import pytest

from renderq.shading import color_key

RENDER_JOB = Path(__file__).resolve().parents[1] / "blender" / "render_job.py"


def _load() -> ModuleType:
    spec = importlib.util.spec_from_file_location("render_job", RENDER_JOB)
    assert spec and spec.loader
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


rj = _load()


def rotate_xyz(euler: tuple[float, float, float], v: tuple[float, float, float]) -> tuple[float, float, float]:
    """Apply Blender's XYZ Euler (X first, then Y, then Z) to a vector."""
    x, y, z = v
    a, b, c = euler
    y, z = y * math.cos(a) - z * math.sin(a), y * math.sin(a) + z * math.cos(a)
    x, z = x * math.cos(b) + z * math.sin(b), -x * math.sin(b) + z * math.cos(b)
    x, y = x * math.cos(c) - y * math.sin(c), x * math.sin(c) + y * math.cos(c)
    return (x, y, z)


def test_imports_only_bpy_and_stdlib() -> None:
    src = RENDER_JOB.read_text()
    imports = {line.split()[1].split(".")[0] for line in src.splitlines() if line.startswith(("import ", "from "))}
    assert imports <= {"__future__", "json", "math", "os", "re", "sys", "time", "typing", "bpy"}


@pytest.mark.parametrize(
    "az,el,expected",
    [(0, 0, (0, -1, 0)), (90, 0, (1, 0, 0)), (180, 0, (0, 1, 0)), (0, 90, (0, 0, 1))],
)
def test_direction_conventions(az: float, el: float, expected: tuple[float, float, float]) -> None:
    d = rj.camera_direction(az, el)
    assert d == pytest.approx(expected, abs=1e-9)


@pytest.mark.parametrize("az,el", [(35, 20), (0, 0), (90, 0), (45, 35.264), (215, 20), (0, 90), (123, 89)])
def test_camera_euler_looks_at_model(az: float, el: float) -> None:
    look = rotate_xyz(rj.camera_euler(az, el), (0.0, 0.0, -1.0))
    d = rj.camera_direction(az, el)
    assert look == pytest.approx((-d[0], -d[1], -d[2]), abs=1e-9)


def test_top_view_up_is_plus_y() -> None:
    up = rotate_xyz(rj.camera_euler(0, 90), (0.0, 1.0, 0.0))
    assert up == pytest.approx((0, 1, 0), abs=1e-9)


def test_framing_distance_matches_presets_math() -> None:
    # 50 mm on 1920x1080: fovLong = 2 atan(18/50); fovShort from the 9:16 ratio.
    fov_long = 2 * math.atan(18 / 50)
    fov_short = 2 * math.atan(math.tan(fov_long / 2) * 1080 / 1920)
    assert rj.fov_short(50, 1920, 1080) == pytest.approx(fov_short)
    assert rj.camera_distance(1.0, 50, 1920, 1080, 0.08) == pytest.approx(1 / math.sin(fov_short / 2) * 1.08)
    # Portrait uses the same short side math.
    assert rj.fov_short(50, 1600, 2000) == pytest.approx(rj.fov_short(50, 2000, 1600))


def test_sphere_fits_frame() -> None:
    d = rj.camera_distance(1.0, 50, 1920, 1080, 0.0)
    half = rj.fov_short(50, 1920, 1080) / 2
    assert math.asin(1.0 / d) == pytest.approx(half)


def test_turntable_stops_one_step_short() -> None:
    angles = rj.turntable_angles(96)
    assert len(angles) == 96
    assert angles[0] == 0
    assert angles[-1] == pytest.approx(360 - 360 / 96)


def test_color_key_matches_python_side() -> None:
    for rgba in [(0.5, 0.2, 0.1, 1.0), (0.0, 0.0, 0.0, 0.5), (1.0, 1.0, 1.0, 1.0), (0.0031, 0.04, 0.9, 0.2)]:
        assert rj.color_key(rgba) == color_key(list(rgba))


def test_nearest_key_tolerates_float_rounding() -> None:
    assert rj.nearest_key("a82229ff", ["a82329ff", "000000ff"]) == "a82329ff"
    assert rj.nearest_key("a82229ff", ["a8282fff"]) is None


def test_sweep_profile_is_continuous_and_rises() -> None:
    pts = rj.sweep_profile(1.0)
    assert pts[0][1] == 0 and pts[-1][1] == pytest.approx(30.0)
    zs = [z for _, z in pts]
    assert zs == sorted(zs)


def test_part_groups_joins_per_face_meshes_under_one_part() -> None:
    parents: dict[str, str | None] = {
        "Wheel/face0": "Wheel",
        "Wheel/face1": "Wheel",
        "Screw/face0": "Screw",  # a single mesh: nothing to join
        "Cube A": "RK_Root",  # top-level meshes under the normalizer's root stay separate
        "Cube B": "RK_Root",
        "Loose": None,
    }
    assert rj.part_groups(parents, {"RK_Root"}) == {"Wheel": ["Wheel/face0", "Wheel/face1"]}
