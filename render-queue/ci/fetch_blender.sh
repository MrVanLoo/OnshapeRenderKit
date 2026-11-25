#!/usr/bin/env bash
# Download and unpack the pinned Blender Linux x64 build into $1 (default ./blender), verified.
#
# Sources, tried in order: download.blender.org, then official Blender mirrors that serve the
# same release tree. download.blender.org sits behind Cloudflare and can answer automated
# requests with a challenge (HTTP 403). We never try to get around that; we move on to a
# mirror. Whatever the source, the archive must match BLENDER_SHA256 committed in
# blender-linux.env, and the published checksum file (from the first source that serves it)
# must list that same hash.
set -euo pipefail

here="$(cd "$(dirname "$0")" && pwd)"
# shellcheck disable=SC1091
source "$here/blender-linux.env"
dest="${1:-blender}"
series="${BLENDER_VERSION%.*}"
archive="blender-${BLENDER_VERSION}-linux-x64.tar.xz"
sums="blender-${BLENDER_VERSION}.sha256"
sources=(
  "https://download.blender.org/release"
  "https://ftp.nluug.nl/pub/graphics/blender/release"
  "https://mirror.clarkson.edu/blender/release"
)

work="$(mktemp -d)"
trap 'rm -rf "$work"' EXIT

# fetch <file>: download into $work, print the source it came from.
fetch() {
  local file="$1" base
  for base in "${sources[@]}"; do
    if curl -fsSL --retry 3 --retry-delay 5 --connect-timeout 20 -o "$work/$file" \
        "$base/Blender${series}/$file"; then
      echo "$base"
      return 0
    fi
    echo "  $base/Blender${series}/$file failed; trying the next source" >&2
  done
  return 1
}

echo "Blender ${BLENDER_VERSION}: fetching ${sums}"
sums_from="$(fetch "$sums")" || { echo "no source served $sums" >&2; exit 1; }
published="$(awk -v f="$archive" '$2 == f || $2 == "*"f {print $1}' "$work/$sums")"
echo "  published checksum (from $sums_from): ${published:-<missing>}"
if [[ "$published" != "$BLENDER_SHA256" ]]; then
  echo "published checksum for $archive does not match BLENDER_SHA256 in blender-linux.env" >&2
  exit 1
fi

echo "Blender ${BLENDER_VERSION}: fetching ${archive}"
archive_from="$(fetch "$archive")" || { echo "no source served $archive" >&2; exit 1; }
echo "  downloaded from $archive_from"
echo "${BLENDER_SHA256}  $work/$archive" | sha256sum -c -

mkdir -p "$dest"
tar -xJf "$work/$archive" -C "$dest" --strip-components=1
echo "unpacked to $dest"
