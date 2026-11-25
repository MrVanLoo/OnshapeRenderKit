"""Runtime paths and the config file.

Runtime data lives in ~/Library/Application Support/RenderKit/ (CLAUDE.md). Set RENDERKIT_HOME to
use another folder; tests always do, so they never touch the real one.
"""

from __future__ import annotations

import os
import sys
import tomllib
from pathlib import Path

from pydantic import BaseModel, ConfigDict, Field

ENV_HOME = "RENDERKIT_HOME"
CONFIG_NAME = "config.toml"
REPO_ROOT = Path(__file__).resolve().parents[3]
DEFAULT_BLENDER = "/Applications/Blender.app/Contents/MacOS/Blender"
PINNED_BLENDER_VERSION = "5.2"
"""Blender LTS line the queue renders with (docs/adr/0003-blender-version.md). scripts/where.sh
reads this line, so keep the format."""
AUTO = "auto"


def default_home() -> Path:
    if sys.platform == "darwin":
        return Path.home() / "Library" / "Application Support" / "RenderKit"
    return Path(os.environ.get("XDG_DATA_HOME", str(Path.home() / ".local" / "share"))) / "RenderKit"


def home() -> Path:
    raw = os.environ.get(ENV_HOME)
    return Path(raw).expanduser() if raw else default_home()


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid")


class ApiConfig(_Strict):
    org_allocation: int = 10000
    """The AAPS organization's yearly Onshape API pool, shared by everyone in the district. Render
    Kit's ledger only sees its own calls, so this is informational (docs/spikes/S7.md)."""
    annual_allocation: int = 2500
    """Render Kit's own yearly budget, carved out of the organization's pool."""
    cap_fraction: float = Field(default=0.8, gt=0, le=1)
    cap: int | None = None
    """Explicit cap; overrides annual_allocation * cap_fraction when set."""
    year_start: str = "08-21"
    """MM-DD on which the organization's billing cycle resets (UTC). Day 96 of 365 on 2026-11-25
    puts the start on August 21, within a day; confirm it on Onshape's usage page."""
    base_url: str = "https://cad.onshape.com"
    auth: str = "hmac"
    key_profile: str = "default"
    max_polls: int = 8

    def effective_cap(self) -> int:
        if self.cap is not None:
            return self.cap
        return int(self.annual_allocation * self.cap_fraction)


class EstimateConfig(_Strict):
    """Render-time estimate inputs, from spike S9 on the M5 (docs/spikes/S9.md, 2026-11-25): a
    350-part, 1M-triangle synthetic robot, sustained (thermal) numbers plus 10 %. Rerun S9 on RK-05."""

    view_seconds_1080p: dict[str, float] = Field(default_factory=lambda: {"draft": 15.0, "good": 45.0, "final": 145.0})
    turntable_frame_seconds: float = 6.0
    scene_seconds: float = 15.0
    confirm_over_minutes: float = 30.0


class TimeoutConfig(_Strict):
    scene_seconds: int = 600
    """Blender start, GLB import, and scene build."""
    view_seconds: int = 1800
    """Each still view, and each turntable frame."""
    ffmpeg_seconds: int = 600


class Config(_Strict):
    blender_path: str = AUTO
    """A Blender binary, or "auto": the installed Blender matching blender_version, found among
    /Applications/Blender*.app, ~/Applications/Blender*.app, and `blender` on PATH."""
    blender_version: str = PINNED_BLENDER_VERSION
    """Version prefix the queue renders with and `renderq doctor` checks (ADR 0003)."""
    ffmpeg_path: str = "ffmpeg"
    caffeinate: bool = True
    device: str = "auto"
    """auto (Metal if Blender sees it, else CPU), gpu, or cpu."""
    shared_dir: str = str(REPO_ROOT / "shared")
    assets_cache: str = str(REPO_ROOT / "assets-cache")
    api: ApiConfig = Field(default_factory=ApiConfig)
    estimate: EstimateConfig = Field(default_factory=EstimateConfig)
    timeouts: TimeoutConfig = Field(default_factory=TimeoutConfig)


DEFAULT_CONFIG_TOML = f"""# Render Kit render queue config. Written by renderq on first use; edit freely.
blender_path = "auto"      # or a full path to the Blender binary
blender_version = "{PINNED_BLENDER_VERSION}"     # pinned LTS line (ADR 0003); "auto" finds the install that matches
ffmpeg_path = "ffmpeg"
caffeinate = true          # wrap Blender in `caffeinate -i` on macOS
device = "auto"            # auto | gpu | cpu

[api]
org_allocation = 10000     # AAPS organization pool, shared district-wide (informational)
annual_allocation = 2500   # Render Kit's own yearly budget inside that pool
cap_fraction = 0.8         # OnshapeClient refuses calls past 80% of Render Kit's budget
year_start = "08-21"       # MM-DD when the organization's billing cycle resets
auth = "hmac"              # hmac | basic
key_profile = "default"    # keyring username under service "renderkit-onshape"

[estimate]                 # from spike S9 on the M5 (docs/spikes/S9.md)
turntable_frame_seconds = 6.0
confirm_over_minutes = 30.0

[estimate.view_seconds_1080p]
draft = 15.0
good = 45.0
final = 145.0

[timeouts]
scene_seconds = 600
view_seconds = 1800
"""


class Paths:
    """Every runtime location, under one root."""

    def __init__(self, root: Path | None = None) -> None:
        self.root = root if root is not None else home()

    @property
    def config_file(self) -> Path:
        return self.root / CONFIG_NAME

    @property
    def queue_db(self) -> Path:
        return self.root / "queue.sqlite"

    @property
    def ledger_db(self) -> Path:
        return self.root / "api-ledger.sqlite"

    @property
    def jobs(self) -> Path:
        return self.root / "jobs"

    @property
    def outbox(self) -> Path:
        return self.root / "Outbox"

    @property
    def api_cache(self) -> Path:
        return self.root / "cache" / "onshape"

    def job_dir(self, job_id: int) -> Path:
        return self.jobs / f"{job_id:05d}"

    def ensure(self) -> None:
        self.root.mkdir(parents=True, exist_ok=True)
        self.jobs.mkdir(exist_ok=True)
        self.outbox.mkdir(exist_ok=True)


def load_config(paths: Paths, write_default: bool = True) -> Config:
    if not paths.config_file.exists():
        if write_default:
            paths.ensure()
            paths.config_file.write_text(DEFAULT_CONFIG_TOML, encoding="utf-8")
        config = Config()
    else:
        with paths.config_file.open("rb") as f:
            config = Config.model_validate(tomllib.load(f))
    return resolve_blender(config)


def resolve_blender(config: Config) -> Config:
    """Turn blender_path "auto" into the installed Blender matching the pinned version. If none
    matches, fall back to the standard app path so `renderq doctor` reports what is wrong."""
    if config.blender_path != AUTO:
        return config
    from renderq.blender import find_pinned_blender  # avoid importing subprocess helpers at load

    found = find_pinned_blender(config.blender_version)
    return config.model_copy(update={"blender_path": found or DEFAULT_BLENDER})
