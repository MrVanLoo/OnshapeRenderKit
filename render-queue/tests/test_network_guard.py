"""The conftest guard must stop any test that reaches for the network."""

from __future__ import annotations

import socket
import urllib.request

import pytest
from conftest import NetworkBlocked


def test_socket_connect_is_blocked() -> None:
    s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    try:
        with pytest.raises(NetworkBlocked):
            s.connect(("192.0.2.1", 443))
    finally:
        s.close()


def test_urllib_is_blocked() -> None:
    with pytest.raises(NetworkBlocked):
        urllib.request.urlopen("https://cad.onshape.com/api/documents", timeout=1)
