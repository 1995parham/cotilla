"""The parts of the login that need no network: the display name from the cached id token."""

import base64
import json

import msal

from cotilla import auth


class FakeCache(msal.SerializableTokenCache):
    def __init__(self, *secrets):
        super().__init__()
        self.items = [{"secret": s} for s in secrets]

    def search(self, credential_type, target=None, query=None, *, now=None):
        return iter(self.items)


def id_token(claims):
    payload = base64.urlsafe_b64encode(json.dumps(claims).encode()).decode().rstrip("=")
    return f"header.{payload}.signature"


def test_cached_name_skips_corrupt_id_tokens():
    cache = FakeCache("no-dots", "a.!!!.b", id_token({"name": "Ada Lovelace"}))
    assert auth._cached_name(cache, {"home_account_id": "x"}) == "Ada Lovelace"


def test_cached_name_without_a_usable_token():
    assert auth._cached_name(FakeCache("broken"), {"home_account_id": "x"}) is None
