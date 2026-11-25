"""Scene stage: turn a JobSpec plus presets into the job.json that blender/render_job.py reads."""

from __future__ import annotations

import hashlib
import json
from pathlib import Path
from typing import Any

from renderq.config import Config
from renderq.models import JobSpec
from renderq.presets import Presets, View, asset_cache_path, load_manifest

RUN_PRESETS = ("ci",)


def _view_dict(v: View) -> dict[str, Any]:
    return {
        "id": v.id,
        "label": v.label,
        "azimuthDeg": v.azimuth_deg,
        "elevationDeg": v.elevation_deg,
        "focalLengthMm": v.focal_length_mm,
        "margin": v.margin,
    }


def resolve_views(spec: JobSpec, presets: Presets, view_ids: list[str]) -> list[dict[str, Any]]:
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
    return out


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


def build_blender_job(
    spec: JobSpec,
    presets: Presets,
    config: Config,
    job_dir: Path,
    glb_path: Path,
    resolved: dict[str, Any],
    run_preset: str | None = None,
) -> dict[str, Any]:
    if run_preset is not None and run_preset not in RUN_PRESETS:
        raise ValueError(f"unknown run preset {run_preset!r}; choose from {', '.join(RUN_PRESETS)}")
    output = presets.output(spec.output)
    width = spec.width or output.width
    height = spec.height or output.height
    samples = spec.samples or presets.quality_samples(spec.quality)
    denoise = True
    device = (spec.device or config.device).lower()
    view_ids = list(spec.views)
    turntable: dict[str, Any] | None = None

    if run_preset == "ci":
        ci = presets.ci
        assert ci.ci is not None
        view_ids = list(ci.ci.views)
        width, height = ci.width, ci.height
        samples, denoise, device = ci.ci.samples, ci.ci.denoise, ci.ci.device.lower()
    elif spec.turntable:
        tt = presets.turntable
        assert tt.turntable is not None
        turntable = {
            "frames": spec.turntable_frames or tt.turntable.frames,
            "fps": tt.turntable.fps,
            "width": spec.width or tt.width,
            "height": spec.height or tt.height,
            "samples": spec.samples or tt.turntable.samples,
            "denoise": tt.turntable.denoise,
            "view": None,
            # An H.264 yuv420p MP4 has no alpha, and a spinning model drifts through a fixed
            # focal plane, so turntables always use the sweep and no depth of field.
            "background": "sweep",
            "dof": False,
        }

    views = resolve_views(spec, presets, view_ids)
    if turntable is not None:
        turntable["view"] = views[0] if views else _view_dict(presets.view(presets.default_view))

    env = presets.environment(spec.environment)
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
        "environment": {
            "id": env.id,
            "hdriPath": str(hdri) if hdri else None,
            "rotationDeg": spec.env_rotation_deg if spec.env_rotation_deg is not None else env.rotation_deg,
            "exposureEv": env.exposure_ev,
            "backdrop": {
                "enabled": spec.backdrop_enabled if spec.backdrop_enabled is not None else env.backdrop.enabled,
                "rgb": list(spec.backdrop_rgb or env.backdrop.rgb),
                "roughness": env.backdrop.roughness,
            },
            "shadowCatcher": spec.shadow_catcher if spec.shadow_catcher is not None else env.shadow_catcher,
            "background": spec.background,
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
