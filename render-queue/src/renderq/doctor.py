"""`renderq doctor`: is this machine ready to render?"""

from __future__ import annotations

import shutil
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path

import keyring
import keyring.errors

from renderq.blender import blender_version, metal_devices
from renderq.config import Config, Paths
from renderq.onshape import make_ledger
from renderq.onshape.keys import KEYRING_SERVICE
from renderq.presets import asset_cache_path, load_manifest, load_presets

OK, WARN, FAIL = "ok", "warn", "FAIL"


@dataclass
class Check:
    name: str
    status: str
    detail: str


def check_blender(config: Config) -> list[Check]:
    path = config.blender_path
    if not (Path(path).exists() or shutil.which(path)):
        return [
            Check(
                "blender",
                FAIL,
                f"no Blender {config.blender_version} found (looked for {path}); install the "
                f"{config.blender_version} LTS from blender.org or set blender_path in config.toml",
            )
        ]
    version = blender_version(path)
    if version is None:
        return [Check("blender", FAIL, f"{path} --version gave no version")]
    checks = [Check("blender", OK, f"{version} at {path}")]
    if config.blender_version and not version.startswith(config.blender_version):
        checks.append(
            Check(
                "blender version",
                FAIL,
                f"{version} is not the pinned {config.blender_version} LTS (ADR 0003); install it "
                f"next to this one, or set blender_path to it in config.toml",
            )
        )
    if sys.platform == "darwin":
        devices = metal_devices(path)
        if devices is None:
            checks.append(Check("metal", FAIL, "the headless Metal probe did not run"))
        elif not devices:
            checks.append(Check("metal", FAIL, "Cycles sees no Metal device; renders would fall back to CPU"))
        else:
            checks.append(Check("metal", OK, ", ".join(devices)))
    else:
        checks.append(Check("metal", WARN, f"skipped on {sys.platform}; renders use the CPU"))
    return checks


def check_ffmpeg(config: Config) -> Check:
    exe = shutil.which(config.ffmpeg_path) or (config.ffmpeg_path if Path(config.ffmpeg_path).exists() else None)
    if exe is None:
        return Check("ffmpeg", FAIL, f"{config.ffmpeg_path} not found (brew install ffmpeg)")
    try:
        out = subprocess.run([exe, "-version"], capture_output=True, text=True, timeout=30)
    except (OSError, subprocess.TimeoutExpired) as e:
        return Check("ffmpeg", FAIL, str(e))
    first = out.stdout.splitlines()[0] if out.stdout else "unknown version"
    if "--enable-libx264" not in out.stdout:
        return Check("ffmpeg", WARN, f"{first}; built without libx264, turntables will fail")
    return Check("ffmpeg", OK, first)


def check_key(config: Config) -> Check:
    """Presence only. The value is never printed or logged."""
    profile = config.api.key_profile
    try:
        present = keyring.get_password(KEYRING_SERVICE, profile) is not None
    except keyring.errors.KeyringError as e:
        return Check("onshape key", WARN, f"keyring unavailable: {type(e).__name__}")
    if present:
        return Check("onshape key", OK, f"present in keyring ({KEYRING_SERVICE} / {profile})")
    return Check("onshape key", WARN, f"none in keyring ({KEYRING_SERVICE} / {profile}); only the link road needs it")


def check_assets(config: Config) -> list[Check]:
    shared = Path(config.shared_dir)
    try:
        presets = load_presets(shared)
        manifest = load_manifest(shared)
    except (OSError, ValueError) as e:
        return [Check("presets", FAIL, f"cannot read {shared}: {e}")]
    checks = []
    for hdri in sorted({e.hdri for e in presets.environments.values()}):
        asset = manifest.get(hdri)
        if asset is None:
            checks.append(Check(f"asset {hdri}", FAIL, "not in shared/assets/manifest.json"))
            continue
        p = asset_cache_path(Path(config.assets_cache), asset)
        if p.exists():
            checks.append(Check(f"asset {hdri}", OK, str(p)))
        else:
            checks.append(Check(f"asset {hdri}", WARN, "not fetched; renders use a gray world (fetch_assets.py)"))
    return checks


def check_budget(paths: Paths, config: Config) -> Check:
    ledger = make_ledger(paths, config)
    cap = config.api.effective_cap()
    used = ledger.used()
    y = ledger.year()
    detail = f"{used} of {cap} capped calls used ({cap - used} left) for {y.start} to {y.end}"
    if used >= cap:
        return Check("api budget", FAIL, detail)
    if used >= 0.9 * cap:
        return Check("api budget", WARN, detail)
    return Check("api budget", OK, detail)


def run_doctor(paths: Paths, config: Config) -> list[Check]:
    checks: list[Check] = []
    checks += check_blender(config)
    checks.append(check_ffmpeg(config))
    checks.append(check_key(config))
    checks += check_assets(config)
    checks.append(check_budget(paths, config))
    return checks
