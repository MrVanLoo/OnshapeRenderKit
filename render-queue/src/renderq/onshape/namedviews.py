"""Onshape named views, as Render Request asks for them.

A student saves a named view in Onshape (view cube menu, "Named views") and types its name into
Render Request's "Named views" list. FeatureScript can't read named views, so the Render Request map
only carries the names (``request["namedViews"]``). The queue reads the element's named views with one
GET and turns each picked one into a camera angle in the presets frame (shared/presets/PRESETS.md):

- The **direction** comes from the named view: azimuth and elevation, the same two numbers a view
  preset has. Focal length and margin come from the default view preset, and framing stays the
  bounding-sphere math, so a named view saved zoomed in or panned still frames the whole model.
- **Roll** is not kept: the camera's up stays +Z (or, looking straight down or up, follows the
  named view's up vector, like the Top preset). Neither is perspective vs. orthographic.

The endpoint isn't version-addressed (named views belong to the element, not a version), so the
client never caches it: one call per job that names any views.

Response shape (OpenAPI ``BTNamedViewsInfo``)::

    {"namedViews": {"<name>": {"viewMatrix": [16 numbers], "perspective": false, ...}}}

VERIFY (first live call, part of S4/S5): ``viewMatrix`` is row-major and model-to-view, so its first
three rows are the view's right, up, and toward-the-viewer axes in model coordinates. A named view
saved while looking at Onshape's Front must come out as azimuth 0, elevation 0. If it comes out as
azimuth 0, elevation 90 or similar, the matrix is column-major: set ``ROW_MAJOR = False``.
"""

from __future__ import annotations

import math
import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Any

from renderq.models import NamedViewAngles
from renderq.onshape.client import OnshapeClient, PlannedCall
from renderq.onshape.links import DocRef, ElementKind

ROW_MAJOR = True
"""How viewMatrix is laid out. See the VERIFY note in the module docstring."""

_STRAIGHT = 1e-6
"""Below this horizontal length the camera looks straight down or up and the up vector sets azimuth."""


class NamedViewError(ValueError):
    """A Render Request names a view the element doesn't have, or Onshape sent an unusable matrix."""


@dataclass(frozen=True)
class NamedView:
    name: str
    matrix: tuple[float, ...]
    perspective: bool = False


# -- the call ---------------------------------------------------------------------------------


def named_views_path(did: str, eid: str, kind: ElementKind) -> str:
    """No workspace or version in the path: named views belong to the element."""
    if kind == ElementKind.UNKNOWN:
        raise ValueError("named views need to know whether the element is a Part Studio or an assembly")
    api = "assemblies" if kind == ElementKind.ASSEMBLY else "partstudios"
    return f"/api/{api}/d/{did}/e/{eid}/namedViews"


def plan_named_views(kind: ElementKind = ElementKind.PART_STUDIO) -> PlannedCall:
    api = "assemblies" if kind == ElementKind.ASSEMBLY else "partstudios"
    return PlannedCall("GET", f"/api/{api}/d/{{did}}/e/{{eid}}/namedViews", 1, "named views")


def fetch_named_views(client: OnshapeClient, ref: DocRef, eid: str | None = None) -> dict[str, NamedView]:
    """One GET. `eid` overrides the link's element (an assembly the Render Request names)."""
    kind = ref.kind if eid is None else ElementKind.ASSEMBLY
    path = named_views_path(ref.did, eid or ref.eid, kind)
    raw = client.get_json(path, params={"skipPerspective": False}, note="named views")
    return parse_named_views(raw)


# -- parsing and math -------------------------------------------------------------------------


def parse_named_views(raw: Any) -> dict[str, NamedView]:
    """`{"namedViews": {name: {"viewMatrix": [...]}}}` to NamedView by name. Unusable entries are skipped."""
    table = raw.get("namedViews") if isinstance(raw, Mapping) else None
    if not isinstance(table, Mapping):
        raise NamedViewError("Onshape's named views answer has no namedViews map")
    out: dict[str, NamedView] = {}
    for name, info in table.items():
        if not isinstance(name, str) or not isinstance(info, Mapping):
            continue
        m = info.get("viewMatrix")
        if not isinstance(m, Sequence) or len(m) not in (12, 16):
            continue
        if not all(isinstance(x, int | float) and not isinstance(x, bool) and math.isfinite(x) for x in m):
            continue
        out[name] = NamedView(name, tuple(float(x) for x in m), bool(info.get("perspective", False)))
    return out


def _axes(matrix: Sequence[float]) -> tuple[tuple[float, float, float], ...]:
    """The view's right, up, and toward-viewer axes in model coordinates, each unit length."""
    cols = 4  # 12 numbers are a 3x4 matrix, 16 a 4x4; the rotation is the top-left 3x3 either way
    if ROW_MAJOR:
        rows = [(matrix[r * cols], matrix[r * cols + 1], matrix[r * cols + 2]) for r in range(3)]
    else:
        n = len(matrix) // 4  # column-major: 3 or 4 numbers per column
        rows = [(matrix[r], matrix[n + r], matrix[2 * n + r]) for r in range(3)]
    out = []
    for v in rows:
        length = math.sqrt(sum(c * c for c in v))
        if length < 1e-12:
            raise NamedViewError("named view matrix has a zero axis")
        out.append((v[0] / length, v[1] / length, v[2] / length))
    return tuple(out)


def view_angles(matrix: Sequence[float]) -> tuple[float, float]:
    """(azimuthDeg, elevationDeg) in the presets frame for a named view's viewMatrix.

    Inverse of render_job.camera_direction: d = (sin az cos el, -cos az cos el, sin el). Looking
    straight down (or up), azimuth comes from the view's up vector, matching render_job.camera_euler.
    """
    _, up, d = _axes(matrix)
    el = math.degrees(math.asin(max(-1.0, min(1.0, d[2]))))
    if math.hypot(d[0], d[1]) > _STRAIGHT:
        az = math.degrees(math.atan2(d[0], -d[1]))
    elif d[2] > 0:
        az = math.degrees(math.atan2(-up[0], up[1]))  # Top: camera up is +Y turned by az
    else:
        az = math.degrees(math.atan2(up[0], -up[1]))  # Bottom
    az = round(az % 360.0, 3) % 360.0
    return az, round(el, 3) + 0.0


def _key(name: str) -> str:
    return " ".join(name.split()).casefold()


def find_view(name: str, views: Mapping[str, NamedView]) -> NamedView:
    """Exact name first; else the one view whose name matches ignoring case and extra spaces."""
    if name in views:
        return views[name]
    loose = [v for n, v in views.items() if _key(n) == _key(name)]
    if len(loose) == 1:
        return loose[0]
    have = ", ".join(f'"{n}"' for n in sorted(views)) or "none"
    raise NamedViewError(f'the Render Request asks for named view "{name}", but this document has: {have}')


def resolve_named_views(names: Sequence[str], views: Mapping[str, NamedView]) -> list[NamedViewAngles]:
    """The Render Request's names, in order, as angles for JobSpec.named_views."""
    out: list[NamedViewAngles] = []
    for name in names:
        v = find_view(name, views)
        az, el = view_angles(v.matrix)
        out.append(NamedViewAngles(name=v.name, azimuth_deg=az, elevation_deg=el))
    return out


def request_named_views(request: Any) -> list[str]:
    """`namedViews` from a decoded Render Request map; [] for requests made before it existed."""
    names = request.get("namedViews") if isinstance(request, Mapping) else None
    if not isinstance(names, Sequence) or isinstance(names, str):
        return []
    return [n.strip() for n in names if isinstance(n, str) and n.strip()]


_SLUG = re.compile(r"[^a-z0-9]+")


def named_view_ids(names: Sequence[str], taken: Sequence[str] = ()) -> list[str]:
    """File-safe, unique view ids ("named_<slug>") for render file names and the contact sheet."""
    used = set(taken)
    ids: list[str] = []
    for name in names:
        base = "named_" + (_SLUG.sub("_", name.casefold()).strip("_") or "view")
        vid, n = base, 2
        while vid in used:
            vid, n = f"{base}_{n}", n + 1
        used.add(vid)
        ids.append(vid)
    return ids
