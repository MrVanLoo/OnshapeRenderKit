"""Pairing a booth setup file with its GLB. Standard library only, so the student Blender
package (student-blender/) vendors this file as it is."""

from __future__ import annotations

import re
from pathlib import Path

SIDECAR_SUFFIX = ".renderbooth.json"
# Browsers add " (1)", " (2)", … when a file of the same name is already in Downloads.
_DUPLICATE_SUFFIX = re.compile(r" \(\d+\)$")


def _base_stem(stem: str) -> str:
    return _DUPLICATE_SUFFIX.sub("", stem)


def find_sidecar(glb: Path, single_in_folder: bool) -> Path | None:
    """The booth names a setup file after its GLB (Name.glb -> Name.renderbooth.json).

    Exact names win. Next, a browser's duplicate suffix on either file is ignored
    ("Name (1).renderbooth.json" pairs with "Name.glb"), but only when exactly one setup file
    matches that way. Last, a folder with one GLB pairs with its only setup file.
    """
    for cand in (glb.with_suffix(SIDECAR_SUFFIX), glb.with_name(glb.name + SIDECAR_SUFFIX)):
        if cand.is_file():
            return cand
    base = _base_stem(glb.stem)
    near = [
        p
        for p in sorted(glb.parent.glob("*" + SIDECAR_SUFFIX))
        if p.is_file() and _base_stem(p.name[: -len(SIDECAR_SUFFIX)]) == base
    ]
    if len(near) == 1:
        return near[0]
    if single_in_folder:
        loose = sorted(glb.parent.glob("*.renderbooth.json")) + [glb.parent / ".renderbooth.json"]
        loose = [p for p in loose if p.is_file()]
        if len(loose) == 1:
            return loose[0]
    return None


def single_glb_in_folder(glb: Path) -> bool:
    """True when the GLB is the only .glb in its folder (find_sidecar's last rule)."""
    return sum(1 for p in glb.parent.iterdir() if p.suffix.lower() == ".glb") == 1
