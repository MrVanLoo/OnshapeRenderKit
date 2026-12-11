"""Standard-library job building for the student Blender road (spike S11).

Blender's Python has no pydantic, so the queue's job building (renderq.models.Sidecar,
renderq.cli.spec_for_glb, renderq.presets, renderq.scene.build_blender_job) can't run here. This
module is a small port of exactly those steps for a GLB plus its .renderbooth.json, with the
student's panel choices standing in for the queue's command-line flags. It writes the same
job.json for the same inputs: student-blender/tests/test_job_parity.py checks that against
renderq.scene.build_blender_job, so a change to the queue's job format fails CI until this port
follows it.

Not ported: turntables, the CI and tiny run presets, and the link road. Material resolving and
setup-file pairing are not ported either: they are the queue's own stdlib modules
(renderq/shading.py, renderq/resolver.py, renderq/pairing.py), vendored at build time.
"""

from __future__ import annotations

import json
import math
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

BACKGROUNDS = ("sweep", "transparent", "white")
CLEAR_BACKGROUNDS = ("transparent", "white")
DEFAULT_FSTOP = 2.8  # renderq.models.DEFAULT_FSTOP, the booth's DEFAULT_DOF.fStop
DEFAULT_QUALITY = "good"  # renderq.cli.spec_for_glb's fallback
UP_AXES = ("auto", "+Y", "+Z", "-Y", "-Z", "+X", "-X")  # renderq.models.UP_AXES


class SetupError(ValueError):
    """A setup file or a choice the job can't use. The message is shown to the student."""


# -- presets (shared/presets/*.json) -----------------------------------------------------------


@dataclass
class Presets:
    environments: dict[str, dict[str, Any]]
    default_environment: str
    lighting: dict[str, Any]
    views: dict[str, dict[str, Any]]
    default_view: str
    outputs: dict[str, dict[str, Any]]
    default_output: str
    quality: dict[str, dict[str, Any]]
    look: dict[str, Any]

    @classmethod
    def load(cls, presets_dir: Path) -> Presets:
        def read(name: str) -> dict[str, Any]:
            data: dict[str, Any] = json.loads((presets_dir / name).read_text(encoding="utf-8"))
            return data

        envs, views, outs = read("environments.json"), read("views.json"), read("outputs.json")
        return cls(
            environments={e["id"]: e for e in envs["environments"]},
            default_environment=envs["default"],
            lighting=envs["lighting"],
            views={v["id"]: v for v in views["views"]},
            default_view=views["default"],
            outputs={o["id"]: o for o in outs["outputs"]},
            default_output=outs["default"],
            quality={q["id"]: q for q in outs["quality"]},
            look=read("look.json"),
        )

    def _get(self, table: dict[str, dict[str, Any]], key: str, kind: str) -> dict[str, Any]:
        try:
            return table[key]
        except KeyError:
            raise SetupError(f"unknown {kind} {key!r}; choose from {', '.join(sorted(table))}") from None

    def view(self, view_id: str) -> dict[str, Any]:
        return self._get(self.views, view_id, "view")

    def environment(self, env_id: str) -> dict[str, Any]:
        return self._get(self.environments, env_id, "environment")

    def output(self, output_id: str) -> dict[str, Any]:
        return self._get(self.outputs, output_id, "output")

    def quality_samples(self, quality_id: str) -> int:
        return int(self._get(self.quality, quality_id, "quality")["samples"])

    def still_outputs(self) -> list[dict[str, Any]]:
        """Outputs a student can pick: the queue's still outputs (not the turntable or CI)."""
        return [o for o in self.outputs.values() if _is_still_output(o)]

    def standard_views(self) -> list[str]:
        """The standard set: every view in views.json, in file order (S11)."""
        return list(self.views)


def _is_still_output(o: dict[str, Any]) -> bool:
    return "queue" in o.get("consumers", []) and not o.get("turntable") and not o.get("ci")


# -- assets (shared/assets/manifest.json) ------------------------------------------------------


@dataclass
class AssetStore:
    """Mirror of fetch_assets.cache_path: <root>/<consumer>/<id>.<format>. The queue reads the
    "queue" variants from assets-cache/; the student package ships the "booth" variants."""

    root: Path
    consumer: str
    manifest: dict[str, dict[str, Any]]

    @classmethod
    def load(cls, root: Path, consumer: str, manifest_path: Path) -> AssetStore:
        data = json.loads(manifest_path.read_text(encoding="utf-8"))
        return cls(root, consumer, {a["id"]: a for a in data["assets"]})

    def path(self, asset_id: str, kind: str | None = None) -> Path | None:
        """Where the asset would be, or None when the manifest has no such asset for this consumer."""
        asset = self.manifest.get(asset_id)
        if asset is None or self.consumer not in asset["variants"]:
            return None
        if kind is not None and asset["kind"] != kind:
            return None
        return self.root / self.consumer / f"{asset['id']}.{asset['variants'][self.consumer]['format']}"


# -- the setup file (.renderbooth.json), read the way renderq.models.Sidecar reads it ---------


@dataclass(frozen=True)
class Override:
    """One part's material, as renderq.models.MaterialOverride (what renderq.shading expects)."""

    family: str
    tint: str | None = None
    level: str | None = None


@dataclass
class Camera:
    view: str | None = None
    azimuth_deg: float | None = None
    elevation_deg: float | None = None
    focal_length_mm: float | None = None
    margin: float | None = None


@dataclass
class Setup:
    """The parts of a setup file the job uses. Empty when there is no setup file."""

    overrides: dict[str, Override] = field(default_factory=dict)
    camera: Camera | None = None
    env_id: str | None = None
    env_rotation_deg: float | None = None
    env_intensity_ev: float | None = None
    """environment.intensityEv: the environment light in stops. None = 0."""
    key_light: dict[str, Any] = field(default_factory=dict)
    """environment.keyLight's valid fields; missing ones take the preset's."""
    backdrop_enabled: bool | None = None
    backdrop_rgb: tuple[int, int, int] | None = None
    sweep_shadow_catcher: bool | None = None
    ground_shadow: bool = True
    background: str | None = None
    """environment.background; None takes the environment preset's (renderq's add-glb)."""
    dof_fstop: float | None = None
    dof_focus_point: tuple[float, float, float] | None = None
    output_id: str | None = None
    quality: str | None = None
    up_axis: str = "auto"
    """model.upAxis (setup schema version 2): which GLB axis points up."""


def _is_num(v: Any) -> bool:
    return isinstance(v, int | float) and not isinstance(v, bool) and math.isfinite(v)


def _opt_float(v: Any, where: str) -> float | None:
    if v is None:
        return None
    if not _is_num(v):
        raise SetupError(f"{where} should be a number, got {v!r}")
    return float(v)


def _opt_str(v: Any, where: str) -> str | None:
    if v is None or isinstance(v, str):
        return v
    raise SetupError(f"{where} should be text, got {v!r}")


def _opt_bool(v: Any, where: str) -> bool | None:
    if v is None or isinstance(v, bool):
        return v
    raise SetupError(f"{where} should be true or false, got {v!r}")


def _obj(v: Any, where: str) -> dict[str, Any] | None:
    if v is None:
        return None
    if not isinstance(v, dict):
        raise SetupError(f"{where} should be an object")
    return v


def read_setup(data: Any) -> Setup:
    """Read a parsed .renderbooth.json like renderq.models.Sidecar plus renderq.cli.spec_for_glb
    (with no command-line flags). Unknown keys are ignored; wrong types raise SetupError."""
    if data is None:
        return Setup()
    if not isinstance(data, dict):
        raise SetupError("the setup file is not a Render Booth setup (expected a JSON object)")
    setup = Setup()

    for key, ov in (_obj(data.get("overrides"), "overrides") or {}).items():
        if not isinstance(ov, dict) or not isinstance(ov.get("family"), str):
            raise SetupError(f"the material for part {key!r} has no family")
        setup.overrides[key] = Override(
            ov["family"],
            _opt_str(ov.get("tint"), f"part {key!r} tint"),
            _opt_str(ov.get("level"), f"part {key!r} level"),
        )

    cam = _obj(data.get("camera"), "camera")
    dof: dict[str, Any] | None = None
    if cam is not None:
        setup.camera = Camera(
            view=_opt_str(cam.get("view"), "camera view"),
            azimuth_deg=_opt_float(cam.get("azimuthDeg"), "camera azimuthDeg"),
            elevation_deg=_opt_float(cam.get("elevationDeg"), "camera elevationDeg"),
            focal_length_mm=_opt_float(cam.get("focalLengthMm"), "camera focalLengthMm"),
            margin=_opt_float(cam.get("margin"), "camera margin"),
        )
        dof = _obj(cam.get("dof"), "camera dof")
    if dof is not None and dof.get("enabled") is True:
        # SidecarDof: a bad f-stop falls back to f/2.8; a malformed focus point means the center.
        f_stop: Any = dof.get("fStop")
        setup.dof_fstop = float(f_stop) if _is_num(f_stop) and f_stop > 0 else DEFAULT_FSTOP
        fp = dof.get("focusPoint")
        if isinstance(fp, list | tuple) and len(fp) == 3 and all(_is_num(c) for c in fp):
            setup.dof_focus_point = (float(fp[0]), float(fp[1]), float(fp[2]))

    env = _obj(data.get("environment"), "environment")
    if env is not None:
        setup.env_id = _opt_str(env.get("id"), "environment id")
        setup.env_rotation_deg = _opt_float(env.get("rotationDeg"), "environment rotationDeg")
        # Like renderq's SidecarEnvironment: a lighting value of the wrong type is ignored.
        ev = env.get("intensityEv")
        setup.env_intensity_ev = float(ev) if _is_num(ev) else None
        key = env.get("keyLight") if isinstance(env.get("keyLight"), dict) else {}
        setup.key_light = {k: key[k] for k in ("strength", "azimuthDeg", "elevationDeg") if _is_num(key.get(k))}
        if isinstance(key.get("enabled"), bool):
            setup.key_light["enabled"] = key["enabled"]
        backdrop = _obj(env.get("backdrop"), "environment backdrop")
        if backdrop is not None:
            setup.backdrop_enabled = _opt_bool(backdrop.get("enabled"), "backdrop enabled")
            rgb = backdrop.get("rgb")
            if rgb is not None:
                if not (isinstance(rgb, list) and len(rgb) == 3 and all(isinstance(c, int) for c in rgb)):
                    raise SetupError(f"backdrop rgb should be three whole numbers, got {rgb!r}")
                setup.backdrop_rgb = (rgb[0], rgb[1], rgb[2])
        shadow_catcher = _opt_bool(env.get("shadowCatcher"), "environment shadowCatcher")
        ground = env.get("groundShadow") if isinstance(env.get("groundShadow"), bool) else None
        background = env.get("background") if env.get("background") in BACKGROUNDS else None
        setup.background = background
        # SidecarEnvironment.keep_ground_shadow / sweep_shadow_catcher: an older file saved
        # transparent (no groundShadow) used shadowCatcher as the ground shadow.
        legacy_transparent = ground is None and background == "transparent"
        if ground is not None:
            setup.ground_shadow = ground
        elif legacy_transparent and shadow_catcher is not None:
            setup.ground_shadow = shadow_catcher
        setup.sweep_shadow_catcher = None if legacy_transparent else shadow_catcher

    out = _obj(data.get("output"), "output")
    if out is not None:
        setup.output_id = _opt_str(out.get("id"), "output id")
        setup.quality = _opt_str(out.get("quality"), "output quality")

    # renderq.models.Sidecar.up_axis: lenient like the booth, anything unknown (or a version 1
    # file without `model`) is "auto".
    model = data.get("model")
    up = model.get("upAxis") if isinstance(model, dict) else None
    setup.up_axis = up if isinstance(up, str) and up in UP_AXES else "auto"
    return setup


def load_setup(path: Path | None) -> Setup:
    if path is None:
        return Setup()
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError) as e:
        raise SetupError(f"couldn't read the setup file {path.name}: {e}") from e
    try:
        return read_setup(data)
    except SetupError as e:
        raise SetupError(f"setup file {path.name}: {e}") from e


# -- choices and the job ----------------------------------------------------------------------


@dataclass
class Choices:
    """What the student picks in the panel. None means the setup file's value, then the presets'
    (the queue's "flags beat the sidecar, and the sidecar beats the presets")."""

    views: list[str] | None = None
    output: str | None = None
    quality: str | None = None
    width: int | None = None
    height: int | None = None
    """Test renders only (the queue's JobSpec.width/height knobs)."""
    device: str = "auto"


@dataclass
class Plan:
    """The settled job settings (the queue's JobSpec, GLB road, stills only)."""

    views: list[str]
    environment: str
    output: str
    quality: str
    setup: Setup
    width: int | None
    height: int | None
    device: str
    background: str = "sweep"
    """The setup's background, else the environment preset's."""

    @property
    def shadow_catcher(self) -> bool | None:
        # job.json keeps one key: the ground shadow when transparent or white, else the sweep catcher.
        if self.background in CLEAR_BACKGROUNDS:
            return self.setup.ground_shadow
        return self.setup.sweep_shadow_catcher


def plan_job(setup: Setup, presets: Presets, choices: Choices) -> Plan:
    plan = Plan(
        views=list(choices.views) if choices.views else presets.standard_views(),
        environment=setup.env_id or presets.default_environment,
        output=choices.output or setup.output_id or presets.default_output,
        quality=choices.quality or setup.quality or DEFAULT_QUALITY,
        setup=setup,
        width=choices.width,
        height=choices.height,
        device=choices.device,
    )
    # renderq.cli.validate_spec
    for v in plan.views:
        presets.view(v)
    if setup.camera and setup.camera.view:
        presets.view(setup.camera.view)
    env = presets.environment(plan.environment)
    plan.background = setup.background or str(env.get("background", "sweep"))
    if not _is_still_output(presets.output(plan.output)):
        raise SetupError(f"output {plan.output!r} is not a still output")
    presets.quality_samples(plan.quality)
    return plan


def _view_dict(v: dict[str, Any]) -> dict[str, Any]:
    return {
        "id": v["id"],
        "label": v["label"],
        "azimuthDeg": float(v["azimuthDeg"]),
        "elevationDeg": float(v["elevationDeg"]),
        "focalLengthMm": float(v["focalLengthMm"]),
        "margin": float(v["margin"]),
    }


def resolve_views(plan: Plan, presets: Presets) -> list[dict[str, Any]]:
    """renderq.scene.resolve_views: the booth camera replaces the first view's angles."""
    views = [_view_dict(presets.view(v)) for v in plan.views]
    cam = plan.setup.camera
    if cam is not None and views:
        if cam.view is not None:
            views[0] = _view_dict(presets.view(cam.view))
        first = views[0]
        for key, value in (
            ("azimuthDeg", cam.azimuth_deg),
            ("elevationDeg", cam.elevation_deg),
            ("focalLengthMm", cam.focal_length_mm),
            ("margin", cam.margin),
        ):
            if value is not None:
                first[key] = value
    seen: set[str] = set()
    out = []
    for v in views:
        if v["id"] not in seen:
            seen.add(v["id"])
            out.append(v)
    return out


def texture_ids(resolved: dict[str, Any]) -> list[str]:
    specs = [*resolved["byColor"].values(), *resolved["parts"].values(), resolved["fallback"]]
    return sorted({str(s["texture"]) for s in specs if s.get("texture")})


def wood_textures(assets: AssetStore, resolved: dict[str, Any]) -> dict[str, Any]:
    """renderq.scene.wood_textures, from this store's variant."""
    out: dict[str, Any] = {}
    for tex_id in texture_ids(resolved):
        zip_path = assets.path(tex_id, kind="texture")
        if zip_path is None:
            continue
        asset = assets.manifest[tex_id]
        size = asset.get("physicalSizeCm")
        out[tex_id] = {
            "zip": str(zip_path) if zip_path.exists() else None,
            "maps": dict(asset.get("maps") or {}),
            "grainAxis": asset.get("grainAxis"),
            "physicalSizeCm": float(size) if size is not None else None,
            "tint": asset.get("tint") or "none",
        }
    return out


def lighting(setup: Setup, presets: Presets, env: dict[str, Any]) -> tuple[float, dict[str, Any]]:
    """renderq.scene.lighting without pydantic: the environment light in stops and the key light,
    clamped to the booth's slider ranges."""
    lim = presets.lighting

    def clamp(r: dict[str, Any], v: float) -> float:
        return min(float(r["max"]), max(float(r["min"]), float(v)))

    k = {**env["keyLight"], **setup.key_light}
    key = {
        "enabled": bool(k["enabled"]),
        "strength": clamp(lim["keyLight"]["strength"], k["strength"]),
        "azimuthDeg": float(k["azimuthDeg"]) % 360.0,
        "elevationDeg": clamp(lim["keyLight"]["elevationDeg"], k["elevationDeg"]),
    }
    ev = clamp(lim["intensityEv"], setup.env_intensity_ev if setup.env_intensity_ev is not None else 0.0)
    return ev, key


def build_job(
    plan: Plan,
    presets: Presets,
    assets: AssetStore,
    *,
    glb_path: Path,
    output_dir: Path,
    texture_dir: Path,
    resolved: dict[str, Any],
) -> dict[str, Any]:
    """The job.json render_job.py reads (renderq.scene.build_blender_job with no run preset)."""
    output = presets.output(plan.output)
    env = presets.environment(plan.environment)
    hdri = assets.path(env["hdri"])
    hdri = hdri if hdri is not None and hdri.exists() else None
    setup = plan.setup
    look = presets.look
    intensity_ev, key_light = lighting(setup, presets, env)
    return {
        "schemaVersion": 1,
        "glb": str(glb_path),
        "outputDir": str(output_dir),
        "runPreset": None,
        "render": {
            "width": int(plan.width or output["width"]),
            "height": int(plan.height or output["height"]),
            "samples": presets.quality_samples(plan.quality),
            "denoise": True,
            "device": plan.device.lower(),
        },
        "views": resolve_views(plan, presets),
        "turntable": None,
        "upAxis": setup.up_axis,
        "environment": {
            "id": env["id"],
            "hdriPath": str(hdri) if hdri else None,
            "rotationDeg": float(setup.env_rotation_deg if setup.env_rotation_deg is not None else env["rotationDeg"]),
            "exposureEv": float(env["exposureEv"]),
            "intensityEv": intensity_ev,
            "keyLight": key_light,
            "backdrop": {
                "enabled": setup.backdrop_enabled if setup.backdrop_enabled is not None else env["backdrop"]["enabled"],
                "rgb": [int(c) for c in (setup.backdrop_rgb or env["backdrop"]["rgb"])],
                "roughness": float(env["backdrop"]["roughness"]),
            },
            "shadowCatcher": plan.shadow_catcher if plan.shadow_catcher is not None else env["shadowCatcher"],
            "background": plan.background,
            "shadowOpacity": float(env.get("shadowOpacity", 1.0)),
        },
        "dof": (
            None
            if setup.dof_fstop is None
            else {
                "fStop": setup.dof_fstop,
                "focusPoint": list(setup.dof_focus_point) if setup.dof_focus_point is not None else None,
            }
        ),
        "look": {
            "toneMapping": str(look["toneMapping"]),
            "agxLook": str(look["agxLook"]),
            "exposureEv": float(look["exposureEv"]),
            "whiteBalanceK": float(look["whiteBalanceK"]),
        },
        "materials": resolved,
        "textures": wood_textures(assets, resolved),
        "textureDir": str(texture_dir),
    }
