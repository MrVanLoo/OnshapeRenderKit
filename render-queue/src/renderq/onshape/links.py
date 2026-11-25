"""Parse Onshape document links. Pure string work, no API calls.

Accepted shapes (ids are 24 hex characters, any case)::

    https://cad.onshape.com/documents/<did>/<w|v|m>/<id>/e/<eid>
    https://acme.onshape.com/documents/...          an enterprise subdomain
    cad.onshape.com/documents/...                   no scheme
    /documents/...   or   documents/...             no host (the configured base_url is used)

with or without a trailing slash, a query string (``?renderMode=0&uiState=...``), or a fragment.
Anything else is a ``ValueError`` whose message says what was wrong.

Whether the element is a Part Studio or an assembly is not in the URL. It stays
``ElementKind.UNKNOWN`` until the Phase 5b fetch asks Onshape (or the Render Request says).
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from enum import StrEnum
from typing import Literal, cast
from urllib.parse import urlsplit

Wvm = Literal["w", "v", "m"]
WVM_NAMES: dict[str, str] = {"w": "workspace", "v": "version", "m": "microversion"}

_ID = r"[0-9a-fA-F]{24}"
_PATH = re.compile(rf"^/documents/(?P<did>{_ID})/(?P<wvm>[wvm])/(?P<wvmid>{_ID})/e/(?P<eid>{_ID})/?$")
_HOST = re.compile(r"^(?:[a-z0-9](?:[a-z0-9-]*[a-z0-9])?\.)*onshape\.com$")


class ElementKind(StrEnum):
    UNKNOWN = "unknown"
    PART_STUDIO = "partstudio"
    ASSEMBLY = "assembly"


@dataclass(frozen=True)
class DocRef:
    did: str
    wvm: Wvm  # "w" workspace, "v" version, "m" microversion
    wvmid: str
    eid: str
    host: str | None = None
    """The link's host (cad.onshape.com, or an enterprise subdomain). None for a bare path."""
    kind: ElementKind = ElementKind.UNKNOWN
    """Part Studio or assembly. Deferred: the URL doesn't say, and finding out costs a call."""

    @property
    def immutable(self) -> bool:
        """Version and microversion contents never change, so their responses cache forever."""
        return self.wvm in ("v", "m")

    @property
    def url(self) -> str:
        """The canonical link: lowercase ids, no query string or fragment."""
        host = self.host or "cad.onshape.com"
        return f"https://{host}/documents/{self.did}/{self.wvm}/{self.wvmid}/e/{self.eid}"

    def api_path(self, kind: str, suffix: str = "") -> str:
        """For example api_path("partstudios", "/gltf")."""
        return f"/api/{kind}/d/{self.did}/{self.wvm}/{self.wvmid}/e/{self.eid}{suffix}"

    def describe(self) -> str:
        return f"document {self.did}, {WVM_NAMES[self.wvm]} {self.wvmid}, element {self.eid}"


def parse_link(url: str) -> DocRef:
    text = url.strip().strip("<>").strip()
    if not text:
        raise ValueError("empty link")
    if any(c.isspace() for c in text):
        raise ValueError(f"a link can't contain spaces: {url!r}")
    if "://" in text:
        parts = urlsplit(text)
        if parts.scheme.lower() != "https":
            raise ValueError(f"only https Onshape links are accepted: {url!r}")
    elif text.startswith("/") or text.startswith("documents/"):
        parts = urlsplit("/" + text.lstrip("/"))
    else:
        parts = urlsplit("https://" + text)

    host: str | None = None
    if parts.netloc:
        if parts.username or parts.password or parts.port is not None:
            raise ValueError(f"unexpected user name or port in {url!r}")
        host = (parts.hostname or "").lower()
        if not _HOST.match(host):
            raise ValueError(f"not an Onshape host ({host or 'none'}): {url!r}")

    m = _PATH.match(parts.path)
    if m is None:
        raise ValueError(f"expected /documents/<did>/<w|v|m>/<id>/e/<eid> (24-hex ids) in {url!r}")
    return DocRef(
        did=m["did"].lower(),
        wvm=cast(Wvm, m["wvm"]),
        wvmid=m["wvmid"].lower(),
        eid=m["eid"].lower(),
        host=host,
    )
