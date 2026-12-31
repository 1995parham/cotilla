"""The login: MSAL with the Teams desktop public client, then the skype token from authsvc.

The MSAL token cache holds the refresh token for the whole account. It is the file config.TOKEN,
and the skype token, with the regional service URLs, is cached in config.SKYPE until near expiry.
With config.KEYCHAIN both are generic passwords in the macOS Keychain instead. The files are written
atomically and owner-only, and one lock keeps the threads of one process from refreshing the
caches at the same time.
"""

import base64
import functools
import json
import subprocess
import sys
import threading
import time
from collections.abc import Callable, Generator
from contextlib import contextmanager
from pathlib import Path

import msal
import requests

from cotilla import config
from cotilla.errors import CotillaError, network

CLIENT_ID = "1fec8e78-bce4-4aaf-ab1b-5451cc387264"  # Microsoft Teams desktop (public client)
SKYPE_SCOPE = "https://api.spaces.skype.com/.default"
CSA_SCOPE = "https://chatsvcagg.teams.microsoft.com/.default"
UIS_SCOPE = "https://uis.teams.microsoft.com/.default"
AUTHZ = "https://teams.microsoft.com/api/authsvc/v1.0/authz"
SECURITY_NOT_FOUND = 44  # the exit status of `security` when there is no such item
# the user denied it, a wrong password, no session to ask in
KEYCHAIN_REFUSED = frozenset({-128, -25293, -25308})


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


def _keychain(account: str):
    """The Keychain item `account` of cotilla; macOS only."""
    if sys.platform != "darwin":
        raise CotillaError("COTILLA_KEYCHAIN needs the macOS Keychain; unset it to keep the login in COTILLA_TOKEN")
    from cotilla.keychain import Item  # noqa: PLC0415 - it loads the Security framework

    signal = config.STATE / f"keychain-{account}.signal"
    signal.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    return Item(signal, config.KEYCHAIN_SERVICE, account)


@contextmanager
def _keychain_errors(account: str) -> Generator[None]:
    """Raise a Keychain error as a CotillaError with its status; only a refusal says that access was refused."""
    try:
        yield
    except OSError as e:
        status = getattr(e, "exit_status", None) or e
        why = (
            f"macOS refused access (status {status}); unlock the login keychain and allow the access"
            if status in KEYCHAIN_REFUSED
            else f"the Keychain failed (status {status}; `security error {status}` explains it); "
            "restart cotilla or its MCP server"
        )
        raise CotillaError(f"Keychain {config.KEYCHAIN_SERVICE}/{account}: {why}") from e


def _where() -> str:
    """Where the token cache lives, for a message."""
    return f"Keychain {config.KEYCHAIN_SERVICE}/{config.keychain_account()}" if config.KEYCHAIN else str(config.TOKEN)


def _read_secret(path: Path, account: str) -> str | None:
    """The secret in the file `path`, or with config.KEYCHAIN in the item `account`; None when there is none."""
    if not config.KEYCHAIN:
        return path.read_text() if path.exists() else None
    from msal_extensions.persistence import PersistenceNotFound  # noqa: PLC0415 - see _keychain

    # PersistenceNotFound is an OSError too, so it is caught inside the guard
    with _keychain_errors(account):
        try:
            return _keychain(account).load() or None
        except PersistenceNotFound:
            return None


def _write_secret(path: Path, account: str, text: str) -> None:
    if config.KEYCHAIN:
        with _keychain_errors(account):
            _keychain(account).save(text)
    else:
        config.write_private(path, text)


def _forget_secret(path: Path, account: str) -> None:
    """Remove the file, and with config.KEYCHAIN the Keychain item; an item that stays is an error, never silent."""
    path.unlink(missing_ok=True)
    if not config.KEYCHAIN or sys.platform != "darwin":
        return
    # nothing secret is on the command line
    done = subprocess.run(  # noqa: S603
        ["/usr/bin/security", "delete-generic-password", "-s", config.KEYCHAIN_SERVICE, "-a", account],
        check=False,
        capture_output=True,
    )
    if done.returncode not in {0, SECURITY_NOT_FOUND}:
        raise CotillaError(
            f"Keychain {config.KEYCHAIN_SERVICE}/{account} was not deleted (`security` exited {done.returncode}): "
            "unlock the login keychain and try again, or delete the item in Keychain Access"
        )


def forget_login() -> None:
    """Remove the saved token cache, from the Keychain too when config.KEYCHAIN is set."""
    _forget_secret(config.TOKEN, config.keychain_account())


@_locked
def forget_skype() -> None:
    """Remove the cached skype token, so the next `skype()` gets a new one."""
    _forget_secret(config.SKYPE, config.keychain_account("skype"))


def _app(fresh: bool = False) -> tuple[msal.PublicClientApplication, msal.SerializableTokenCache]:
    """The MSAL app on the saved token cache, or on an empty one in memory when `fresh`."""
    cache = msal.SerializableTokenCache()
    if not fresh:
        try:
            saved = _read_secret(config.TOKEN, config.keychain_account())
            if saved is not None:
                cache.deserialize(saved)
        except ValueError as e:
            raise CotillaError(f"{_where()}: the token cache cannot be read; run `cotilla login`") from e
    app = msal.PublicClientApplication(CLIENT_ID, authority=_authority(), token_cache=cache)
    return app, cache


def _save(cache: msal.SerializableTokenCache) -> None:
    if cache.has_state_changed:
        _write_secret(config.TOKEN, config.keychain_account(), cache.serialize())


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
    """The cached skype token, or None when there is none or it cannot be read as an object."""
    try:
        s = json.loads(_read_secret(config.SKYPE, config.keychain_account("skype")) or "null")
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
    _write_secret(config.SKYPE, config.keychain_account("skype"), json.dumps(s, indent=2) + "\n")
    if config.KEYCHAIN:
        config.SKYPE.unlink(missing_ok=True)  # the plain copy from before the setting was on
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
    _write_secret(config.TOKEN, config.keychain_account(), cache.serialize())
    if config.KEYCHAIN:
        config.TOKEN.unlink(missing_ok=True)  # the login this one replaces must not stay behind in plain text
    forget_skype()
    return result.get("id_token_claims", {}).get("preferred_username", "?")
