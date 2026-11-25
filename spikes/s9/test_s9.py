"""Spike S9 harness: the pure parts (generator, stats, recommendations, report), plus one tiny
end-to-end run that skips when Blender 5.2 LTS isn't installed."""

from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))

import robotgen  # noqa: E402
import run_s9  # noqa: E402
import s9report  # noqa: E402
import s9stats  # noqa: E402

from renderq.blender import find_pinned_blender  # noqa: E402
from renderq.config import PINNED_BLENDER_VERSION  # noqa: E402
from renderq.glb import read_gltf_json  # noqa: E402
from renderq.shading import resolve_gltf  # noqa: E402

# -- generator -------------------------------------------------------------------------------


def test_allocate_counts_sums_and_gives_every_type_one() -> None:
    counts = robotgen.allocate_counts(347, [t.share for t in robotgen.PART_TYPES])
    assert sum(counts) == 347
    assert min(counts) >= 1
    assert robotgen.allocate_counts(3, [0.5, 0.3, 0.1, 0.1]) == [2, 1, 0, 0]
    assert robotgen.allocate_counts(0, [1.0]) == [0]


def test_cylinder_segments_hit_the_budget() -> None:
    for tris in (100, 2_000, 40_000):
        s, r = robotgen.cylinder_segments(tris)
        assert abs(2 * s + 2 * s * r - tris) / tris < 0.1


@pytest.fixture(scope="module")
def robot(tmp_path_factory: pytest.TempPathFactory) -> tuple[Path, robotgen.RobotStats]:
    return robotgen.cached_robot(tmp_path_factory.mktemp("s9"), parts=80, triangles=100_000, lights=3)


def test_generator_counts(robot: tuple[Path, robotgen.RobotStats]) -> None:
    glb, stats = robot
    assert stats.parts == 80
    assert stats.light_parts == 3
    assert stats.meshes >= 3 * stats.parts  # per-face meshes: at least 3 per part
    assert abs(stats.triangles - 100_000) / 100_000 < 0.1
    assert sum(stats.kinds.values()) == 80
    assert {"wheel", "screw", "gear", "led"} <= set(stats.kinds)
    gltf = read_gltf_json(glb)
    assert run_s9.gltf_stats(gltf)["triangles"] == stats.triangles
    assert len(run_s9.part_nodes(gltf)) == 80
    # Cached: a second call reuses the file.
    again, stats2 = robotgen.cached_robot(glb.parent, parts=80, triangles=100_000, lights=3)
    assert again == glb and stats2 == stats


def test_generator_colors_all_resolve_from_the_palette(robot: tuple[Path, robotgen.RobotStats]) -> None:
    resolved = resolve_gltf(read_gltf_json(robot[0]), {})
    steps = {spec["step"] for spec in resolved["byColor"].values()}
    assert steps == {"palette"}
    families = {spec["family"] for spec in resolved["byColor"].values()}
    assert "light" in families and "steel" in families and "rubber" in families


def test_generator_is_deterministic() -> None:
    a = robotgen.plan_parts(50, 20_000, 2, seed=1)
    b = robotgen.plan_parts(50, 20_000, 2, seed=1)
    assert [(p.name, p.color, p.translation) for p in a] == [(p.name, p.color, p.translation) for p in b]


def test_pick_small_parts_and_light_overrides(robot: tuple[Path, robotgen.RobotStats]) -> None:
    gltf = read_gltf_json(robot[0])
    names = run_s9.pick_small_parts(gltf, 20)
    assert len(names) == len(set(names)) == 20
    assert all(n.startswith(("Screw", "Led", "Standoff")) for n in names)
    overrides = run_s9.light_overrides(names)
    resolved = resolve_gltf(gltf, overrides)
    # Part nodes hold no mesh themselves, so resolve_gltf lists them as unmatched (a warning only);
    # render_job.override_for still finds them by walking up from each face mesh.
    assert set(resolved["parts"]) == {f"{n}" for n in names}
    assert {spec["family"] for spec in resolved["parts"].values()} == {"light"}


# -- stats -----------------------------------------------------------------------------------


def test_summarize_sustained() -> None:
    times = [10.0, 10.0, 11.0, 12.0, 12.0, 12.0, 12.0, 12.0]
    s = s9stats.summarize_sustained(times)
    assert s["count"] == 8 and s["first"] == 10.0
    assert s["median"] == 12.0
    assert s["best5Avg"] == 11.0  # fastest 5 in a row
    assert s["last5Avg"] == 12.0
    assert s["slowdownPct"] == 9.1
    warmup = s9stats.summarize_sustained([2.0, 2.0, 1.0, 1.0, 1.0, 1.0, 1.0, 1.1, 1.1, 1.1, 1.1, 1.1])
    assert warmup["best5Avg"] == 1.0 and warmup["slowdownPct"] == 10.0  # slow warm-up renders don't hide it
    assert s9stats.summarize_sustained([]) == {"count": 0}
    assert s9stats.summarize_sustained([4.0])["slowdownPct"] == 0.0


def test_minute_bins_and_frames() -> None:
    renders = [{"at": 0.0, "seconds": 20.0}, {"at": 20.0, "seconds": 22.0}, {"at": 61.0, "seconds": 30.0}]
    assert s9stats.minute_bins(renders) == [
        {"minute": 1, "renders": 2, "avgSeconds": 21.0},
        {"minute": 2, "renders": 1, "avgSeconds": 30.0},
    ]
    f = s9stats.summarize_frames([9.0, 3.0, 3.0, 4.0])
    assert f["first"] == 9.0 and f["warmMedian"] == 3.0 and f["firstOverWarm"] == 3.0


def test_config_value_rounds_up_with_margin() -> None:
    assert s9stats.config_value(50.0) == 55.0
    assert s9stats.config_value(51.0) == 60.0
    assert s9stats.config_value(3.2) == 4.0


def test_turntable_options_pick_the_first_within_budget() -> None:
    preset = s9stats.TurntableOption(96, 1280, 720, 64)
    rows, pick = s9stats.turntable_options(5.0, preset)  # 96 x 5 s = 8 min: the preset fits
    assert pick == 0 and rows[0]["minutes"] == 8.0
    rows, pick = s9stats.turntable_options(10.0, preset)  # 16 min; 32 samples -> 8 min
    assert pick == 1 and rows[1]["frameSeconds"] == 5.0
    rows, pick = s9stats.turntable_options(100.0, preset)
    assert pick == len(rows) - 1 and not rows[pick]["fitsBudget"]


def sample_results() -> dict[str, object]:
    def step(w: int, h: int, s: int, secs: float | None) -> dict[str, object]:
        return {
            "render": {"width": w, "height": h, "samples": s, "denoise": True},
            "renderSeconds": secs,
            "sceneSeconds": 12.0,
            "sceneTimings": {"import": 3.0, "join": 6.0},
            "peakRssMB": 900.0,
        }

    sustained = step(1920, 1080, 256, 40.0)
    times = [30.0] * 6 + [33.0] * 5
    sustained.update(
        summary=s9stats.summarize_sustained(times),
        minutes=20.0,
        coldSeconds=40.0,
        minuteBins=[{"minute": 1, "renders": 2, "avgSeconds": 30.0}],
        thermalBefore=["CPU_Speed_Limit = 100"],
    )
    turntable = step(1280, 720, 64, None)
    turntable.update(frames=10, frameSeconds=[6.0] + [4.0] * 9, summary=s9stats.summarize_frames([6.0] + [4.0] * 9))
    lights = step(1920, 1080, 256, 44.0)
    lights.update(environment="studio_night", lightParts=20, vsBaselinePct=10.0)
    return {
        "mode": "full",
        "machine": {"model": "Mac17,1", "chip": "Apple M5"},
        "blender": {"version": "5.2.5", "device": "METAL", "gpus": ["Apple M5 (GPU - 8 cores)"]},
        "model": {"name": "s9-robot.glb", "synthetic": True, "parts": 350, "triangles": 1_000_000},
        "steps": {
            "hero": step(1920, 1080, 256, 32.0),
            "quality_draft": step(1920, 1080, 64, 10.0),
            "quality_final": step(1920, 1080, 1024, 120.0),
            "turntable": turntable,
            "lights_baseline": step(1920, 1080, 256, 40.0),
            "lights": lights,
            "sustained": sustained,
        },
    }


def test_recommend() -> None:
    results = sample_results()
    rec = s9stats.recommend(
        results, {"draft": 64, "good": 256, "final": 1024}, s9stats.TurntableOption(96, 1280, 720, 64)
    )
    assert rec["thermalFactor"] == 1.1
    assert rec["viewSeconds1080p"] == {"good": 33.0, "draft": 11.0, "final": 132.0}
    assert rec["turntableFrameSeconds"] == 4.4
    assert rec["turntableProposal"]["frames"] == 96 and rec["turntableProposal"]["samples"] == 64
    assert rec["proposedConfig"]["view_seconds_1080p"] == {"good": 40.0, "draft": 15.0, "final": 150.0}
    assert rec["proposedConfig"]["turntable_frame_seconds"] == 5.0
    assert rec["proposedConfig"]["scene_seconds"] == 15.0


def test_recommend_without_sustained_or_qualities() -> None:
    results = sample_results()
    steps = results["steps"]
    assert isinstance(steps, dict)
    for k in ("sustained", "quality_draft", "quality_final"):
        del steps[k]
    rec = s9stats.recommend(
        results, {"draft": 64, "good": 256, "final": 1024}, s9stats.TurntableOption(96, 1280, 720, 64)
    )
    assert rec["thermalFactor"] == 1.0
    assert rec["viewSeconds1080p"] == {"good": 32.0, "draft": 8.0, "final": 128.0}


def test_report_renders_every_section() -> None:
    results = sample_results()
    results["recommendations"] = s9stats.recommend(
        results, {"draft": 64, "good": 256, "final": 1024}, s9stats.TurntableOption(96, 1280, 720, 64)
    )
    md = s9report.render_markdown(results)
    for heading in (
        "## Test machine",
        "## 1. Import",
        "## 2. Hero",
        "## 3. Turntable",
        "## 4. Small Light",
        "## 5. Sustained",
        "## 6. Memory",
        "## Recommendations",
        "### Turntable defaults",
    ):
        assert heading in md
    assert "turntable_frame_seconds = 5.0" in md
    assert "good = 40.0" in md
    assert "Apple M5 (GPU - 8 cores)" in md
    assert '"frames": 96' in md
    assert "do not count" not in md
    results["mode"] = "quick"
    assert "do not count" in s9report.render_markdown(results)
    assert s9report.render_markdown({"steps": {}}).startswith("# S9")


# -- real Blender ----------------------------------------------------------------------------

BLENDER = find_pinned_blender(PINNED_BLENDER_VERSION)


@pytest.mark.skipif(BLENDER is None, reason=f"Blender {PINNED_BLENDER_VERSION} is not installed")
def test_harness_end_to_end_tiny(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("RENDERKIT_HOME", str(tmp_path / "home"))
    assert BLENDER is not None
    rc = run_s9.main(
        [
            "--quick",
            "--parts",
            "12",
            "--triangles",
            "4000",
            "--minutes",
            "0.03",
            "--steps",
            "hero,turntable,sustained",
            "--blender",
            BLENDER,
            "--out",
            str(tmp_path / "out"),
        ]
    )
    assert rc == 0
    files = list((tmp_path / "out").glob("s9-results-quick-*.json"))
    assert len(files) == 1
    results = json.loads(files[0].read_text())
    hero = results["steps"]["hero"]
    assert hero["joinedParts"] == 12 and hero["meshesAfterJoin"] == 12
    assert hero["renderSeconds"] > 0
    assert results["steps"]["turntable"]["summary"]["count"] == 4
    assert results["steps"]["sustained"]["summary"]["count"] >= 1
    assert "good" in results["recommendations"]["viewSeconds1080p"]
    assert not list((tmp_path / "out").glob("s9-work-*"))  # renders deleted
