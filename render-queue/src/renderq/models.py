"""Job and sidecar models."""

from __future__ import annotations

import json
import math
from enum import StrEnum
from pathlib import Path
from typing import Any, Literal, cast

from pydantic import BaseModel, ConfigDict, Field, field_validator

STAGES: tuple[str, ...] = ("fetch", "resolve", "scene", "render", "post", "deliver")


class JobStatus(StrEnum):
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"
    NEEDS_FETCH = "needs fetch (Phase 5b)"
    """A queued Onshape link. `run` skips it until the Phase 5b fetch exists."""


class MaterialOverride(BaseModel):
    """One part's material choice, as the booth saves it."""

    model_config = ConfigDict(extra="ignore")
    family: str
    tint: str | None = None
    level: str | None = None


Background = Literal["sweep", "transparent", "white"]
"""sweep: the sweep or the HDRI behind the model. transparent: an RGBA PNG, optionally with the
ground shadow. white: rendered like transparent, then laid over white with the ground shadow at
the environment's `shadowOpacity` (like Onshape's white background; ADR 0009)."""
BACKGROUNDS: tuple[str, ...] = ("sweep", "transparent", "white")
CLEAR_BACKGROUNDS: tuple[str, ...] = ("transparent", "white")
"""Backgrounds rendered with a transparent film, where `shadowCatcher` means the ground shadow."""

UpAxis = Literal["auto", "+Y", "+Z", "-Y", "-Z", "+X", "-X"]
UP_AXES: tuple[str, ...] = ("auto", "+Y", "+Z", "-Y", "-Z", "+X", "-X")
"""The student's up-axis override: which GLB axis points up ("auto" = Z up, or Y up when the model's
box shows Onshape's "Y axis up" export; ADR 0004, ADR 0008). blender/render_job.py turns the model
with UP_MATRICES; shared/glb/vectors/up_axis.json."""


def read_up_axis(v: Any) -> UpAxis:
    """Lenient, like the booth's parse(): anything unknown is "auto"."""
    return cast("UpAxis", v) if isinstance(v, str) and v in UP_AXES else "auto"


class SidecarModel(BaseModel):
    """`model` (schema version 2): how the booth places the GLB. Absent in version 1 files."""

    model_config = ConfigDict(extra="ignore", populate_by_name=True)
    up_axis: UpAxis = Field(default="auto", alias="upAxis")

    @field_validator("up_axis", mode="before")
    @classmethod
    def _up_axis(cls, v: Any) -> UpAxis:
        return read_up_axis(v)


DEFAULT_FSTOP = 2.8
"""The booth's DEFAULT_DOF.fStop (booth/src/framing/focus.ts)."""


class SidecarDof(BaseModel):
    """`camera.dof` as the booth writes it (booth/src/framing/focus.ts, DofState).

    Read as leniently as the booth's own parseDof: a bad f-stop falls back to f/2.8, a malformed
    focus point means the model center, and only `"enabled": true` turns depth of field on.
    """

    model_config = ConfigDict(extra="ignore", populate_by_name=True)
    enabled: bool = False
    f_stop: float = Field(default=DEFAULT_FSTOP, alias="fStop")
    focus_distance_m: float | None = Field(default=None, alias="focusDistanceM")
    """The booth's straight-line camera-to-focus distance for its own camera. Informational only:
    the queue refocuses every view on `focus_point` (or the model center)."""
    focus_point: tuple[float, float, float] | None = Field(default=None, alias="focusPoint")
    """Clicked point in the presets frame (Z up, meters, model normalized); None = model center."""

    @field_validator("enabled", mode="before")
    @classmethod
    def _enabled(cls, v: Any) -> bool:
        return v is True

    @field_validator("f_stop", mode="before")
    @classmethod
    def _f_stop(cls, v: Any) -> float:
        ok = isinstance(v, int | float) and not isinstance(v, bool) and math.isfinite(v) and v > 0
        return float(v) if ok else DEFAULT_FSTOP

    @field_validator("focus_distance_m", mode="before")
    @classmethod
    def _focus_distance(cls, v: Any) -> float | None:
        ok = isinstance(v, int | float) and not isinstance(v, bool) and math.isfinite(v) and v > 0
        return float(v) if ok else None

    @field_validator("focus_point", mode="before")
    @classmethod
    def _focus_point(cls, v: Any) -> tuple[float, float, float] | None:
        if not isinstance(v, list | tuple) or len(v) != 3:
            return None
        if not all(isinstance(c, int | float) and not isinstance(c, bool) and math.isfinite(c) for c in v):
            return None
        return (float(v[0]), float(v[1]), float(v[2]))


class SidecarCamera(BaseModel):
    """Either a view preset id, or explicit angles that replace that preset's values."""

    model_config = ConfigDict(extra="ignore", populate_by_name=True)
    view: str | None = None
    azimuth_deg: float | None = Field(default=None, alias="azimuthDeg")
    elevation_deg: float | None = Field(default=None, alias="elevationDeg")
    focal_length_mm: float | None = Field(default=None, alias="focalLengthMm")
    margin: float | None = None
    dof: SidecarDof | None = None


class SidecarBackdrop(BaseModel):
    model_config = ConfigDict(extra="ignore")
    enabled: bool | None = None
    rgb: tuple[int, int, int] | None = None


class SidecarKeyLight(BaseModel):
    """`environment.keyLight`. Missing fields take the environment preset's values."""

    model_config = ConfigDict(extra="ignore", populate_by_name=True)
    enabled: bool | None = None
    strength: float | None = None
    azimuth_deg: float | None = Field(default=None, alias="azimuthDeg")
    elevation_deg: float | None = Field(default=None, alias="elevationDeg")

    @field_validator("strength", "azimuth_deg", "elevation_deg", mode="before")
    @classmethod
    def _finite(cls, v: Any) -> float | None:
        return float(v) if isinstance(v, (int, float)) and not isinstance(v, bool) and math.isfinite(v) else None

    @field_validator("enabled", mode="before")
    @classmethod
    def _bool(cls, v: Any) -> bool | None:
        return v if isinstance(v, bool) else None


class SidecarEnvironment(BaseModel):
    model_config = ConfigDict(extra="ignore", populate_by_name=True)
    id: str | None = None
    rotation_deg: float | None = Field(default=None, alias="rotationDeg")
    intensity_ev: float | None = Field(default=None, alias="intensityEv")
    """Environment light in stops on top of the preset's exposure. Absent in older files: 0."""
    key_light: SidecarKeyLight | None = Field(default=None, alias="keyLight")
    """Absent in older files: the preset's key light."""
    backdrop: SidecarBackdrop | None = None
    shadow_catcher: bool | None = Field(default=None, alias="shadowCatcher")
    """Sweep mode: the catcher floor when the backdrop is off (the preset's value unless changed).
    Files written before `groundShadow` existed used it, in transparent mode, as "Keep the ground
    shadow" instead; see `sweep_shadow_catcher` and `keep_ground_shadow`."""
    ground_shadow: bool | None = Field(default=None, alias="groundShadow")
    """Transparent mode's "Keep the ground shadow". Absent in older files."""
    background: Background | None = None
    """"sweep" (the default) or "transparent". Unknown values mean the sweep, as in the booth."""

    @field_validator("background", mode="before")
    @classmethod
    def _background(cls, v: Any) -> str | None:
        return v if v in BACKGROUNDS else None

    @field_validator("ground_shadow", mode="before")
    @classmethod
    def _ground_shadow(cls, v: Any) -> bool | None:
        return v if isinstance(v, bool) else None

    @field_validator("intensity_ev", mode="before")
    @classmethod
    def _intensity(cls, v: Any) -> float | None:
        return float(v) if isinstance(v, (int, float)) and not isinstance(v, bool) and math.isfinite(v) else None

    @field_validator("key_light", mode="before")
    @classmethod
    def _key_light(cls, v: Any) -> Any:
        return v if isinstance(v, dict) else None

    @property
    def _legacy_transparent(self) -> bool:
        """An older file saved in transparent mode: its `shadowCatcher` is the ground shadow."""
        return self.ground_shadow is None and self.background == "transparent"

    def keep_ground_shadow(self) -> bool:
        """Transparent mode's ground shadow: `groundShadow`, else (older files) `shadowCatcher`
        if the file was saved transparent, else on (the booth turns it on when a student picks
        Transparent). Matches parse() in booth/src/setup/renderbooth.ts."""
        if self.ground_shadow is not None:
            return self.ground_shadow
        if self._legacy_transparent and self.shadow_catcher is not None:
            return self.shadow_catcher
        return True

    def sweep_shadow_catcher(self) -> bool | None:
        """Sweep mode's catcher floor; None means the environment preset decides. An older
        transparent file's `shadowCatcher` was the ground shadow, so the preset decides there."""
        return None if self._legacy_transparent else self.shadow_catcher


class SidecarOutput(BaseModel):
    model_config = ConfigDict(extra="ignore")
    id: str | None = None
    quality: str | None = None


class Sidecar(BaseModel):
    """`.renderbooth.json`, as the booth writes it (booth/src/setup/renderbooth.ts).

    The queue reads overrides keyed by part key, camera (with `dof`), environment (with
    `background`, `shadowCatcher` and `groundShadow`), and output. Unknown keys (`format`, `boothVersion`,
    `savedAt`, `colorOverrides`, ...) are ignored so the booth can add fields without breaking it.
    Schema version 2 added `model` (`upAxis`); version 1 files have none, which means "auto".
    """

    model_config = ConfigDict(extra="ignore", populate_by_name=True)
    schema_version: int = Field(default=1, alias="schemaVersion")
    overrides: dict[str, MaterialOverride] = Field(default_factory=dict)
    camera: SidecarCamera | None = None
    environment: SidecarEnvironment | None = None
    output: SidecarOutput | None = None
    model: SidecarModel | None = None

    @field_validator("model", mode="before")
    @classmethod
    def _model(cls, v: Any) -> Any:
        return v if isinstance(v, dict) else None

    @property
    def up_axis(self) -> UpAxis:
        return self.model.up_axis if self.model else "auto"

    @classmethod
    def load(cls, path: Path) -> Sidecar:
        data: Any = json.loads(path.read_text(encoding="utf-8"))
        return cls.model_validate(data)


class LinkRef(BaseModel):
    """A parsed Onshape link (renderq.onshape.links.DocRef), stored with a link job."""

    model_config = ConfigDict(extra="forbid")
    did: str
    wvm: Literal["w", "v", "m"]
    wvmid: str
    eid: str
    host: str | None = None
    kind: Literal["unknown", "partstudio", "assembly"] = "unknown"
    """Part Studio or assembly: deferred to the Phase 5b fetch."""


class NamedViewAngles(BaseModel):
    """An Onshape named view the Render Request asked for, as the queue's fetch read it
    (renderq.onshape.namedviews). Stored as angles so rendering never calls Onshape again."""

    model_config = ConfigDict(extra="forbid")
    name: str
    azimuth_deg: float
    elevation_deg: float


class JobSpec(BaseModel):
    """Everything a job needs, decided at intake. Stored as JSON in the queue."""

    model_config = ConfigDict(extra="forbid")
    source: str
    """Absolute path of the GLB (GLB road) or the Onshape link (link road)."""
    kind: str = "glb"
    link: LinkRef | None = None
    """Link jobs only: the parsed link. `source` holds its canonical URL."""
    student: str
    class_name: str = "unsorted"
    views: list[str]
    named_views: list[NamedViewAngles] = Field(default_factory=list)
    """Link jobs: Onshape named views from the Render Request, rendered after `views`."""
    environment: str
    output: str
    quality: str
    turntable: bool = False
    overrides: dict[str, MaterialOverride] = Field(default_factory=dict)
    camera: SidecarCamera | None = None
    """Sidecar camera: applied to the first view (usually hero)."""
    env_rotation_deg: float | None = None
    env_intensity_ev: float | None = None
    """Sidecar environment.intensityEv; None = 0."""
    key_light: SidecarKeyLight | None = None
    """Sidecar environment.keyLight; missing fields take the preset's."""
    backdrop_enabled: bool | None = None
    backdrop_rgb: tuple[int, int, int] | None = None
    shadow_catcher: bool | None = None
    """With background "transparent": keep the ground shadow (a Cycles shadow catcher)."""
    background: Background = "sweep"
    """Stills only. Turntables always render with the sweep (an H.264 MP4 has no alpha)."""
    dof_fstop: float | None = None
    """Depth of field for stills at this f-stop; None = off. Turntables never use it."""
    dof_focus_point: tuple[float, float, float] | None = None
    """Presets-frame focus point for every still view; None = the model center."""
    up_axis: UpAxis = "auto"
    """Which GLB axis points up (the sidecar's model.upAxis). Jobs queued before it existed: auto."""
    sidecar: str | None = None
    # Test and power-user knobs; None means "use the presets".
    width: int | None = None
    height: int | None = None
    samples: int | None = None
    turntable_frames: int | None = None
    device: str | None = None
