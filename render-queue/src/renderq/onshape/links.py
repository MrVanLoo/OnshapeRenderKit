"""Parse Onshape document links. Pure string work, no API calls."""

from __future__ import annotations

import re
from dataclasses import dataclass
from urllib.parse import urlparse

_LINK = re.compile(
    r"^/documents/(?P<did>[0-9a-fA-F]{24})/(?P<wvm>[wvm])/(?P<wvmid>[0-9a-fA-F]{24})/e/(?P<eid>[0-9a-fA-F]{24})/?$"
)


@dataclass(frozen=True)
class DocRef:
    did: str
    wvm: str  # "w" workspace, "v" version, "m" microversion
    wvmid: str
    eid: str
    host: str

    @property
    def immutable(self) -> bool:
        """Version and microversion contents never change, so their responses cache forever."""
        return self.wvm in ("v", "m")

    def api_path(self, kind: str, suffix: str = "") -> str:
        """For example api_path("partstudios", "/gltf")."""
        return f"/api/{kind}/d/{self.did}/{self.wvm}/{self.wvmid}/e/{self.eid}{suffix}"


def parse_link(url: str) -> DocRef:
    u = urlparse(url.strip())
    if u.scheme != "https" or not u.hostname or not u.hostname.endswith("onshape.com"):
        raise ValueError(f"not an Onshape https link: {url!r}")
    m = _LINK.match(u.path)
    if m is None:
        raise ValueError(f"expected /documents/<did>/<w|v|m>/<id>/e/<eid> in {url!r}")
    return DocRef(m["did"].lower(), m["wvm"], m["wvmid"].lower(), m["eid"].lower(), u.hostname)
