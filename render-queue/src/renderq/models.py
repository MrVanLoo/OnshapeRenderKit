"""Job and sidecar models."""

from __future__ import annotations

import json
from enum import StrEnum
from pathlib import Path
from typing import Any

from pydantic import BaseModel, ConfigDict, Field

STAGES: tuple[str, ...] = ("fetch", "resolve", "scene", "render", "post", "deliver")


class JobStatus(StrEnum):
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


class MaterialOverride(BaseModel):
    """One part's material choice, as the booth saves it."""

    model_config = ConfigDict(extra="ignore")
    family: str
    tint: str | None = None
    level: str | None = None


class SidecarCamera(BaseModel):
    """Either a view preset id, or explicit angles that replace that preset's values."""

    model_config = ConfigDict(extra="ignore", populate_by_name=True)
    view: str | None = None
    azimuth_deg: float | None = Field(default=None, alias="azimuthDeg")
    elevation_deg: float | None = Field(default=None, alias="elevationDeg")
    focal_length_mm: float | None = Field(default=None, alias="focalLengthMm")
    margin: float | None = None


class SidecarBackdrop(BaseModel):
    model_config = ConfigDict(extra="ignore")
    enabled: bool | None = None
    rgb: tuple[int, int, int] | None = None


class SidecarEnvironment(BaseModel):
    model_config = ConfigDict(extra="ignore", populate_by_name=True)
    id: str | None = None
    rotation_deg: float | None = Field(default=None, alias="rotationDeg")
    backdrop: SidecarBackdrop | None = None
    shadow_catcher: bool | None = Field(default=None, alias="shadowCatcher")


class SidecarOutput(BaseModel):
    model_config = ConfigDict(extra="ignore")
    id: str | None = None
    quality: str | None = None


class Sidecar(BaseModel):
    """`.renderbooth.json`, as the booth will write it (Component B, step 7).

    Provisional: mirrors the plan's description (overrides keyed by part key, camera, environment,
    output). Unknown keys are ignored so the booth can add fields without breaking the queue.
    """

    model_config = ConfigDict(extra="ignore", populate_by_name=True)
    schema_version: int = Field(default=1, alias="schemaVersion")
    overrides: dict[str, MaterialOverride] = Field(default_factory=dict)
    camera: SidecarCamera | None = None
    environment: SidecarEnvironment | None = None
    output: SidecarOutput | None = None

    @classmethod
    def load(cls, path: Path) -> Sidecar:
        data: Any = json.loads(path.read_text(encoding="utf-8"))
        return cls.model_validate(data)


class JobSpec(BaseModel):
    """Everything a job needs, decided at intake. Stored as JSON in the queue."""

    model_config = ConfigDict(extra="forbid")
    source: str
    """Absolute path of the GLB (GLB road) or the Onshape link (link road)."""
    kind: str = "glb"
    student: str
    class_name: str = "unsorted"
    views: list[str]
    environment: str
    output: str
    quality: str
    turntable: bool = False
    overrides: dict[str, MaterialOverride] = Field(default_factory=dict)
    camera: SidecarCamera | None = None
    """Sidecar camera: applied to the first view (usually hero)."""
    env_rotation_deg: float | None = None
    backdrop_enabled: bool | None = None
    backdrop_rgb: tuple[int, int, int] | None = None
    shadow_catcher: bool | None = None
    sidecar: str | None = None
    # Test and power-user knobs; None means "use the presets".
    width: int | None = None
    height: int | None = None
    samples: int | None = None
    turntable_frames: int | None = None
    device: str | None = None
