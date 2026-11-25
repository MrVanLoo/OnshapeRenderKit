"""Setup and checks for the Linux CI job's CLI smoke render (.github/workflows/ci.yml, job "blender").

  uv run --project render-queue python render-queue/ci/blender_smoke.py prepare --blender B --hdri H --out DIR
  (then, with RENDERKIT_HOME=DIR/rk: renderq add-glb DIR/smoke.glb && renderq run --preset ci --yes)
  uv run --project render-queue python render-queue/ci/blender_smoke.py check --out DIR

`prepare` writes a synthetic GLB (tests/glbgen.py), a CPU-only config.toml under DIR/rk, and a
copy of shared/ whose manifest points the queue at the small booth HDRI variant (1K .hdr), so CI
doesn't download the 4K EXR. `check` fails unless the single job finished, the ci preset rendered
hero.png at 320x180 on the CPU with the HDRI world, and the image isn't blank.

TODO(RK-01): once fixtures/glb/RK-01*.glb exists, queue that instead of the synthetic GLB and
compare jobs/*/resolve/resolved.json with fixtures/expected/ (docs/plan.md, "Testing the Blender
scripts in CI", step 4).
"""

from __future__ import annotations

import argparse
import json
import shutil
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
CI_WIDTH, CI_HEIGHT = 320, 180
HDRI_ID = "hdri_studio_soft"


def prepare(blender: Path, hdri: Path, out: Path) -> None:
    sys.path.insert(0, str(ROOT / "render-queue" / "tests"))
    from glbgen import sample_cubes, write_glb

    out.mkdir(parents=True, exist_ok=True)
    glb = write_glb(out / "smoke.glb", sample_cubes())

    # A copy of shared/ whose queue variant of the studio HDRI is the booth's 1K .hdr.
    shared = out / "shared"
    if shared.exists():
        shutil.rmtree(shared)
    shutil.copytree(ROOT / "shared", shared)
    manifest_path = shared / "assets" / "manifest.json"
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    asset = next(a for a in manifest["assets"] if a["id"] == HDRI_ID)
    asset["variants"]["queue"] = dict(asset["variants"]["booth"])
    manifest_path.write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")

    cache = out / "assets-cache"
    dest = cache / "queue" / f"{HDRI_ID}.{asset['variants']['queue']['format']}"
    dest.parent.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(hdri, dest)

    home = out / "rk"
    home.mkdir(exist_ok=True)
    (home / "config.toml").write_text(
        "\n".join(
            [
                f"blender_path = {json.dumps(str(blender))}",
                'device = "cpu"',
                "caffeinate = false",
                f"shared_dir = {json.dumps(str(shared))}",
                f"assets_cache = {json.dumps(str(cache))}",
                "",
            ]
        ),
        encoding="utf-8",
    )
    print(f"GLB {glb}\nRENDERKIT_HOME {home}\nHDRI {dest}")


def fail(msg: str) -> None:
    print(f"FAIL: {msg}", file=sys.stderr)
    sys.exit(1)


def check(out: Path) -> None:
    from PIL import Image

    home = out / "rk"
    heroes = sorted((home / "Outbox").rglob("hero.png"))
    if len(heroes) != 1:
        fail(f"expected one hero.png in the outbox, found {[str(p) for p in heroes]}")
    hero = heroes[0]
    with Image.open(hero) as im:
        if im.size != (CI_WIDTH, CI_HEIGHT):
            fail(f"{hero} is {im.size[0]}x{im.size[1]}, expected {CI_WIDTH}x{CI_HEIGHT}")
        lo, hi = im.convert("L").getextrema()
        if hi - lo <= 20:
            fail(f"{hero} looks blank (luminance range {lo}..{hi})")

    infos = sorted((home / "jobs").glob("*/render/blender_info.json"))
    if len(infos) != 1:
        fail(f"expected one blender_info.json, found {[str(p) for p in infos]}")
    info = json.loads(infos[0].read_text(encoding="utf-8"))
    if info.get("world") != "hdri":
        fail(f"world is {info.get('world')!r}, expected 'hdri' (was the HDRI fetched?)")
    if info.get("device", {}).get("device") != "CPU":
        fail(f"rendered on {info.get('device')}, expected CPU")
    if set(info.get("views", {})) != {"hero"}:
        fail(f"rendered views {sorted(info.get('views', {}))}, expected only hero")

    shutil.copyfile(hero, out / "hero.png")
    print(f"OK {hero} {CI_WIDTH}x{CI_HEIGHT}; Blender {info.get('blender')}; {info.get('totalSeconds')} s")


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("prepare")
    p.add_argument("--blender", type=Path, required=True)
    p.add_argument("--hdri", type=Path, required=True)
    p.add_argument("--out", type=Path, required=True)
    c = sub.add_parser("check")
    c.add_argument("--out", type=Path, required=True)
    args = ap.parse_args()
    if args.cmd == "prepare":
        prepare(args.blender.resolve(), args.hdri.resolve(), args.out.resolve())
    else:
        check(args.out.resolve())


if __name__ == "__main__":
    main()
