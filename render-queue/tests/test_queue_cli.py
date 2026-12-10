"""Orchestration through the CLI, with a fake Blender and a fake ffmpeg."""

from __future__ import annotations

import json
import os
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from conftest import Fakes, write_config
from PIL import Image
from typer.testing import CliRunner

from renderq.blender import blender_command
from renderq.cli import app
from renderq.config import Paths, load_config
from renderq.models import JobStatus
from renderq.queue import JobQueue

runner = CliRunner()


def cli(*args: str, input: str | None = None) -> tuple[int, str]:
    result = runner.invoke(app, list(args), input=input)
    return result.exit_code, result.output


def queue() -> JobQueue:
    return JobQueue(Paths().queue_db)


def job_dir(job_id: int) -> Path:
    return Paths().job_dir(job_id)


# -- config and home --------------------------------------------------------------------------


def test_home_comes_from_env(renderkit_home: Path) -> None:
    assert Paths().root == renderkit_home
    cfg = load_config(Paths())
    assert (renderkit_home / "config.toml").exists()
    assert cfg.blender_path.endswith("Blender")
    assert cfg.api.effective_cap() == 2000


def test_blender_command_shape(tmp_path: Path) -> None:
    cmd = blender_command("/x/Blender", tmp_path / "job.json", caffeinate=False)
    assert cmd[:6] == ["/x/Blender", "-b", "--factory-startup", "--python-exit-code", "1", "-P"]
    assert cmd[6].endswith("blender/render_job.py")
    assert cmd[7:] == ["--", str(tmp_path / "job.json")]


# -- intake -----------------------------------------------------------------------------------


def test_add_glb_defaults(fakes: Fakes, sample_glb: Path) -> None:
    code, out = cli("add-glb", str(sample_glb), "--class", "Period 3")
    assert code == 0, out
    job = queue().get(1)
    assert job.spec.student == "robot_arm"
    assert job.spec.class_name == "Period 3"
    assert job.spec.views == ["hero", "front", "iso"]
    assert job.spec.environment == "studio_white"
    assert job.spec.output == "slide_16x9"
    assert job.spec.quality == "good"


def test_add_glb_reads_sidecar_and_flags_win(fakes: Fakes, sample_glb: Path) -> None:
    sidecar = {
        "schemaVersion": 1,
        "overrides": {"Bracket": {"family": "steel"}},
        "camera": {"view": "hero", "azimuthDeg": 50, "focalLengthMm": 85},
        "environment": {"id": "studio_dark", "rotationDeg": 90, "backdrop": {"enabled": True, "rgb": [10, 20, 30]}},
        "output": {"id": "square", "quality": "draft"},
        "boothVersion": "ignored-unknown-key",
    }
    sample_glb.with_suffix(".renderbooth.json").write_text(json.dumps(sidecar))
    code, out = cli("add-glb", str(sample_glb), "--quality", "final", "--student", "Sam")
    assert code == 0, out
    assert "sidecar" in out
    spec = queue().get(1).spec
    assert spec.overrides["Bracket"].family == "steel"
    assert spec.environment == "studio_dark"
    assert spec.env_rotation_deg == 90
    assert spec.backdrop_rgb == (10, 20, 30)
    assert spec.output == "square"
    assert spec.quality == "final"  # flag beats sidecar
    assert spec.camera is not None and spec.camera.azimuth_deg == 50
    assert spec.student == "Sam"


def test_add_glb_folder(fakes: Fakes, sample_glb: Path) -> None:
    from glbgen import sample_cubes, write_glb

    write_glb(sample_glb.parent / "second.glb", sample_cubes()[:1])
    code, out = cli("add-glb", str(sample_glb.parent), "-v", "hero")
    assert code == 0, out
    assert [j.spec.student for j in queue().jobs()] == ["robot_arm", "second"]


def test_add_glb_rejects_unknown_view(fakes: Fakes, sample_glb: Path) -> None:
    code, out = cli("add-glb", str(sample_glb), "-v", "upside_down")
    assert code == 1
    assert "unknown view" in out


def test_add_glb_rejects_turntable_output(fakes: Fakes, sample_glb: Path) -> None:
    code, _ = cli("add-glb", str(sample_glb), "--output", "turntable")
    assert code == 1


def test_add_rejects_a_bad_link() -> None:
    code, out = cli("add", "https://cad.onshape.com/documents/abc")
    assert code == 1 and "expected /documents/" in out
    assert queue().jobs() == []


# -- run --------------------------------------------------------------------------------------


def test_run_end_to_end_with_fake_blender(fakes: Fakes, sample_glb: Path) -> None:
    cli("add-glb", str(sample_glb), "--student", "Ada L", "--class", "P3", "--output", "square")
    code, out = cli("run")
    assert code == 0, out
    assert "Estimated render time" in out
    job = queue().get(1)
    assert job.status == JobStatus.DONE
    assert job.last_stage == "deliver"
    outbox = Path(job.outbox or "")
    assert outbox.parent == Paths().outbox / "P3" / "Ada L"
    assert outbox.name.endswith("-job00001")
    assert sorted(p.name for p in outbox.iterdir()) == [
        "contact_sheet.png",
        "front.png",
        "hero.png",
        "iso.png",
        "provenance.json",
    ]
    with Image.open(outbox / "hero.png") as im:
        assert im.size == (1600, 1600)
    prov = json.loads((outbox / "provenance.json").read_text())
    assert prov["source"] == "robot_arm.glb"
    assert prov["presetsSha256"]["views.json"]
    assert prov["render"]["samples"] == 256
    assert (job_dir(1) / "logs" / "blender-1.log").exists()
    bjob = json.loads((job_dir(1) / "scene" / "job.json").read_text())
    assert bjob["environment"]["hdriPath"] is None  # not fetched: gray world
    assert bjob["look"]["toneMapping"] == "pbr_neutral"


def test_failed_job_resumes_at_render(fakes: Fakes, sample_glb: Path) -> None:
    cli("add-glb", str(sample_glb))
    fakes.mode("fail_after_first")
    code, out = cli("run")
    assert code == 1
    job = queue().get(1)
    assert job.status == JobStatus.FAILED
    assert job.last_stage == "scene"
    assert job.error and job.error.startswith("render:")
    assert (job_dir(1) / "render" / "hero.png").exists()
    fetched = (job_dir(1) / "fetch" / ".done").stat().st_mtime_ns

    code, out = cli("retry", "1")
    assert code == 0 and "last finished stage: scene" in out
    fakes.mode("ok")
    code, out = cli("run")
    assert code == 0, out
    assert queue().get(1).status == JobStatus.DONE
    assert (job_dir(1) / "fetch" / ".done").stat().st_mtime_ns == fetched  # fetch did not run again
    assert fakes.calls == 2
    assert (job_dir(1) / "logs" / "blender-2.log").exists()


def test_wrong_size_render_fails(fakes: Fakes, sample_glb: Path) -> None:
    cli("add-glb", str(sample_glb), "-v", "hero")
    fakes.mode("wrong_size")
    code, out = cli("run")
    assert code == 1
    assert "expected 1920x1080" in (queue().get(1).error or "")


def test_timeout_kills_blender(fakes: Fakes, sample_glb: Path, renderkit_home: Path) -> None:
    cfg = (renderkit_home / "config.toml").read_text()
    (renderkit_home / "config.toml").write_text(cfg + "[timeouts]\nscene_seconds = 5\nview_seconds = 1\n")
    cli("add-glb", str(sample_glb), "-v", "hero")
    fakes.mode("hang")
    code, _ = cli("run")
    assert code == 1
    assert "timed out" in (queue().get(1).error or "")
    assert "killed Blender" in (job_dir(1) / "logs" / "blender-1.log").read_text()


def test_turntable_encodes_and_deletes_frames(fakes: Fakes, sample_glb: Path) -> None:
    cli("add-glb", str(sample_glb), "-v", "hero", "--turntable")
    code, out = cli("run")
    assert code == 1 and "Start this batch?" in out  # turntables ask first, default no
    code, out = cli("run", "--yes")
    assert code == 0, out
    assert "turntable 96 frames" in out
    post = job_dir(1) / "post"
    assert (post / "turntable.mp4").read_bytes() == b"fake mp4"
    assert not (job_dir(1) / "render" / "turntable").exists()
    assert (Path(queue().get(1).outbox or "") / "turntable.mp4").exists()


def test_turntable_encode_failure_keeps_frames(fakes: Fakes, sample_glb: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("FAKE_FFMPEG_FAIL", "1")
    cli("add-glb", str(sample_glb), "-v", "hero", "--turntable")
    code, _ = cli("run", "--yes")
    assert code == 1
    assert len(list((job_dir(1) / "render" / "turntable").glob("frame_*.png"))) == 96
    assert queue().get(1).error and "post:" in (queue().get(1).error or "")


def test_ci_preset(fakes: Fakes, sample_glb: Path) -> None:
    cli("add-glb", str(sample_glb), "--turntable")
    code, out = cli("run", "--preset", "ci")
    assert code == 0, out
    bjob = json.loads((job_dir(1) / "scene" / "job.json").read_text())
    assert [v["id"] for v in bjob["views"]] == ["hero"]
    assert bjob["render"] == {"width": 320, "height": 180, "samples": 8, "denoise": False, "device": "cpu"}
    assert bjob["turntable"] is None
    with Image.open(job_dir(1) / "render" / "hero.png") as im:
        assert im.size == (320, 180)


def test_changed_settings_rerender(fakes: Fakes, sample_glb: Path) -> None:
    cli("add-glb", str(sample_glb), "-v", "hero")
    assert cli("run", "--preset", "ci")[0] == 0
    # Pretend the render never finished, then run without the CI preset: the scene hash differs,
    # so the old 320x180 render is thrown away and the view renders again at full size.
    for stage in ("render", "post", "deliver"):
        (job_dir(1) / stage / ".done").unlink()
    queue().retry(1)
    code, out = cli("run")
    assert code == 0, out
    assert "settings changed" in out
    with Image.open(job_dir(1) / "render" / "hero.png") as im:
        assert im.size == (1920, 1080)


def test_dry_run_prints_estimate_only(fakes: Fakes, sample_glb: Path) -> None:
    cli("add-glb", str(sample_glb))
    code, out = cli("run", "--dry-run")
    assert code == 0
    assert "job 1: 3 view(s) 2m 15s" in out
    assert queue().get(1).status == JobStatus.QUEUED
    assert fakes.calls == 0


def test_run_max(fakes: Fakes, sample_glb: Path) -> None:
    cli("add-glb", str(sample_glb), "-v", "hero")
    cli("add-glb", str(sample_glb), "-v", "hero")
    assert cli("run", "--max", "1")[0] == 0
    assert [j.status for j in queue().jobs()] == [JobStatus.DONE, JobStatus.QUEUED]


def test_interrupted_job_is_requeued(fakes: Fakes, sample_glb: Path) -> None:
    cli("add-glb", str(sample_glb), "-v", "hero")
    queue().update(1, status=JobStatus.RUNNING)
    code, out = cli("run")
    assert code == 0 and "put back in the queue" in out


def test_status_and_retry_errors(fakes: Fakes, sample_glb: Path) -> None:
    cli("add-glb", str(sample_glb))
    code, out = cli("status")
    assert code == 0 and "robot_arm" in out and "queued: 1" in out
    code, out = cli("retry", "99")
    assert code == 1


def test_purge(fakes: Fakes, sample_glb: Path) -> None:
    cli("add-glb", str(sample_glb), "-v", "hero")
    assert cli("run")[0] == 0
    old_outbox = Path(queue().get(1).outbox or "")
    q = queue()
    spec = q.get(1).spec
    new = q.add(spec)  # a fresh job stays
    old_ts = (datetime.now(UTC) - timedelta(days=200)).isoformat(timespec="seconds")
    import sqlite3

    with sqlite3.connect(Paths().queue_db) as c:
        c.execute("UPDATE jobs SET created_at = ? WHERE id = 1", (old_ts,))
    code, out = cli("purge", "--older-than", "120d", input="n\n")
    assert code == 1 and queue().get(1)
    code, out = cli("purge", "--older-than", "120d", "--yes")
    assert code == 0, out
    assert [j.id for j in queue().jobs()] == [new.id]
    assert not job_dir(1).exists()
    assert not old_outbox.exists()


# -- doctor -----------------------------------------------------------------------------------


def test_doctor_with_fakes(fakes: Fakes, fake_keyring: object) -> None:
    code, out = cli("doctor")
    assert "blender: 5.2.5" in out
    assert "ffmpeg: ffmpeg version fake" in out
    assert "onshape key: none in keyring" in out
    assert "not fetched" in out
    if os.uname().sysname == "Darwin":
        assert "metal: Fake M5 GPU" in out
    assert code == 0, out


def test_doctor_key_presence_never_prints_secret(fakes: Fakes, fake_keyring: object) -> None:
    import keyring

    keyring.set_password("renderkit-onshape", "default", '{"accessKey": "AK-SECRET-1", "secretKey": "SK-SECRET-2"}')
    code, out = cli("doctor")
    assert "onshape key: present" in out
    assert "SECRET" not in out


def test_doctor_fails_without_blender(renderkit_home: Path, tmp_path: Path) -> None:
    write_config(renderkit_home, blender_path=f'"{tmp_path / "nope"}"', ffmpeg_path='"definitely-not-ffmpeg"')
    code, out = cli("doctor")
    assert code == 1
    assert "[FAIL] blender" in out
