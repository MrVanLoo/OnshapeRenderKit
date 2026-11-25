"""Onshape API keys in the macOS Keychain, through keyring.

Storage format
--------------
- keyring service: ``renderkit-onshape`` (CLAUDE.md).
- keyring username: a profile name. ``default`` is Bill's development key. Spike S7 may add one
  profile per classroom (for example ``class-period3``); `api.key_profile` in config.toml picks one.
- password: a JSON object, so the access key, secret key, and (optionally) the base URL stay
  together in one Keychain item::

      {"accessKey": "...", "secretKey": "...", "baseUrl": "https://cad.onshape.com"}

`renderq keys set` writes it from hidden prompts. Nothing in renderq prints, logs, or puts these
values in an exception message; `ApiKeys.__repr__` masks them.
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field

import keyring

KEYRING_SERVICE = "renderkit-onshape"


class MissingKeyError(LookupError):
    """No usable key in the keyring. The message never contains key material."""


@dataclass(frozen=True)
class ApiKeys:
    access_key: str = field(repr=False)
    secret_key: str = field(repr=False)
    base_url: str | None = None

    def __repr__(self) -> str:
        return f"ApiKeys(access_key=***{self.access_key[-2:] if len(self.access_key) > 8 else ''}, secret_key=***)"

    __str__ = __repr__

    def to_json(self) -> str:
        data = {"accessKey": self.access_key, "secretKey": self.secret_key}
        if self.base_url:
            data["baseUrl"] = self.base_url
        return json.dumps(data)

    @classmethod
    def from_json(cls, raw: str) -> ApiKeys:
        try:
            data = json.loads(raw)
            return cls(str(data["accessKey"]), str(data["secretKey"]), data.get("baseUrl"))
        except (ValueError, KeyError, TypeError):
            raise MissingKeyError("the keyring entry is not the expected JSON (see renderq/onshape/keys.py)") from None


def has_keys(profile: str = "default") -> bool:
    return keyring.get_password(KEYRING_SERVICE, profile) is not None


def load_keys(profile: str = "default") -> ApiKeys:
    raw = keyring.get_password(KEYRING_SERVICE, profile)
    if raw is None:
        raise MissingKeyError(f"no Onshape key in keyring {KEYRING_SERVICE!r} for profile {profile!r}")
    return ApiKeys.from_json(raw)


def store_keys(keys: ApiKeys, profile: str = "default") -> None:
    keyring.set_password(KEYRING_SERVICE, profile, keys.to_json())


def delete_keys(profile: str = "default") -> None:
    keyring.delete_password(KEYRING_SERVICE, profile)
