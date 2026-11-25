#!/usr/bin/env python3
"""Download HDRIs and textures listed in shared/assets/manifest.json into assets-cache/.

  python shared/assets/fetch_assets.py --list
  python shared/assets/fetch_assets.py --dry-run
  python shared/assets/fetch_assets.py --consumer booth
  python shared/assets/fetch_assets.py --only hdri_studio_soft --record

Rules (CLAUDE.md): binaries never enter git, CC0 only unless Bill approves another license
(the asset then carries "approvedBy"), and only hosts in "allowedHosts" are contacted.
A variant with a recorded sha256 must match it. A variant without one is downloaded only with
--record, which writes the hash and size into the manifest so later fetches are verified.
Variants without a URL are skipped and reported. Every redirect hop must stay on https and on an
allowed host, and no single file may exceed --max-mb (default 150 MiB). Standard library only.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import sys
import tempfile
import urllib.request
from pathlib import Path
from typing import Any, Dict, List, Optional, Set, Tuple
from urllib.parse import urlparse

ROOT = Path(__file__).resolve().parents[2]
MANIFEST = ROOT / "shared" / "assets" / "manifest.json"
CACHE = ROOT / "assets-cache"
CONSUMERS = ("booth", "queue")
USER_AGENT = "renderkit-fetch-assets/1"


class AssetError(Exception):
    pass


def load_manifest(path: Path = MANIFEST) -> Dict[str, Any]:
    with path.open(encoding="utf-8") as f:
        data: Dict[str, Any] = json.load(f)
    return data


def check_manifest(m: Dict[str, Any]) -> List[str]:
    """Problems that block any fetch. Empty list means OK."""
    errs: List[str] = []
    ids = [a["id"] for a in m["assets"]]
    if len(ids) != len(set(ids)):
        errs.append("duplicate asset ids")
    hosts = set(m["allowedHosts"])
    for a in m["assets"]:
        if a["license"] != "CC0-1.0" and not a.get("approvedBy"):
            errs.append(f"{a['id']}: license {a['license']} needs approvedBy")
        for consumer, v in a["variants"].items():
            if consumer not in CONSUMERS:
                errs.append(f"{a['id']}: unknown consumer {consumer}")
            url = v.get("url")
            if url is None:
                continue
            u = urlparse(url)
            if u.scheme != "https":
                errs.append(f"{a['id']}.{consumer}: only https URLs")
            if u.hostname not in hosts:
                errs.append(f"{a['id']}.{consumer}: host {u.hostname} is not in allowedHosts")
            sha = v.get("sha256")
            if sha is not None and (len(sha) != 64 or any(c not in "0123456789abcdef" for c in sha)):
                errs.append(f"{a['id']}.{consumer}: sha256 must be 64 lowercase hex characters")
    return errs


def cache_path(asset: Dict[str, Any], consumer: str, variant: Dict[str, Any]) -> Path:
    return CACHE / consumer / f"{asset['id']}.{variant['format']}"


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def plan(m: Dict[str, Any], consumers: Tuple[str, ...], only: Optional[List[str]], record: bool
         ) -> List[Tuple[str, Dict[str, Any], str, Dict[str, Any]]]:
    """Returns (action, asset, consumer, variant). Actions: fetch, cached, skip-no-url, skip-no-hash."""
    out = []
    for a in m["assets"]:
        if only and a["id"] not in only:
            continue
        for consumer in consumers:
            v = a["variants"].get(consumer)
            if v is None:
                continue
            if v.get("url") is None:
                out.append(("skip-no-url", a, consumer, v))
                continue
            dest = cache_path(a, consumer, v)
            if v.get("sha256") and dest.exists() and sha256_file(dest) == v["sha256"]:
                out.append(("cached", a, consumer, v))
            elif v.get("sha256") is None and not record:
                out.append(("skip-no-hash", a, consumer, v))
            else:
                out.append(("fetch", a, consumer, v))
    return out


MAX_BYTES = 150 * 1024 * 1024


class _HostCheckingRedirects(urllib.request.HTTPRedirectHandler):
    """Follows a redirect only if it stays on https and on an allowed host."""

    def __init__(self, allowed_hosts: Set[str]) -> None:
        super().__init__()
        self.allowed_hosts = allowed_hosts

    def redirect_request(self, req, fp, code, msg, headers, newurl):  # type: ignore[no-untyped-def]
        u = urlparse(newurl)
        if u.scheme != "https" or u.hostname not in self.allowed_hosts:
            raise AssetError(f"{req.full_url} redirected to {u.scheme}://{u.hostname}, which is not allowed")
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def download(url: str, dest: Path, expected_sha: Optional[str], allowed_hosts: Set[str],
             max_bytes: int = MAX_BYTES) -> Tuple[str, int]:
    """Download url to dest. Every redirect hop must be https on an allowed host, and the body
    must not exceed max_bytes. The file only lands at dest if its hash matches expected_sha."""
    dest.parent.mkdir(parents=True, exist_ok=True)
    opener = urllib.request.build_opener(_HostCheckingRedirects(allowed_hosts))
    req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    fd, tmp_name = tempfile.mkstemp(dir=dest.parent, prefix=".part-")
    tmp = Path(tmp_name)
    try:
        with os.fdopen(fd, "wb") as out, opener.open(req, timeout=60) as resp:
            final = urlparse(resp.geturl())
            if final.scheme != "https" or final.hostname not in allowed_hosts:
                raise AssetError(f"{url} ended at {final.scheme}://{final.hostname}, which is not allowed")
            length = resp.headers.get("Content-Length")
            if length is not None and int(length) > max_bytes:
                raise AssetError(f"{url} is {int(length)} bytes, over the {max_bytes}-byte limit")
            total = 0
            while True:
                chunk = resp.read(1 << 20)
                if not chunk:
                    break
                total += len(chunk)
                if total > max_bytes:
                    raise AssetError(f"{url} exceeded the {max_bytes}-byte limit")
                out.write(chunk)
        digest = sha256_file(tmp)
        if expected_sha is not None and digest != expected_sha:
            raise AssetError(f"{url}: sha256 {digest} does not match the manifest's {expected_sha}")
        size = tmp.stat().st_size
        tmp.replace(dest)
        return digest, size
    finally:
        if tmp.exists():
            tmp.unlink()


def main(argv: Optional[List[str]] = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--consumer", choices=("booth", "queue", "all"), default="all")
    ap.add_argument("--only", nargs="*", help="asset ids")
    ap.add_argument("--list", action="store_true", help="list assets and exit")
    ap.add_argument("--dry-run", action="store_true", help="print what would happen and exit")
    ap.add_argument("--record", action="store_true", help="download variants with no hash and record it")
    ap.add_argument("--max-mb", type=int, default=MAX_BYTES // (1024 * 1024),
                    help="refuse any single file larger than this many MiB (default 150)")
    args = ap.parse_args(argv)

    m = load_manifest()
    errs = check_manifest(m)
    if errs:
        print("manifest problems:\n" + "\n".join("  " + e for e in errs), file=sys.stderr)
        return 2
    if args.list:
        for a in m["assets"]:
            flag = "" if a.get("verified") else "  (unverified)"
            print(f"{a['id']:28} {a['kind']:8} {a['license']:9} {a['source']}{flag}")
        return 0

    consumers = CONSUMERS if args.consumer == "all" else (args.consumer,)
    steps = plan(m, consumers, args.only, args.record)
    if args.dry_run:
        for action, a, consumer, v in steps:
            print(f"{action:13} {a['id']}.{consumer}  {v.get('url') or ''}")
        return 0

    changed = False
    failed = 0
    for action, a, consumer, v in steps:
        label = f"{a['id']}.{consumer}"
        if action != "fetch":
            print(f"{action:13} {label}")
            continue
        try:
            digest, size = download(v["url"], cache_path(a, consumer, v), v.get("sha256"),
                                    set(m["allowedHosts"]), args.max_mb * 1024 * 1024)
        except (AssetError, OSError) as e:
            print(f"FAILED        {label}: {e}", file=sys.stderr)
            failed += 1
            continue
        print(f"fetched       {label}  {size} bytes  sha256 {digest}")
        if v.get("sha256") is None:
            v["sha256"], v["bytes"] = digest, size
            changed = True
    if changed:
        MANIFEST.write_text(json.dumps(m, indent=2) + "\n", encoding="utf-8")
        print("recorded new hashes in shared/assets/manifest.json; review and commit it")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
