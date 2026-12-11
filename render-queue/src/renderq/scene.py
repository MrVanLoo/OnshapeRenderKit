"""Scene stage: turn a JobSpec plus presets into the job.json that blender/render_job.py reads."""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from renderq.config import Config
from renderq.models import JobSpec, NamedViewAngles
from renderq.onshape.namedviews import named_view_ids
from renderq.presets import Presets, View, asset_cache_path, load_manifest

RUN_PRESETS = ("ci", "tiny")


def _view_dict(v: View) -> dict[str, Any]:
    return {
        "id": v.id,
        "label": v.label,
        "azimuthDeg": v.azimuth_deg,
        "elevationDeg": v.elevation_deg,
        "focalLengthMm": v.focal_length_mm,
        "margin": v.margin,
    }


def _named_view_dicts(named: list[NamedViewAngles], presets: Presets, taken: list[str]) -> list[dict[str, Any]]:
    """Onshape named views as view dicts: their angles, the default preset's lens and margin."""
    base = presets.view(presets.default_view)
    ids = named_view_ids([n.name for n in named], taken)
    return [
        {
            "id": vid,
            "label": n.name,
            "azimuthDeg": n.azimuth_deg,
            "elevationDeg": n.elevation_deg,
            "focalLengthMm": base.focal_length_mm,
            "margin": base.margin,
            "namedView": n.name,
        }
        for vid, n in zip(ids, named, strict=True)
    ]


def resolve_views(
    spec: JobSpec, presets: Presets, view_ids: list[str], named: list[NamedViewAngles] | None = None
) -> list[dict[str, Any]]:
    views = [_view_dict(presets.view(v)) for v in view_ids]
    cam = spec.camera
    if cam is not None and views:
        if cam.view is not None:
            views[0] = _view_dict(presets.view(cam.view))
        first = views[0]
        if cam.azimuth_deg is not None:
            first["azimuthDeg"] = cam.azimuth_deg
        if cam.elevation_deg is not None:
            first["elevationDeg"] = cam.elevation_deg
        if cam.focal_length_mm is not None:
            first["focalLengthMm"] = cam.focal_length_mm
        if cam.margin is not None:
            first["margin"] = cam.margin
    seen: set[str] = set()
    out = []
    for v in views:
        if v["id"] not in seen:
            seen.add(v["id"])
            out.append(v)
    # After the sidecar camera, which only ever changes a preset view.
    out += _named_view_dicts(named or [], presets, [v["id"] for v in out])
    return out


def lighting(spec: JobSpec, presets: Presets) -> tuple[float, dict[str, Any]]:
    """The environment light in stops (sidecar intensityEv, clamped) and the key light: the
    preset's, with the sidecar's fields on top, clamped to the booth's slider ranges.
    Matches resolveLighting() in booth/src/scene/lighting.ts (shared/presets/vectors/lighting.json)."""
    env = presets.environment(spec.environment)
    lim = presets.lighting
    ev = lim.intensity_ev.clamp(spec.env_intensity_ev if spec.env_intensity_ev is not None else 0.0)
    k, sk = env.key_light, spec.key_light
    enabled = sk.enabled if sk and sk.enabled is not None else k.enabled
    strength = sk.strength if sk and sk.strength is not None else k.strength
    azimuth = sk.azimuth_deg if sk and sk.azimuth_deg is not None else k.azimuth_deg
    elevation = sk.elevation_deg if sk and sk.elevation_deg is not None else k.elevation_deg
    key = {
        "enabled": enabled,
        "strength": lim.key_light.strength.clamp(strength),
        "azimuthDeg": azimuth % 360.0,
        "elevationDeg": lim.key_light.elevation_deg.clamp(elevation),
    }
    return ev, key


def hdri_path(config: Config, presets: Presets, env_id: str) -> Path | None:
    env = presets.environment(env_id)
    manifest = load_manifest(Path(config.shared_dir))
    asset = manifest.get(env.hdri)
    if asset is None or "queue" not in asset.variants:
        return None
    p = asset_cache_path(Path(config.assets_cache), asset)
    return p if p.exists() else None


def texture_ids(resolved: dict[str, Any]) -> list[str]:
    """Texture assets the resolved materials use, sorted."""
    specs = [*resolved["byColor"].values(), *resolved["parts"].values(), resolved["fallback"]]
    return sorted({str(s["texture"]) for s in specs if s.get("texture")})


def wood_textures(config: Config, resolved: dict[str, Any]) -> dict[str, Any]:
    """Per texture asset: the 2K zip (or null when not fetched) and the WOOD.md parameters.

    render_job.py extracts only the three maps from the zip, never the bundled .blend.
    """
    manifest = load_manifest(Path(config.shared_dir))
    out: dict[str, Any] = {}
    for tex_id in texture_ids(resolved):
        asset = manifest.get(tex_id)
        if asset is None or asset.kind != "texture" or "queue" not in asset.variants:
            continue
        zip_path = asset_cache_path(Path(config.assets_cache), asset)
        out[tex_id] = {
            "zip": str(zip_path) if zip_path.exists() else None,
            "maps": dict(asset.maps or {}),
            "grainAxis": asset.grain_axis,
            "physicalSizeCm": asset.physical_size_cm,
            "tint": asset.tint or "none",
        }
    return out


@dataclass(frozen=True)
class TinyPreset:
    """`--preset tiny`: every view and the turntable the job asks for, at a thumbnail size with a
    few samples and a short turntable. It proves the whole pipeline (views, contact sheet, MP4) in
    seconds instead of GPU minutes. The end-to-end tests run it on the synthetic RK stand-ins."""

    width: int = 128
    height: int = 72
    samples: int = 4
    denoise: bool = False
    turntable_frames: int = 8


TINY = TinyPreset()


@dataclass
class RenderPlan:
    """What a job renders under a run preset. The scene stage and the time estimate both use it,
    so the estimate always prices what Blender is asked to render."""

    view_ids: list[str]
    width: int
    height: int
    samples: int
    denoise: bool
    device: str | None
    """None means the job's own device (spec.device, else config.device)."""
    turntable: dict[str, Any] | None
    """Turntable settings (its camera view is filled in by build_blender_job), or None."""
    named_views: list[NamedViewAngles] = field(default_factory=list)
    """Onshape named views rendered after view_ids. The CI preset renders none."""

    @property
    def view_count(self) -> int:
        return len(self.view_ids) + len(self.named_views)


def render_plan(spec: JobSpec, presets: Presets, run_preset: str | None = None) -> RenderPlan:
    if run_preset is not None and run_preset not in RUN_PRESETS:
        raise ValueError(f"unknown run preset {run_preset!r}; choose from {', '.join(RUN_PRESETS)}")
    if run_preset == "ci":
        ci = presets.ci
        assert ci.ci is not None
        # The CI smoke render: hero only, no turntable.
        return RenderPlan(
            list(ci.ci.views), ci.width, ci.height, ci.ci.samples, ci.ci.denoise, ci.ci.device.lower(), None
        )
    output = presets.output(spec.output)
    plan = RenderPlan(
        view_ids=list(spec.views),
        width=spec.width or output.width,
        height=spec.height or output.height,
        samples=spec.samples or presets.quality_samples(spec.quality),
        denoise=True,
        device=None,
        turntable=None,
        named_views=list(spec.named_views),
    )
    if spec.turntable:
        tt = presets.turntable
        assert tt.turntable is not None
        plan.turntable = {
            "frames": spec.turntable_frames or tt.turntable.frames,
            "fps": tt.turntable.fps,
            "width": spec.width or tt.width,
            "height": spec.height or tt.height,
            "samples": spec.samples or tt.turntable.samples,
            "denoise": tt.turntable.denoise,
            "view": None,
            # An H.264 yuv420p MP4 has no alpha, and a spinning model drifts through a fixed
            # focal plane, so turntables use the sweep (or white, which has no alpha once laid
            # over white) and no depth of field.
            "background": "white" if spec.background == "white" else "sweep",
            "dof": False,
        }
    if run_preset == "tiny":
        plan.width, plan.height, plan.samples, plan.denoise = TINY.width, TINY.height, TINY.samples, TINY.denoise
        if plan.turntable is not None:
            plan.turntable.update(
                frames=min(plan.turntable["frames"], TINY.turntable_frames),
                width=TINY.width,
                height=TINY.height,
                samples=TINY.samples,
                denoise=TINY.denoise,
            )
    return plan


def build_blender_job(
    spec: JobSpec,
    presets: Presets,
    config: Config,
    job_dir: Path,
    glb_path: Path,
    resolved: dict[str, Any],
    run_preset: str | None = None,
) -> dict[str, Any]:
    plan = render_plan(spec, presets, run_preset)
    width, height, samples, denoise = plan.width, plan.height, plan.samples, plan.denoise
    device = plan.device or (spec.device or config.device).lower()
    view_ids = plan.view_ids
    turntable = plan.turntable

    views = resolve_views(spec, presets, view_ids, plan.named_views)
    if turntable is not None:
        turntable["view"] = views[0] if views else _view_dict(presets.view(presets.default_view))

    env = presets.environment(spec.environment)
    intensity_ev, key_light = lighting(spec, presets)
    hdri = hdri_path(config, presets, spec.environment)
    render_dir = job_dir / "render"
    return {
        "schemaVersion": 1,
        "glb": str(glb_path),
        "outputDir": str(render_dir),
        "runPreset": run_preset,
        "render": {
            "width": width,
            "height": height,
            "samples": samples,
            "denoise": denoise,
            "device": device,
        },
        "views": views,
        "turntable": turntable,
        # The student's up-axis override (sidecar model.upAxis): render_job turns the model first.
        "upAxis": spec.up_axis,
        "environment": {
            "id": env.id,
            "hdriPath": str(hdri) if hdri else None,
            "rotationDeg": spec.env_rotation_deg if spec.env_rotation_deg is not None else env.rotation_deg,
            "exposureEv": env.exposure_ev,
            # The student's environment light, in stops on top of exposureEv.
            "intensityEv": intensity_ev,
            "keyLight": key_light,
            "backdrop": {
                "enabled": spec.backdrop_enabled if spec.backdrop_enabled is not None else env.backdrop.enabled,
                "rgb": list(spec.backdrop_rgb or env.backdrop.rgb),
                "roughness": env.backdrop.roughness,
            },
            "shadowCatcher": spec.shadow_catcher if spec.shadow_catcher is not None else env.shadow_catcher,
            "background": spec.background,
            "shadowOpacity": env.shadow_opacity,
        },
        "dof": (
            None
            if spec.dof_fstop is None
            else {
                "fStop": spec.dof_fstop,
                "focusPoint": list(spec.dof_focus_point) if spec.dof_focus_point is not None else None,
            }
        ),
        "look": {
            "toneMapping": presets.look.tone_mapping,
            "agxLook": presets.look.agx_look,
            "exposureEv": presets.look.exposure_ev,
            "whiteBalanceK": presets.look.white_balance_k,
        },
        "materials": resolved,
        "textures": wood_textures(config, resolved),
        "textureDir": str(job_dir / "scene" / "textures"),
    }


def spec_hash(blender_job: dict[str, Any]) -> str:
    """Hash of everything that changes the pixels; a mismatch makes the render stage start over."""
    return hashlib.sha256(json.dumps(blender_job, sort_keys=True).encode()).hexdigest()[:16]
