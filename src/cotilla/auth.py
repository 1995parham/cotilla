"""The login: MSAL with the Teams desktop public client, then the skype token from authsvc.

The MSAL token cache (config.TOKEN) holds the refresh token for the whole account. The skype
token and the regional service URLs are cached in config.SKYPE until near expiry. Both files are
written atomically and owner-only, and one lock keeps the threads of one process from refreshing
them at the same time.
"""

import base64
import functools
import json
import threading
import time
from collections.abc import Callable

import msal
import requests

from cotilla import config
from cotilla.errors import CotillaError, network

CLIENT_ID = "1fec8e78-bce4-4aaf-ab1b-5451cc387264"  # Microsoft Teams desktop (public client)
SKYPE_SCOPE = "https://api.spaces.skype.com/.default"
CSA_SCOPE = "https://chatsvcagg.teams.microsoft.com/.default"
UIS_SCOPE = "https://uis.teams.microsoft.com/.default"
AUTHZ = "https://teams.microsoft.com/api/authsvc/v1.0/authz"


# One lock for the caches: the MCP server runs each tool call in a worker thread, so two calls can
# refresh at once. It is reentrant because skype() asks token() through authz().
_LOCK = threading.RLock()


def _locked[**P, R](fn: Callable[P, R]) -> Callable[P, R]:
    """Run `fn` holding the cache lock, so one thread at a time reads, refreshes and writes the caches."""

    @functools.wraps(fn)
    def run(*args: P.args, **kwargs: P.kwargs) -> R:
        with _LOCK:
            return fn(*args, **kwargs)

    return run


def _authority() -> str:
    return f"https://login.microsoftonline.com/{config.TENANT}"


def _app(fresh: bool = False) -> tuple[msal.PublicClientApplication, msal.SerializableTokenCache]:
    """The MSAL app on the saved token cache, or on an empty one in memory when `fresh`."""
    cache = msal.SerializableTokenCache()
    if not fresh and config.TOKEN.exists():
        try:
            cache.deserialize(config.TOKEN.read_text())
        except ValueError as e:
            raise CotillaError(f"{config.TOKEN}: the token cache cannot be read; run `cotilla login`") from e
    app = msal.PublicClientApplication(CLIENT_ID, authority=_authority(), token_cache=cache)
    return app, cache


def _save(cache: msal.SerializableTokenCache) -> None:
    if cache.has_state_changed:
        config.write_private(config.TOKEN, cache.serialize())


@_locked
def token(scope: str = SKYPE_SCOPE) -> dict:
    """An access token for one resource, from the cached login, with the account's identity claims.

    A silent refresh does not always return id_token_claims, so they fall back to the cached account.
    When MSAL refuses the refresh, its error code, the first line of its description and the scope are
    in the message.
    """
    with network("MSAL", _authority()):
        app, cache = _app()
        accounts = app.get_accounts()
        result = app.acquire_token_silent([scope], account=accounts[0]) if accounts else None
    _save(cache)
    if result and "error" in result and "access_token" not in result:
        detail = (result.get("error_description") or "").strip().splitlines()
        raise CotillaError(
            f"MSAL refused a token for {scope}: {result['error']}"
            + (f": {detail[0]}" if detail else "")
            + "; run `cotilla login`"
        )
    if not result or "access_token" not in result:
        raise CotillaError("not logged in, or the refresh token expired: run `cotilla login`")
    if not result.get("id_token_claims"):
        acct = accounts[0]
        result["id_token_claims"] = {
            "oid": acct.get("local_account_id"),
            "preferred_username": acct.get("username"),
            "name": (acct.get("id_token_claims") or {}).get("name") or _cached_name(cache, acct),
        }
    return result


def _cached_name(cache: msal.SerializableTokenCache, account: dict) -> str | None:
    """The display name from the cached id token of this account, if any."""
    for it in cache.search(
        msal.TokenCache.CredentialType.ID_TOKEN, query={"home_account_id": account.get("home_account_id")}
    ):
        try:
            payload = it["secret"].split(".")[1]
            return json.loads(base64.urlsafe_b64decode(payload + "=" * (-len(payload) % 4))).get("name")
        except (KeyError, IndexError, ValueError):
            continue
    return None


def authz() -> dict:
    aad = token()
    with network("POST", AUTHZ):
        r = requests.post(AUTHZ, headers={"Authorization": f"Bearer {aad['access_token']}"}, json={}, timeout=60)
    if r.status_code >= 400:
        raise CotillaError(f"authsvc -> HTTP {r.status_code} {r.text[:300]}")
    return {**r.json(), "_claims": aad.get("id_token_claims") or {}}


def _cached_skype() -> dict | None:
    """The cached skype token, or None when there is none or the file cannot be read as an object."""
    try:
        s = json.loads(config.SKYPE.read_text())
    except (OSError, ValueError):
        return None
    return s if isinstance(s, dict) else None


@_locked
def skype() -> dict:
    """{token, chat, nss, region, me, name, upn}: the skype token and regional services, cached until near expiry."""
    s = _cached_skype()
    if s and s.get("expires", 0) > time.time() + 300 and "nss" in s:
        return s
    data = authz()
    gtms = data.get("regionGtms") or {}
    claims = data["_claims"]
    s = {
        "token": data["tokens"]["skypeToken"],
        "expires": time.time() + int(data["tokens"].get("expiresIn", 3600)),
        "chat": (gtms.get("chatService") or f"https://{data.get('region', 'emea')}.ng.msg.teams.microsoft.com").rstrip(
            "/"
        ),
        "nss": (gtms.get("userIntelligenceService") or "").rstrip("/"),
        "region": data.get("region"),
        "me": f"8:orgid:{claims['oid']}" if claims.get("oid") else None,
        "name": claims.get("name"),
        "upn": claims.get("preferred_username"),
    }
    config.write_private(config.SKYPE, json.dumps(s, indent=2) + "\n")
    return s


@_locked
def login() -> str:
    """Sign in with the device code; the saved login is replaced only once the new one has succeeded."""
    with network("MSAL", _authority()):
        app, cache = _app(fresh=True)
        flow = app.initiate_device_flow(scopes=[SKYPE_SCOPE])
    if "user_code" not in flow:
        raise CotillaError(f"device flow failed: {json.dumps(flow)}")
    print(flow["message"], flush=True)  # noqa: T201 - the device code the user types in the browser
    with network("MSAL", _authority()):
        result = app.acquire_token_by_device_flow(flow)
    if "access_token" not in result:
        raise CotillaError(f"login failed: {result.get('error')}: {result.get('error_description')}")
    config.write_private(config.TOKEN, cache.serialize())
    config.SKYPE.unlink(missing_ok=True)
    return result.get("id_token_claims", {}).get("preferred_username", "?")
