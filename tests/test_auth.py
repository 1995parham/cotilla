"""The login with MSAL and authsvc faked: the token, the skype token cache and the device flow."""

import base64
import json
import os
import stat
import subprocess
import sys
import threading
import time
from typing import ClassVar

import msal
import pytest
from msal_extensions.persistence import PersistenceNotFound

from cotilla import auth, cli, config
from cotilla.errors import CotillaError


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


ACCOUNT = {
    "home_account_id": "home",
    "local_account_id": "00000000-0000-4000-8000-000000000001",
    "username": "ada@acme.example",
}


class FakeApp:
    """The parts of msal.PublicClientApplication that cotilla uses, with canned answers."""

    def __init__(self, accounts=(), result=None, flow=None):
        self.accounts = list(accounts)
        self.result = result
        self.flow = flow or {"user_code": "ABCD", "message": "Go to the device login page and enter ABCD"}
        self.scopes: list[list[str]] = []
        self.fresh: list[bool] = []

    def get_accounts(self):
        return self.accounts

    def acquire_token_silent(self, scopes, account):
        self.scopes.append(scopes)
        return self.result

    def initiate_device_flow(self, scopes):
        self.scopes.append(scopes)
        return self.flow

    def acquire_token_by_device_flow(self, flow):
        return self.result


@pytest.fixture
def app(monkeypatch):
    fake = FakeApp()
    cache = FakeCache(id_token({"name": "Ada Example"}))

    def make(fresh=False):
        fake.fresh.append(fresh)
        return fake, cache

    monkeypatch.setattr(auth, "_app", make)
    return fake


@pytest.mark.usefixtures("app")
def test_token_without_an_account_says_not_logged_in():
    with pytest.raises(CotillaError, match="not logged in"):
        auth.token()


def test_token_without_an_access_token_says_not_logged_in(app):
    app.accounts = [ACCOUNT]
    app.result = {}
    with pytest.raises(CotillaError, match="refresh token expired"):
        auth.token()


def test_token_reports_what_msal_refused(app):
    app.accounts = [ACCOUNT]
    app.result = {
        "error": "invalid_grant",
        "error_description": "AADSTS70043: The refresh token has expired.\r\nTrace ID: 0\r\nCorrelation ID: 0",
    }
    with pytest.raises(CotillaError) as e:
        auth.token(auth.CSA_SCOPE)
    assert str(e.value) == (
        f"MSAL refused a token for {auth.CSA_SCOPE}: invalid_grant: "
        "AADSTS70043: The refresh token has expired.; run `cotilla login`"
    )


def test_token_reports_an_msal_error_without_a_description(app):
    app.accounts = [ACCOUNT]
    app.result = {"error": "interaction_required"}
    with pytest.raises(CotillaError, match=r"interaction_required; run `cotilla login`$"):
        auth.token()


def test_token_reports_an_unreachable_authority():
    # no fake app: MSAL's authority discovery meets the network guard
    with pytest.raises(CotillaError, match=r"^MSAL login\.microsoftonline\.com: ConnectionError$"):
        auth.token()


def test_authz_reports_an_unreachable_authsvc(monkeypatch):
    monkeypatch.setattr(auth, "token", lambda: {"access_token": "aad"})
    with pytest.raises(CotillaError, match=r"^POST teams\.microsoft\.com: ConnectionError$"):
        auth.authz()


def test_login_reports_an_unreachable_authority():
    with pytest.raises(CotillaError, match=r"^MSAL login\.microsoftonline\.com: ConnectionError$"):
        auth.login()


def test_token_fills_the_claims_from_the_account(app):
    app.accounts = [ACCOUNT]
    app.result = {"access_token": "aad"}
    got = auth.token(auth.CSA_SCOPE)
    assert got["id_token_claims"] == {
        "oid": "00000000-0000-4000-8000-000000000001",
        "preferred_username": "ada@acme.example",
        "name": "Ada Example",
    }
    assert app.scopes == [[auth.CSA_SCOPE]]


def test_token_keeps_the_claims_it_was_given(app):
    app.accounts = [ACCOUNT]
    app.result = {"access_token": "aad", "id_token_claims": {"oid": "x"}}
    assert auth.token()["id_token_claims"] == {"oid": "x"}


def test_save_writes_a_changed_cache_owner_only():
    cache = msal.SerializableTokenCache()
    cache.has_state_changed = True
    auth._save(cache)
    assert config.TOKEN.exists()
    if os.name == "posix":
        assert stat.S_IMODE(config.TOKEN.stat().st_mode) == 0o600
        assert stat.S_IMODE(config.TOKEN.parent.stat().st_mode) == 0o700


def test_save_leaves_an_unchanged_cache_alone():
    auth._save(msal.SerializableTokenCache())
    assert not config.TOKEN.exists()


def test_authz_raises_on_http_403(monkeypatch, http):
    monkeypatch.setattr(auth, "token", lambda: {"access_token": "aad"})
    http.post(auth.AUTHZ, status=403, body="not licensed")
    with pytest.raises(CotillaError, match="authsvc -> HTTP 403 not licensed"):
        auth.authz()


def test_authz_carries_the_claims(monkeypatch, http):
    monkeypatch.setattr(auth, "token", lambda: {"access_token": "aad", "id_token_claims": {"oid": "o"}})
    http.post(auth.AUTHZ, json={"tokens": {"skypeToken": "s"}})
    assert auth.authz() == {"tokens": {"skypeToken": "s"}, "_claims": {"oid": "o"}}
    assert http.calls[0].request.headers["Authorization"] == "Bearer aad"


def write_skype(**over):
    config.STATE.mkdir(parents=True, exist_ok=True)
    s = {"token": "cached", "expires": time.time() + 3600, "chat": "https://x", "nss": "", **over}
    config.SKYPE.write_text(json.dumps({k: v for k, v in s.items() if v is not None}))


AUTHZ_REPLY = {
    "tokens": {"skypeToken": "fresh", "expiresIn": 86400},
    "regionGtms": {
        "chatService": "https://emea.ng.msg.teams.microsoft.com/",
        "userIntelligenceService": "https://teams.microsoft.com/api/mt/part/emea-02/",
    },
    "_claims": {"oid": "o", "name": "Ada Example", "preferred_username": "ada@acme.example"},
}


@pytest.fixture
def authz(monkeypatch):
    calls: list[int] = []

    def fake():
        calls.append(1)
        return AUTHZ_REPLY

    monkeypatch.setattr(auth, "authz", fake)
    return calls


def test_skype_uses_a_fresh_cache(authz):
    write_skype()
    assert auth.skype()["token"] == "cached"
    assert authz == []


@pytest.mark.parametrize(
    "cached",
    [None, {"expires": time.time() + 60}, {"nss": None}],
    ids=["no cache", "near expiry", "no nss"],
)
def test_skype_refreshes(authz, cached):
    if cached is not None:
        write_skype(**cached)
    s = auth.skype()
    assert authz == [1]
    assert s["token"] == "fresh"
    assert s["chat"] == "https://emea.ng.msg.teams.microsoft.com"
    assert s["nss"] == "https://teams.microsoft.com/api/mt/part/emea-02"
    assert (s["me"], s["name"], s["upn"]) == ("8:orgid:o", "Ada Example", "ada@acme.example")
    assert s["expires"] > time.time() + 86000
    assert json.loads(config.SKYPE.read_text()) == s
    if os.name == "posix":
        assert stat.S_IMODE(config.SKYPE.stat().st_mode) == 0o600
    if os.name == "posix" and cached is None:
        assert stat.S_IMODE(config.SKYPE.parent.stat().st_mode) == 0o700


@pytest.mark.parametrize("text", ["", '{"token": "half', "[]", "\x00\xff"], ids=["empty", "cut", "list", "binary"])
def test_corrupt_skype_json_refetches(authz, text):
    config.STATE.mkdir(parents=True, exist_ok=True)
    config.SKYPE.write_bytes(text.encode("latin-1"))
    assert auth.skype()["token"] == "fresh"
    assert authz == [1]
    assert json.loads(config.SKYPE.read_text())["token"] == "fresh"


def test_region_from_authz(monkeypatch):
    reply = {**AUTHZ_REPLY, "region": "apac"}
    monkeypatch.setattr(auth, "authz", lambda: reply)
    assert auth.skype()["region"] == "apac"
    assert json.loads(config.SKYPE.read_text())["region"] == "apac"


def test_skype_falls_back_to_the_region(monkeypatch):
    reply = {"tokens": {"skypeToken": "t"}, "region": "amer", "_claims": {}}
    monkeypatch.setattr(auth, "authz", lambda: reply)
    s = auth.skype()
    assert s["chat"] == "https://amer.ng.msg.teams.microsoft.com"
    assert (s["nss"], s["me"]) == ("", None)


def write_old_login():
    write_skype()
    config.TOKEN.parent.mkdir(parents=True, exist_ok=True)
    config.TOKEN.write_text('{"old": "login"}')


def test_login_replaces_the_token_drops_the_skype_cache_and_returns_the_user(app, capsys):
    write_old_login()
    app.result = {"access_token": "aad", "id_token_claims": {"preferred_username": "ada@acme.example"}}
    assert auth.login() == "ada@acme.example"
    assert app.fresh == [True]
    assert not config.SKYPE.exists()
    assert "old" not in json.loads(config.TOKEN.read_text())
    if os.name == "posix":
        assert stat.S_IMODE(config.TOKEN.stat().st_mode) == 0o600
    assert "enter ABCD" in capsys.readouterr().out
    assert app.scopes == [[auth.SKYPE_SCOPE]]


@pytest.mark.parametrize(
    ("flow", "result", "message"),
    [
        ({"error": "invalid_client"}, None, "device flow failed"),
        (None, {"error": "authorization_declined"}, "login failed: authorization_declined"),
        (None, {"error": "expired_token", "error_description": "the code expired"}, "the code expired"),
    ],
    ids=["no flow", "declined", "expired"],
)
def test_login_failure_keeps_old_token(app, flow, result, message):
    write_old_login()
    if flow is not None:
        app.flow = flow
    app.result = result
    with pytest.raises(CotillaError, match=message):
        auth.login()
    assert json.loads(config.TOKEN.read_text()) == {"old": "login"}
    assert config.SKYPE.exists()


def test_login_keeps_old_token_when_the_flow_is_cut(app):
    write_old_login()

    def cut(_flow):
        raise KeyboardInterrupt

    app.acquire_token_by_device_flow = cut
    with pytest.raises(KeyboardInterrupt):
        auth.login()
    assert json.loads(config.TOKEN.read_text()) == {"old": "login"}
    assert config.SKYPE.exists()


def test_a_fresh_app_ignores_the_saved_cache(monkeypatch):
    config.TOKEN.parent.mkdir(parents=True, exist_ok=True)
    config.TOKEN.write_text("not json")
    made: list[dict] = []
    monkeypatch.setattr(auth.msal, "PublicClientApplication", lambda *a, **kw: made.append({"args": a, **kw}))
    _, cache = auth._app(fresh=True)
    assert made[0]["args"] == (auth.CLIENT_ID,)
    assert made[0]["token_cache"] is cache
    assert made[0]["authority"] == "https://login.microsoftonline.com/organizations"


def test_parallel_token_calls_serialise(app):
    """While one thread refreshes, a second one waits for it instead of refreshing beside it."""
    app.accounts = [ACCOUNT]
    app.result = {"access_token": "aad", "id_token_claims": {"oid": "o"}}
    inside = threading.Event()
    second = threading.Event()
    active: list[int] = []
    peak: list[int] = []
    silent = app.acquire_token_silent

    def slow(scopes, account):
        active.append(1)
        peak.append(len(active))
        inside.set()
        second.wait(1)  # the other thread has started and would run now if nothing held it
        threading.Event().wait(0.05)
        active.pop()
        return silent(scopes, account)

    app.acquire_token_silent = slow
    first = threading.Thread(target=auth.token)
    first.start()
    assert inside.wait(1)
    other = threading.Thread(target=lambda: (second.set(), auth.token()))
    other.start()
    first.join(2)
    other.join(2)
    assert len(app.scopes) == 2
    assert max(peak) == 1


def test_parallel_skype_calls_fetch_once(monkeypatch):
    """Two threads that find no skype token ask authsvc once: the second reads what the first wrote."""
    calls: list[int] = []
    started = threading.Event()

    def slow_authz():
        calls.append(1)
        started.set()
        threading.Event().wait(0.05)
        return AUTHZ_REPLY

    monkeypatch.setattr(auth, "authz", slow_authz)
    got: list[str] = []
    threads = [threading.Thread(target=lambda: got.append(auth.skype()["token"])) for _ in range(2)]
    threads[0].start()
    assert started.wait(1)
    threads[1].start()
    for t in threads:
        t.join(2)
    assert calls == [1]
    assert got == ["fresh", "fresh"]


@pytest.mark.parametrize("text", ['{"AccessToken": ', "\x00\xff", "[1, 2"], ids=["cut", "binary", "list"])
def test_a_corrupt_token_cache_asks_for_a_login(text):
    config.TOKEN.parent.mkdir(parents=True, exist_ok=True)
    config.TOKEN.write_bytes(text.encode("latin-1"))
    with pytest.raises(CotillaError, match=r"the token cache cannot be read; run `cotilla login`$"):
        auth.token()


def test_login_works_over_a_corrupt_token_cache(app):
    config.TOKEN.parent.mkdir(parents=True, exist_ok=True)
    config.TOKEN.write_text("not json")
    app.result = {"access_token": "aad", "id_token_claims": {"preferred_username": "ada@acme.example"}}
    assert auth.login() == "ada@acme.example"
    assert isinstance(json.loads(config.TOKEN.read_text()), dict)


class KeychainRefusedError(OSError):
    """What msal-extensions raises when macOS refuses; the user pressed Deny."""

    exit_status = -128


class FakeKeychain:
    """The Keychain items of cotilla, in memory."""

    items: ClassVar[dict[str, str]] = {}

    def __init__(self, account):
        self.account = account

    def load(self):
        if self.account not in self.items:
            raise PersistenceNotFound(location=self.account)
        return self.items[self.account]

    def save(self, content):
        self.items[self.account] = content


@pytest.fixture
def keychain(monkeypatch):
    """COTILLA_KEYCHAIN on, with the Keychain faked and `security` recorded instead of run."""
    monkeypatch.setattr(config, "KEYCHAIN", True)
    monkeypatch.setattr(auth.sys, "platform", "darwin")
    monkeypatch.setattr(FakeKeychain, "items", {})
    monkeypatch.setattr(auth, "_keychain", FakeKeychain)
    monkeypatch.setattr(auth.msal, "PublicClientApplication", lambda *_a, **_kw: None)
    ran: list[list[str]] = []

    def security(argv, **_):
        ran.append(argv)
        found = FakeKeychain.items.pop(argv[-1], None) is not None
        return subprocess.CompletedProcess(argv, 0 if found else auth.SECURITY_NOT_FOUND)

    monkeypatch.setattr(auth.subprocess, "run", security)
    return ran


@pytest.mark.usefixtures("keychain")
def test_keychain_save_writes_the_keychain_not_the_file():
    cache = msal.SerializableTokenCache()
    cache.has_state_changed = True
    auth._save(cache)
    assert json.loads(FakeKeychain.items[config.keychain_account()]) is not None
    assert not config.TOKEN.exists()


@pytest.mark.usefixtures("keychain")
def test_keychain_app_reads_the_saved_login(monkeypatch):
    FakeKeychain.items[config.keychain_account()] = '{"AccessToken": {}}'
    read: list[str] = []
    monkeypatch.setattr(msal.SerializableTokenCache, "deserialize", lambda _self, text: read.append(text))
    auth._app()
    assert read == ['{"AccessToken": {}}']


@pytest.mark.usefixtures("keychain")
def test_keychain_without_a_login_starts_empty(monkeypatch):
    read: list[str] = []
    monkeypatch.setattr(msal.SerializableTokenCache, "deserialize", lambda _self, text: read.append(text))
    auth._app()
    assert read == []


@pytest.mark.usefixtures("keychain")
def test_keychain_names_itself_when_the_cache_is_corrupt():
    FakeKeychain.items[config.keychain_account()] = "not json"
    with pytest.raises(CotillaError, match=f"Keychain cotilla/{config.keychain_account()}"):
        auth._app()


@pytest.mark.usefixtures("keychain")
def test_keychain_login_saves_to_the_keychain(app):
    app.result = {"access_token": "aad", "id_token_claims": {"preferred_username": "ada@acme.example"}}
    config.TOKEN.parent.mkdir(parents=True, exist_ok=True)
    config.TOKEN.write_text("the old login in plain text")
    auth.login()
    assert config.keychain_account() in FakeKeychain.items
    assert not config.TOKEN.exists()


def test_keychain_account_follows_the_profile(monkeypatch):
    monkeypatch.setattr(config, "PROFILE", "work")
    assert config.keychain_account() == "token-work"


def test_forget_login_deletes_the_keychain_item(keychain):
    auth.forget_login()
    assert keychain == [
        ["/usr/bin/security", "delete-generic-password", "-s", "cotilla", "-a", config.keychain_account()]
    ]


def test_forget_login_without_keychain_runs_nothing(monkeypatch):
    ran: list[list[str]] = []
    monkeypatch.setattr(auth.subprocess, "run", lambda argv, **_: ran.append(argv))
    config.TOKEN.parent.mkdir(parents=True, exist_ok=True)
    config.TOKEN.write_text("{}")
    auth.forget_login()
    assert not config.TOKEN.exists()
    assert ran == []


def test_keychain_refused_off_macos(monkeypatch):
    monkeypatch.setattr(config, "KEYCHAIN", True)
    monkeypatch.setattr(auth.sys, "platform", "linux")
    with pytest.raises(CotillaError, match="needs the macOS Keychain"):
        auth._app()


@pytest.mark.usefixtures("keychain")
def test_keychain_login_keeps_the_old_file_when_the_save_is_refused(app, monkeypatch):
    app.result = {"access_token": "aad"}
    config.TOKEN.parent.mkdir(parents=True, exist_ok=True)
    config.TOKEN.write_text("the old login")
    monkeypatch.setattr(FakeKeychain, "save", _refuse)
    with pytest.raises(CotillaError, match="macOS refused access"):
        auth.login()
    assert config.TOKEN.read_text() == "the old login"


def _refuse(*_):
    raise KeychainRefusedError


@pytest.mark.usefixtures("keychain")
def test_keychain_refusal_is_a_readable_error(monkeypatch):
    monkeypatch.setattr(FakeKeychain, "load", _refuse)
    with pytest.raises(CotillaError, match=r"macOS refused access \(status -128\)"):
        auth._app()


@pytest.mark.usefixtures("keychain")
def test_keychain_failure_is_not_called_a_refusal(monkeypatch):
    def broken(*_):
        error = KeychainRefusedError()
        error.exit_status = -67701
        raise error

    monkeypatch.setattr(FakeKeychain, "load", broken)
    with pytest.raises(CotillaError, match=r"the Keychain failed \(status -67701") as failed:
        auth._app()
    assert "refused" not in str(failed.value)


@pytest.mark.usefixtures("keychain")
def test_keychain_keeps_the_skype_token_out_of_the_file(monkeypatch):
    data = {"tokens": {"skypeToken": "fresh", "expiresIn": 3600}, "_claims": {}}
    asked: list[int] = []
    monkeypatch.setattr(auth, "authz", lambda: asked.append(1) or data)
    config.SKYPE.parent.mkdir(parents=True, exist_ok=True)
    config.SKYPE.write_text("{}")
    assert auth.skype()["token"] == "fresh"
    assert auth.skype()["token"] == "fresh"
    assert len(asked) == 1
    assert json.loads(FakeKeychain.items[config.keychain_account("skype")])["token"] == "fresh"
    assert not config.SKYPE.exists()
    auth.forget_skype()
    assert FakeKeychain.items == {}


@pytest.mark.usefixtures("keychain")
def test_logout_fails_when_a_keychain_item_stays(monkeypatch):
    ran: list[str] = []

    def locked(argv, **_):
        ran.append(argv[-1])
        return subprocess.CompletedProcess(argv, 36)

    monkeypatch.setattr(auth.subprocess, "run", locked)
    with pytest.raises(CotillaError, match="was not deleted"):
        cli.run(cli.build_parser().parse_args(["logout"]))
    assert ran == [config.keychain_account(), config.keychain_account("skype")]


@pytest.mark.skipif(sys.platform != "darwin", reason="needs the Security framework")
def test_keychain_item_has_the_service_and_the_account():
    item = auth._keychain("token-test")
    assert (item._service_name, item._account_name) == ("cotilla", "token-test")
