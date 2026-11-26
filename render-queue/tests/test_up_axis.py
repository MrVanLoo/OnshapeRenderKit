"""The student's up-axis override: sidecar model.upAxis (schema version 2) and --up-axis reach
job.json's "upAxis", which render_job.import_and_normalize applies (shared/glb/vectors/up_axis.json,
tests/test_normalize_vectors.py). Blender is faked here."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest
from conftest import Fakes
from test_background_dof import BOOTH_FILE, spec
from test_queue_cli import cli, job_dir, queue
from test_render_job_math import rj

from renderq.models import UP_AXES, JobSpec, Sidecar

V2_FILE: dict[str, Any] = {**json.loads(json.dumps(BOOTH_FILE)), "schemaVersion": 2, "model": {"upAxis": "+Z"}}


def test_queue_and_render_job_offer_the_same_choices() -> None:
    assert set(UP_AXES) == set(rj.UP_MATRICES)
    schema = json.loads((Path(__file__).resolve().parents[2] / "shared" / "glb" / "vectors.schema.json").read_text())
    assert set(UP_AXES) == set(schema["$defs"]["case"]["properties"]["upAxis"]["enum"])


def test_version_1_sidecar_is_auto() -> None:
    assert Sidecar.model_validate(BOOTH_FILE).up_axis == "auto"
    assert Sidecar.model_validate(V2_FILE).up_axis == "+Z"


def test_jobs_queued_before_the_field_existed_are_auto() -> None:
    old = {"source": "/x.glb", "student": "s", "views": ["hero"], "environment": "e", "output": "o", "quality": "good"}
    assert JobSpec.model_validate(old).up_axis == "auto"


def test_intake_reads_the_sidecar_and_the_flag_wins(fakes: Fakes, sample_glb: Path) -> None:
    assert spec(sample_glb).up_axis == "auto"
    assert spec(sample_glb, V2_FILE).up_axis == "+Z"
    assert spec(sample_glb, V2_FILE, up_axis="auto").up_axis == "auto"
    assert spec(sample_glb, BOOTH_FILE, up_axis="-X").up_axis == "-X"
    with pytest.raises(ValueError, match="unknown up axis"):
        spec(sample_glb, up_axis="Z")


def test_cli_flag_and_job_json(fakes: Fakes, sample_glb: Path) -> None:
    sample_glb.with_suffix(".renderbooth.json").write_text(json.dumps(V2_FILE))
    code, out = cli("add-glb", str(sample_glb))
    assert code == 0, out
    assert queue().get(1).spec.up_axis == "+Z"
    code, out = cli("add-glb", str(sample_glb), "--up-axis", "+X")
    assert code == 0, out
    assert queue().get(2).spec.up_axis == "+X"
    code, out = cli("add-glb", str(sample_glb), "--up-axis", "sideways")
    assert code == 1 and "unknown up axis" in out

    code, out = cli("run", "--yes")
    assert code == 0, out
    assert json.loads((job_dir(1) / "scene" / "job.json").read_text())["upAxis"] == "+Z"
    assert json.loads((job_dir(2) / "scene" / "job.json").read_text())["upAxis"] == "+X"
