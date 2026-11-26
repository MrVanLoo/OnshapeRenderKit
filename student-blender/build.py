"""Build the student Blender deliveries for spike S11 (student-blender/README.md).

    uv run --project render-queue python student-blender/build.py [--assets-cache DIR] [--blender PATH]

1. Vendor: copy the queue's own modules into render_kit/_vendor/ so there is one source of truth:
   render-queue/blender/render_job.py as it is; renderq/{resolver,shading,glb,pairing,blender}.py
   and renderq/generated/materials.py with `renderq.` imports made relative (the extension is
   imported as bl_ext.<repo>.render_kit, so a top-level `renderq` would need a sys.path hack);
   shared/presets/*.json; shared/assets/manifest.json; and the booth-sized assets from
   assets-cache/booth/, with each wood zip slimmed to the three JPG maps render_job.py reads.
2. Option A: dist/render_kit-<version>.zip, a Blender 4.2+ extension (blender_manifest.toml at the root).
3. Option B: dist/RenderKit.blend, written by Blender running launcher/build_blend.py, if a
   Blender is given or found. The .blend and the zip are build outputs; never commit them.

Standard library only. Fails if a vendored module would import pydantic (Blender has none).
"""

from __future__ import annotations

import argparse
import hashlib
import json
import re
import shutil
import subprocess
import sys
import tomllib
import zipfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
REPO = HERE.parent
PKG = HERE / "render_kit"
VENDOR = PKG / "_vendor"
SRC = REPO / "render-queue" / "src" / "renderq"
RENDERQ_MODULES = ("__init__.py", "resolver.py", "shading.py", "glb.py", "pairing.py", "blender.py")
GENERATED = ("generated/__init__.py", "generated/materials.py")
ASSET_CONSUMER = "booth"
ZIP_EPOCH = (2026, 1, 1, 0, 0, 0)  # fixed timestamps: the same inputs give the same zip


def relative_imports(source: str, depth: int) -> str:
    """`from renderq.x import y` -> `from .x import y` for a module `depth` packages below renderq/."""
    dots = "." * (depth + 1)
    out = re.sub(r"^(\s*)from renderq\.", lambda m: f"{m.group(1)}from {dots}", source, flags=re.M)
    if re.search(r"^\s*(import renderq|from renderq\b)", out, flags=re.M):
        raise SystemExit(f"build: an absolute renderq import is left after rewriting:\n{out[:200]}")
    return out


IMPORT_CHECK = """
import sys
for name in ("pydantic", "typer", "keyring", "PIL", "bpy"):
    sys.modules[name] = None  # importing any of these now raises ImportError
sys.path.insert(0, sys.argv[1])
import render_kit.app, render_kit.core, render_kit.runner
"""


def check_stdlib_only(pkg: Path = PKG) -> None:
    """Import the package (minus ui.py) with the packages Blender lacks blocked."""
    res = subprocess.run([sys.executable, "-I", "-c", IMPORT_CHECK, str(pkg.parent)], capture_output=True, text=True)
    if res.returncode != 0:
        raise SystemExit(f"build: the vendored package needs a package Blender's Python doesn't have:\n{res.stderr}")


def slim_wood_zip(src: Path, dest: Path, maps: dict[str, str]) -> None:
    """Keep only the three maps render_job.prepare_wood reads (top-level *_<Map>.jpg)."""
    with zipfile.ZipFile(src) as zin:
        names = [n for n in zin.namelist() if "/" not in n]
        keep = []
        for role in ("color", "roughness", "normal"):
            suffix = f"_{maps[role]}.jpg"
            member = next((n for n in names if n.endswith(suffix)), None)
            if member is None:
                raise SystemExit(f"build: {src.name} has no *{suffix}")
            keep.append(member)
        with zipfile.ZipFile(dest, "w", zipfile.ZIP_STORED) as zout:
            for member in keep:
                info = zipfile.ZipInfo(member, ZIP_EPOCH)
                zout.writestr(info, zin.read(member))


def vendor(assets_cache: Path | None, pkg: Path = PKG) -> list[str]:
    """Fill <pkg>/_vendor/ (render_kit/_vendor/). Returns the asset ids missing from the cache."""
    vendor_dir = pkg / "_vendor"
    shutil.rmtree(vendor_dir, ignore_errors=True)
    (vendor_dir / "renderq" / "generated").mkdir(parents=True)
    (vendor_dir / "__init__.py").write_text('"""Build output of student-blender/build.py. Do not edit."""\n')
    for rel in RENDERQ_MODULES + GENERATED:
        src = SRC / rel
        source = relative_imports(src.read_text(encoding="utf-8"), rel.count("/"))
        (vendor_dir / "renderq" / rel).write_text(source, encoding="utf-8")
    shutil.copy2(REPO / "render-queue" / "blender" / "render_job.py", vendor_dir / "render_job.py")
    (vendor_dir / "presets").mkdir()
    for p in sorted((REPO / "shared" / "presets").glob("*.json")):
        shutil.copy2(p, vendor_dir / "presets" / p.name)
    manifest_path = REPO / "shared" / "assets" / "manifest.json"
    shutil.copy2(manifest_path, vendor_dir / "manifest.json")

    missing: list[str] = []
    dest_dir = vendor_dir / "assets" / ASSET_CONSUMER
    dest_dir.mkdir(parents=True)
    for asset in json.loads(manifest_path.read_text(encoding="utf-8"))["assets"]:
        variant = asset["variants"].get(ASSET_CONSUMER)
        if variant is None:
            continue
        if asset.get("license") != "CC0-1.0":
            raise SystemExit(f"build: {asset['id']} is not CC0; ask Bill before shipping it")
        name = f"{asset['id']}.{variant['format']}"
        cached = assets_cache / ASSET_CONSUMER / name if assets_cache else None
        if cached is None or not cached.is_file():
            missing.append(asset["id"])
            continue
        if asset["kind"] == "texture":
            slim_wood_zip(cached, dest_dir / name, asset["maps"])
        else:
            shutil.copy2(cached, dest_dir / name)
    check_stdlib_only(pkg)
    return missing


def package_files() -> list[Path]:
    return sorted(p for p in PKG.rglob("*") if p.is_file() and "__pycache__" not in p.parts and p.suffix != ".pyc")


def build_id() -> str:
    h = hashlib.sha256()
    for p in package_files():
        h.update(p.relative_to(PKG).as_posix().encode())
        h.update(p.read_bytes())
    return h.hexdigest()[:12]


def write_zip(out: Path) -> None:
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as zf:
        for p in package_files():
            info = zipfile.ZipInfo(p.relative_to(PKG).as_posix(), ZIP_EPOCH)
            info.external_attr = 0o644 << 16
            stored = p.suffix in (".zip", ".hdr", ".jpg")
            info.compress_type = zipfile.ZIP_STORED if stored else zipfile.ZIP_DEFLATED
            zf.writestr(info, p.read_bytes())


def find_blender() -> str | None:
    """The oldest installed Blender: a .blend saved by a newer Blender warns "File written by newer
    Blender binary" when an older one opens it, so build with the oldest version students run."""
    found: list[tuple[tuple[int, ...], str]] = []
    for app in sorted(Path("/Applications").glob("Blender*.app")):
        binary = app / "Contents" / "MacOS" / "Blender"
        out = (
            subprocess.run([str(binary), "--version"], capture_output=True, text=True).stdout if binary.exists() else ""
        )
        m = re.search(r"Blender (\d+)\.(\d+)(?:\.(\d+))?", out)
        if m:
            found.append((tuple(int(g or 0) for g in m.groups()), str(binary)))
    if found:
        return min(found)[1]
    return shutil.which("blender")


def write_blend(blender: str, out: Path, bid: str) -> None:
    stage = out.parent / "stage"
    shutil.rmtree(stage, ignore_errors=True)
    out.unlink(missing_ok=True)  # else Blender keeps the old one as .blend1
    shutil.copytree(PKG, stage / "render_kit", ignore=shutil.ignore_patterns("__pycache__", "*.pyc"))
    cmd = [
        blender,
        "-b",
        "--factory-startup",
        "--python-exit-code",
        "1",
        "-P",
        str(HERE / "launcher" / "build_blend.py"),
        "--",
        str(stage),
        str(HERE / "launcher" / "RenderKit.py"),
        bid,
        str(out),
    ]
    res = subprocess.run(cmd, capture_output=True, text=True, stdin=subprocess.DEVNULL)
    shutil.rmtree(stage, ignore_errors=True)
    line = next((ln for ln in res.stdout.splitlines() if ln.startswith("RK_BUILD")), "")
    if res.returncode != 0 or not out.is_file():
        sys.stderr.write(res.stdout[-3000:] + res.stderr[-3000:])
        raise SystemExit(f"build: Blender failed to write {out.name}")
    print(f"  {line}")


def mb(p: Path) -> str:
    return f"{p.stat().st_size / 1e6:.1f} MB"


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--assets-cache", type=Path, default=REPO / "assets-cache", help="holds booth/<id>.<format>")
    ap.add_argument("--out", type=Path, default=HERE / "dist")
    ap.add_argument("--blender", help="Blender binary for the .blend (default: /Applications/Blender.app)")
    ap.add_argument("--no-blend", action="store_true", help="only vendor and write the extension zip")
    ap.add_argument("--vendor-only", action="store_true", help="only fill render_kit/_vendor/ (tests use this)")
    args = ap.parse_args(argv)

    missing = vendor(args.assets_cache if args.assets_cache.is_dir() else None)
    if missing:
        print(f"build: {len(missing)} booth assets not in {args.assets_cache}/booth: {', '.join(missing)}")
        print("       renders fall back to gray lighting and flat wood. Fetch them with:")
        print("       python shared/assets/fetch_assets.py --consumer booth")
    if args.vendor_only:
        return 0

    version = tomllib.loads((PKG / "blender_manifest.toml").read_text(encoding="utf-8"))["version"]
    args.out.mkdir(parents=True, exist_ok=True)
    zip_path = args.out / f"render_kit-{version}.zip"
    write_zip(zip_path)
    assets_mb = sum(p.stat().st_size for p in (VENDOR / "assets").rglob("*") if p.is_file()) / 1e6
    print(f"Option A: {zip_path} ({mb(zip_path)}; assets {assets_mb:.1f} MB)")

    if not args.no_blend:
        blender = args.blender or find_blender()
        if blender is None:
            print("Option B: skipped (no Blender found; pass --blender)")
        else:
            blend = args.out / "RenderKit.blend"
            write_blend(blender, blend, build_id())
            print(f"Option B: {blend} ({mb(blend)})")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
