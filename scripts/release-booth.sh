#!/usr/bin/env bash
# Builds the official booth release zip on Bill's M5, with the HDRIs and wood textures from
# assets-cache/ embedded (docs/plan.md, "Hosting and privacy").
#
#   scripts/release-booth.sh            # writes out/render-booth-<version>.zip
#
# The zip holds dist/ (upload its contents to the billvanloo.com subpath) and booth.html (the
# single-file build for offline use). Nothing is uploaded or tagged; Bill does that by hand.
#
# .github/workflows/release.yml builds the same zip on a booth-v* tag, but CI has no assets-cache,
# so that one is the asset-less fallback (neutral environment, flat wood tints).
#
# Checks before the zip is written:
#   - every environment's HDRI and every wood texture zip is in assets-cache/booth/
#   - the build log says HDRIs and wood textures were embedded
#   - dist-single/booth.html is at most 15 MB (15 × 1024 × 1024 bytes, the same limit as
#     booth/scripts/check-size.mjs)
#   - both builds carry a CSP meta tag with connect-src 'none'
set -euo pipefail

repo="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$repo"

limit=$((15 * 1024 * 1024))
assets="${BOOTH_ASSETS_DIR:-$repo/assets-cache/booth}"
out="$repo/out"

die() {
  echo "release-booth: $*" >&2
  exit 1
}

[ "$(uname -s)" = Darwin ] || die "run this on the M5: the wood plugin downscales textures with macOS sips"
command -v sips >/dev/null || die "sips not found"
command -v pnpm >/dev/null || die "pnpm not found"
command -v zip >/dev/null || die "zip not found"

# These would turn off the embedded assets the release needs.
for v in BOOTH_EMBED_HDRI BOOTH_EMBED_WOOD BOOTH_WOOD_SIZE BOOTH_WOOD_NORMALS BOOTH_HDRI_FORMAT; do
  [ -z "${!v:-}" ] || die "$v is set; unset it for a release build"
done

version="$(node -p "require('./booth/package.json').version")"

# Every asset the build would embed must be present, or the release silently ships without it.
# shellcheck disable=SC2016 # the single quotes hold JavaScript, not shell
missing="$(
  node -e '
    const fs = require("fs"), path = require("path");
    const dir = process.argv[1];
    const envs = JSON.parse(fs.readFileSync("shared/presets/environments.json", "utf8")).environments;
    const assets = JSON.parse(fs.readFileSync("shared/assets/manifest.json", "utf8")).assets;
    const want = new Set(envs.map((e) => e.hdri));
    for (const a of assets) if (a.kind === "texture" && a.variants?.booth) want.add(a.id);
    for (const id of want) {
      const fmt = assets.find((a) => a.id === id)?.variants?.booth?.format;
      if (!fmt || !fs.existsSync(path.join(dir, `${id}.${fmt}`))) console.log(id);
    }
  ' "$assets"
)"
[ -z "$missing" ] || die "missing from $assets: $(echo "$missing" | tr '\n' ' ')(run python3 shared/assets/fetch_assets.py --consumer booth)"

log="$(mktemp -t release-booth)"
trap 'rm -f "$log"' EXIT

echo "release-booth: building booth $version with assets from $assets"
pnpm -C booth install --frozen-lockfile
pnpm -C booth build 2>&1 | tee "$log"
pnpm -C booth build:single 2>&1 | tee -a "$log"

grep -q "HDRIs embedded: none" "$log" && die "the build embedded no HDRIs"
grep -q "Wood textures embedded: none" "$log" && die "the build embedded no wood textures"
grep -q "HDRIs embedded: " "$log" || die "the build log doesn't say which HDRIs were embedded"
grep -q "Wood textures embedded at " "$log" || die "the build log doesn't say which wood textures were embedded"

single="$repo/booth/dist-single/booth.html"
index="$repo/booth/dist/index.html"
[ -f "$single" ] || die "$single not found"
[ -f "$index" ] || die "$index not found"

size="$(wc -c <"$single" | tr -d ' ')"
[ "$size" -le "$limit" ] || die "booth.html is $size bytes, over the 15 MB limit ($limit bytes)"

csp='http-equiv="Content-Security-Policy"[^>]*connect-src '"'none'"
for f in "$index" "$single"; do
  grep -Eq "$csp" "$f" || die "$f has no CSP meta tag with connect-src 'none'"
done

mkdir -p "$out"
zipfile="$out/render-booth-$version.zip"
stage="$(mktemp -d -t release-booth-stage)"
trap 'rm -f "$log"; rm -rf "$stage"' EXIT
cp -R "$repo/booth/dist" "$stage/dist"
cp "$single" "$stage/booth.html"
rm -f "$zipfile"
(cd "$stage" && zip -qrX "$zipfile" dist booth.html)

mb() { awk -v b="$1" 'BEGIN { printf "%.2f MB", b / 1048576 }'; }
echo
echo "release-booth: $zipfile ($(mb "$(wc -c <"$zipfile" | tr -d ' ')"))"
echo "release-booth: booth.html $(mb "$size") of 15 MB, CSP connect-src 'none' in both builds"
echo "release-booth: upload the contents of dist/ to the billvanloo.com booth folder by hand"
