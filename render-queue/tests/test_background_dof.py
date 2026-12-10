"""Transparent background and depth of field: sidecar parsing, flags, job.json, provenance, and the
contact sheet. The booth writes these fields (booth/src/setup/renderbooth.ts); Blender is faked."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest
from conftest import Fakes
from PIL import Image
from test_queue_cli import cli, job_dir, queue

from renderq.cli import spec_for_glb
from renderq.config import Paths, load_config
from renderq.models import DEFAULT_FSTOP, Sidecar
from renderq.post import contact_sheet, on_white
from renderq.presets import load_presets

# booth/README.md's example, with the new fields switched on, as serialize() writes it.
BOOTH_FILE: dict[str, Any] = {
    "format": "renderbooth",
    "schemaVersion": 1,
    "boothVersion": "0.1.0",
    "savedAt": "2026-11-24T12:00:00.000Z",
    "overrides": {"Bracket": {"family": "steel", "tint": None, "level": None}},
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
        "rotationDeg": 0,
        "backdrop": {"enabled": True, "rgb": [240, 240, 240]},
        "shadowCatcher": False,
        "groundShadow": True,
        "background": "transparent",
    },
    "output": {"id": "slide_16x9", "quality": "good"},
}


def parse(data: dict[str, Any]) -> Sidecar:
    return Sidecar.model_validate(data)


# -- sidecar parsing --------------------------------------------------------------------------


def test_sidecar_reads_the_booth_file() -> None:
    sc = parse(BOOTH_FILE)
    assert sc.environment is not None
    assert sc.environment.background == "transparent"
    assert sc.environment.shadow_catcher is False
    assert sc.environment.ground_shadow is True
    assert sc.camera is not None and sc.camera.dof is not None
    dof = sc.camera.dof
    assert dof.enabled is True
    assert dof.f_stop == 2.8
    assert dof.focus_distance_m == 0.412
    assert dof.focus_point == (0.01, -0.02, 0.03)


def test_sidecar_without_new_fields_defaults_to_sweep_and_no_dof() -> None:
    old = json.loads(json.dumps(BOOTH_FILE))
    del old["camera"]["dof"]
    del old["environment"]["background"]
    sc = parse(old)
    assert sc.environment is not None and sc.environment.background is None
    assert sc.camera is not None and sc.camera.dof is None


def test_sidecar_dof_defaults_and_lenient_values() -> None:
    # The booth's DEFAULT_DOF, as written before the student turns depth of field on.
    off = parse(
        {
            "schemaVersion": 1,
            "camera": {"dof": {"enabled": False, "fStop": 2.8, "focusDistanceM": None, "focusPoint": None}},
        }
    )
    assert off.camera is not None and off.camera.dof is not None
    assert off.camera.dof.enabled is False and off.camera.dof.focus_point is None
    # Missing fields take the booth's defaults; only `true` turns it on (like parseDof).
    bare = parse({"schemaVersion": 1, "camera": {"dof": {"enabled": True}}}).camera
    assert bare is not None and bare.dof is not None
    assert bare.dof.enabled and bare.dof.f_stop == DEFAULT_FSTOP == 2.8 and bare.dof.focus_point is None
    weird = parse(
        {
            "schemaVersion": 1,
            "camera": {"dof": {"enabled": "yes", "fStop": -2, "focusDistanceM": "far", "focusPoint": [1, 2], "x": 1}},
        }
    ).camera
    assert weird is not None and weird.dof is not None
    assert weird.dof.enabled is False
    assert weird.dof.f_stop == DEFAULT_FSTOP
    assert weird.dof.focus_distance_m is None
    assert weird.dof.focus_point is None
    nan_point = parse({"schemaVersion": 1, "camera": {"dof": {"focusPoint": [0, "a", 1]}}}).camera
    assert nan_point is not None and nan_point.dof is not None and nan_point.dof.focus_point is None


def test_sidecar_unknown_background_means_sweep_and_unknown_keys_are_ignored() -> None:
    sc = parse(
        {"schemaVersion": 1, "environment": {"id": "studio_soft", "background": "chroma", "glow": 3}, "future": {}}
    )
    assert sc.environment is not None and sc.environment.background is None


# -- intake: flags beat the sidecar ------------------------------------------------------------


def spec(glb: Path, sidecar: dict[str, Any] | None = None, **flags: Any) -> Any:
    if sidecar is not None:
        glb.with_suffix(".renderbooth.json").write_text(json.dumps(sidecar))
    presets = load_presets(Path(load_config(Paths()).shared_dir))
    args: dict[str, Any] = dict(
        views=None,
        env=None,
        output=None,
        quality=None,
        turntable=False,
        class_name=None,
        student=None,
        single_in_folder=True,
    )
    args.update(flags)
    return spec_for_glb(glb, presets, **args)


def test_intake_from_booth_sidecar(fakes: Fakes, sample_glb: Path) -> None:
    s = spec(sample_glb, BOOTH_FILE)
    assert s.background == "transparent"
    assert s.shadow_catcher is True
    assert s.dof_fstop == 2.8
    assert s.dof_focus_point == (0.01, -0.02, 0.03)
    assert s.camera is not None and s.camera.dof is None  # DoF lives in the spec's own fields


def test_intake_defaults(fakes: Fakes, sample_glb: Path) -> None:
    s = spec(sample_glb)
    # The default environment, studio_white, starts on the white background with the ground shadow.
    assert s.environment == "studio_white"
    assert s.background == "white" and s.dof_fstop is None and s.dof_focus_point is None
    assert s.shadow_catcher is True


def test_transparent_keeps_the_ground_shadow_by_default(fakes: Fakes, sample_glb: Path) -> None:
    # Old format (no groundShadow): a transparent file's shadowCatcher is the ground shadow.
    side = json.loads(json.dumps(BOOTH_FILE))
    del side["environment"]["groundShadow"]
    del side["environment"]["shadowCatcher"]
    assert spec(sample_glb, side).shadow_catcher is True
    side["environment"]["shadowCatcher"] = False
    assert spec(sample_glb, side).shadow_catcher is False  # the student turned it off
    # ... and is not the sweep catcher: switched to the sweep by flag, the preset decides.
    assert spec(sample_glb, side, background="sweep").shadow_catcher is None
    # An old sweep sidecar (studio_soft: shadowCatcher false) switched to transparent by flag: on,
    # as when a student picks Transparent in the booth.
    side["environment"]["background"] = "sweep"
    assert spec(sample_glb, side, background="transparent").shadow_catcher is True
    assert spec(sample_glb, side, background="transparent", ground_shadow=False).shadow_catcher is False


def test_ground_shadow_and_sweep_catcher_are_separate(fakes: Fakes, sample_glb: Path) -> None:
    # New format: job.json's shadowCatcher is groundShadow for a transparent job, else shadowCatcher.
    side = json.loads(json.dumps(BOOTH_FILE))
    side["environment"].update({"id": "workshop", "shadowCatcher": True, "groundShadow": False})
    assert spec(sample_glb, side).shadow_catcher is False
    assert spec(sample_glb, side, background="sweep").shadow_catcher is True
    assert spec(sample_glb, side, ground_shadow=True).shadow_catcher is True
    side["environment"]["background"] = "sweep"
    assert spec(sample_glb, side).shadow_catcher is True
    # The student's ground-shadow choice survives a flag switch to transparent.
    assert spec(sample_glb, side, background="transparent").shadow_catcher is False
    # --ground-shadow is transparent mode's toggle only; the sweep catcher stays the sidecar's.
    assert spec(sample_glb, side, ground_shadow=False).shadow_catcher is True


def test_flags_win(fakes: Fakes, sample_glb: Path) -> None:
    s = spec(sample_glb, BOOTH_FILE, background="sweep", fstop=8.0)
    assert s.background == "sweep"
    assert s.dof_fstop == 8.0
    assert s.dof_focus_point == (0.01, -0.02, 0.03)  # the student's clicked point stays
    off = spec(sample_glb, BOOTH_FILE, fstop=0.0)
    assert off.dof_fstop is None and off.dof_focus_point is None
    sample_glb.with_suffix(".renderbooth.json").unlink()
    plain = spec(sample_glb, None, fstop=4.0)  # no sidecar found
    assert plain.dof_fstop == 4.0 and plain.dof_focus_point is None  # model center


def test_bad_flags(fakes: Fakes, sample_glb: Path) -> None:
    with pytest.raises(ValueError, match="background"):
        spec(sample_glb, background="green")
    with pytest.raises(ValueError, match="fstop"):
        spec(sample_glb, fstop=-1.0)


def test_cli_flags(fakes: Fakes, sample_glb: Path) -> None:
    code, out = cli("add-glb", str(sample_glb), "--background", "transparent", "--fstop", "2.8")
    assert code == 0, out
    s = queue().get(1).spec
    assert (s.background, s.shadow_catcher, s.dof_fstop) == ("transparent", True, 2.8)
    code, out = cli("add-glb", str(sample_glb), "--background", "glass")
    assert code == 1 and "unknown background" in out


# -- job.json and provenance --------------------------------------------------------------------


def test_transparent_job_with_turntable(fakes: Fakes, sample_glb: Path) -> None:
    sample_glb.with_suffix(".renderbooth.json").write_text(json.dumps(BOOTH_FILE))
    code, out = cli("add-glb", str(sample_glb), "--turntable")
    assert code == 0, out
    code, out = cli("run", "--yes")
    assert code == 0, out
    assert "turntable renders on the sweep" in out
    bjob = json.loads((job_dir(1) / "scene" / "job.json").read_text())
    assert bjob["environment"]["background"] == "transparent"
    assert bjob["environment"]["shadowCatcher"] is True
    assert bjob["dof"] == {"fStop": 2.8, "focusPoint": [0.01, -0.02, 0.03]}
    assert bjob["turntable"]["background"] == "sweep"
    assert bjob["turntable"]["dof"] is False
    outbox = Path(queue().get(1).outbox or "")
    prov = json.loads((outbox / "provenance.json").read_text())
    assert prov["background"]["mode"] == "transparent"
    assert prov["background"]["groundShadow"] == "shadowCatcher"
    assert prov["background"]["turntable"] == "sweep"
    assert "MP4" in prov["background"]["note"]
    assert prov["depthOfField"]["fStop"] == 2.8
    assert prov["depthOfField"]["focus"] == "point"
    assert prov["depthOfField"]["turntable"] == "off"
    assert prov["turntable"]["background"] == "sweep"


def test_sweep_job_provenance(fakes: Fakes, sample_glb: Path) -> None:
    cli("add-glb", str(sample_glb), "--env", "studio_soft")
    code, out = cli("run", "--yes")
    assert code == 0, out
    bjob = json.loads((job_dir(1) / "scene" / "job.json").read_text())
    assert bjob["environment"]["background"] == "sweep" and bjob["dof"] is None
    prov = json.loads((Path(queue().get(1).outbox or "") / "provenance.json").read_text())
    assert prov["background"] == {"mode": "sweep", "groundShadow": None, "turntable": None}
    assert prov["depthOfField"] is None


def test_background_change_rerenders(fakes: Fakes, sample_glb: Path) -> None:
    from renderq.scene import spec_hash

    cli("add-glb", str(sample_glb))
    cli("run", "--yes")
    h1 = spec_hash(json.loads((job_dir(1) / "scene" / "job.json").read_text()))
    cli("add-glb", str(sample_glb), "--background", "transparent")
    cli("run", "--yes")
    h2 = spec_hash(json.loads((job_dir(2) / "scene" / "job.json").read_text()))
    assert h1 != h2


# -- contact sheet ----------------------------------------------------------------------------


def test_on_white_composites_alpha() -> None:
    im = Image.new("RGBA", (4, 1))
    im.putdata([(255, 0, 0, 255), (0, 0, 0, 0), (0, 0, 0, 128), (0, 0, 255, 64)])
    flat = on_white(im)
    assert flat.mode == "RGB"
    px = [flat.getpixel((x, 0)) for x in range(4)]
    assert px[0] == (255, 0, 0)  # opaque keeps its color
    assert px[1] == (255, 255, 255)  # see-through becomes white
    assert px[2] == (127, 127, 127)  # half shadow is mid gray
    assert px[3] == (191, 191, 255)
    assert on_white(Image.new("RGB", (1, 1), (1, 2, 3))).getpixel((0, 0)) == (1, 2, 3)


def test_contact_sheet_puts_transparent_stills_on_white(tmp_path: Path) -> None:
    still = tmp_path / "hero.png"
    rgba = Image.new("RGBA", (160, 90), (0, 0, 0, 0))
    rgba.paste((200, 30, 30, 255), (60, 30, 100, 60))
    rgba.save(still)
    sheet = contact_sheet([("Hero", still)], tmp_path / "sheet.png", student="S", date="2026-11-25", legend=[])
    sheet_path = sheet.path
    with Image.open(sheet_path) as sheet:
        assert sheet.mode == "RGB"
        # Cell top-left corner (PAD, header): the still's transparent corner, now white.
        assert sheet.getpixel((45, 145)) == (255, 255, 255)
        assert sheet.getpixel((1200, 140 + 650)) == (200, 30, 30)  # the model, scaled up
    with Image.open(still) as im:
        assert im.mode == "RGBA"  # the full PNG keeps its alpha


def test_default_fstop_matches_the_booth() -> None:
    """The queue's fallback f-stop is the booth's DEFAULT_DOF.fStop, so a sidecar without one renders
    the way the student saw it."""
    import re
    from pathlib import Path

    focus_ts = Path(__file__).resolve().parents[2] / "booth" / "src" / "framing" / "focus.ts"
    m = re.search(r"DEFAULT_DOF: DofState = \{[^}]*fStop: ([0-9.]+)", focus_ts.read_text(encoding="utf-8"))
    assert m is not None, "DEFAULT_DOF not found in booth/src/framing/focus.ts"
    assert float(m.group(1)) == DEFAULT_FSTOP
