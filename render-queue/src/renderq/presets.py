"""Pydantic models for shared/presets/*.json and shared/assets/manifest.json."""

from __future__ import annotations

import hashlib
import json
from pathlib import Path
from typing import Any

from pydantic import BaseModel, ConfigDict, Field


class _Model(BaseModel):
    model_config = ConfigDict(extra="ignore", populate_by_name=True)


class Backdrop(_Model):
    enabled: bool
    rgb: tuple[int, int, int]
    roughness: float


class KeyLight(_Model):
    """A sun (Blender) / directional light (booth) on top of the environment. `strength` is its
    irradiance in the renderers' units (Blender sun Strength, three.js light intensity). It shines
    from `azimuthDeg` relative to the camera (0 = from the camera, 90 = the camera's right) and
    `elevationDeg` above the floor (PRESETS.md, Lighting)."""

    enabled: bool
    strength: float
    azimuth_deg: float = Field(alias="azimuthDeg")
    elevation_deg: float = Field(alias="elevationDeg")


class Range(_Model):
    min: float
    max: float

    def clamp(self, v: float) -> float:
        return min(self.max, max(self.min, v))


class KeyLightLimits(_Model):
    strength: Range
    elevation_deg: Range = Field(alias="elevationDeg")


class LightingLimits(_Model):
    """The slider ranges the booth offers; the queue clamps sidecar values to them."""

    intensity_ev: Range = Field(alias="intensityEv")
    key_light: KeyLightLimits = Field(alias="keyLight")


class Environment(_Model):
    id: str
    label: str
    hdri: str
    rotation_deg: float = Field(alias="rotationDeg")
    exposure_ev: float = Field(alias="exposureEv")
    key_light: KeyLight = Field(alias="keyLight")
    background: str = "sweep"
    """The background a new setup starts with: sweep, transparent or white."""
    shadow_opacity: float = Field(default=1.0, alias="shadowOpacity")
    """White background: how dark the ground shadow is laid over white (0 to 1)."""
    backdrop: Backdrop
    shadow_catcher: bool = Field(alias="shadowCatcher")


class View(_Model):
    id: str
    label: str
    azimuth_deg: float = Field(alias="azimuthDeg")
    elevation_deg: float = Field(alias="elevationDeg")
    focal_length_mm: float = Field(alias="focalLengthMm")
    margin: float


class TurntableSettings(_Model):
    frames: int
    fps: int
    samples: int
    denoise: bool


class CiSettings(_Model):
    views: list[str]
    device: str
    samples: int
    denoise: bool


class Output(_Model):
    id: str
    label: str
    width: int
    height: int
    consumers: list[str]
    turntable: TurntableSettings | None = None
    ci: CiSettings | None = None


class Quality(_Model):
    id: str
    label: str
    samples: int


class Look(_Model):
    tone_mapping: str = Field(alias="toneMapping")
    agx_look: str = Field(alias="agxLook")
    exposure_ev: float = Field(alias="exposureEv")
    white_balance_k: float = Field(alias="whiteBalanceK")


class Presets(_Model):
    environments: dict[str, Environment]
    default_environment: str
    lighting: LightingLimits
    views: dict[str, View]
    default_view: str
    outputs: dict[str, Output]
    default_output: str
    quality: dict[str, Quality]
    look: Look
    files_sha256: dict[str, str] = Field(default_factory=dict)

    def environment(self, env_id: str) -> Environment:
        return _get(self.environments, env_id, "environment")

    def view(self, view_id: str) -> View:
        return _get(self.views, view_id, "view")

    def output(self, output_id: str) -> Output:
        return _get(self.outputs, output_id, "output")

    def quality_samples(self, quality_id: str) -> int:
        return _get(self.quality, quality_id, "quality").samples

    @property
    def turntable(self) -> Output:
        return self.output("turntable")

    @property
    def ci(self) -> Output:
        return self.output("ci")


def _get[T](table: dict[str, T], key: str, kind: str) -> T:
    try:
        return table[key]
    except KeyError:
        raise ValueError(f"unknown {kind} {key!r}; choose from {', '.join(sorted(table))}") from None


def _read(path: Path) -> tuple[dict[str, Any], str]:
    raw = path.read_bytes()
    data: dict[str, Any] = json.loads(raw)
    return data, hashlib.sha256(raw).hexdigest()


def load_presets(shared_dir: Path) -> Presets:
    d = shared_dir / "presets"
    envs, h_env = _read(d / "environments.json")
    views, h_views = _read(d / "views.json")
    outs, h_outs = _read(d / "outputs.json")
    look, h_look = _read(d / "look.json")
    return Presets(
        environments={e["id"]: Environment.model_validate(e) for e in envs["environments"]},
        default_environment=envs["default"],
        lighting=LightingLimits.model_validate(envs["lighting"]),
        views={v["id"]: View.model_validate(v) for v in views["views"]},
        default_view=views["default"],
        outputs={o["id"]: Output.model_validate(o) for o in outs["outputs"]},
        default_output=outs["default"],
        quality={q["id"]: Quality.model_validate(q) for q in outs["quality"]},
        look=Look.model_validate(look),
        files_sha256={
            "environments.json": h_env,
            "views.json": h_views,
            "outputs.json": h_outs,
            "look.json": h_look,
        },
    )


class AssetVariant(_Model):
    url: str | None = None
    format: str
    sha256: str | None = None
    bytes: int | None = None


class Asset(_Model):
    id: str
    kind: str
    label: str
    license: str
    variants: dict[str, AssetVariant]
    # Texture assets only (shared/materials/WOOD.md).
    maps: dict[str, str] | None = None
    grain_axis: str | None = Field(default=None, alias="grainAxis")
    physical_size_cm: float | None = Field(default=None, alias="physicalSizeCm")
    tint: str | None = None


def load_manifest(shared_dir: Path) -> dict[str, Asset]:
    data, _ = _read(shared_dir / "assets" / "manifest.json")
    return {a["id"]: Asset.model_validate(a) for a in data["assets"]}


def asset_cache_path(cache_root: Path, asset: Asset, consumer: str = "queue") -> Path:
    """Mirror of fetch_assets.cache_path: assets-cache/<consumer>/<id>.<format>."""
    return cache_root / consumer / f"{asset.id}.{asset.variants[consumer].format}"
