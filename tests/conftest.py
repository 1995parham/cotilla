"""Fixtures every test gets: no test may touch the real account, the real home folder or the network."""

import json
import threading
import time
from collections.abc import Iterator
from typing import Any

import pytest
import responses

from cotilla import client, config, ops
from cotilla.client import Teams
from cotilla.errors import CotillaError

CHAT = "https://emea.ng.msg.teams.microsoft.com"
NSS = "https://teams.microsoft.com/api/mt/part/emea-02"
ME = "8:orgid:me"

ENV = (
    "COTILLA_PROFILE",
    "COTILLA_TOKEN",
    "COTILLA_ALIASES",
    "COTILLA_GROUPS",
    "COTILLA_TENANT",
    "COTILLA_UPLOAD_DIR",
    "COTILLA_READONLY",
    "COTILLA_EXPERIMENTAL",
    "COTILLA_WORKERS",
    "COTILLA_KEYCHAIN",
)


@pytest.fixture(autouse=True)
def isolate(tmp_path, monkeypatch):
    """Point every cotilla path at a temporary home.

    config computes its paths at import time, so the environment alone is not enough: the module
    attributes are patched too, and the other modules read them at call time. The environment is set
    for what a test runs in a subprocess.
    """
    home = tmp_path / "home"
    conf = home / ".config"
    state = home / ".local" / "state"
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("XDG_CONFIG_HOME", str(conf))
    monkeypatch.setenv("XDG_STATE_HOME", str(state))
    for name in ENV:
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setattr(config, "CONFIG", conf / "cotilla")
    monkeypatch.setattr(config, "STATE", state / "cotilla")
    monkeypatch.setattr(config, "TOKEN", conf / "cotilla" / "token.json")
    monkeypatch.setattr(config, "ALIASES", conf / "cotilla" / "aliases.json")
    monkeypatch.setattr(config, "GROUPS", conf / "cotilla" / "groups.json")
    monkeypatch.setattr(config, "PROFILE", "")
    monkeypatch.setattr(config, "SKYPE", state / "cotilla" / "skype-test.json")
    monkeypatch.setattr(config, "LEGACY_SKYPE", state / "cotilla" / "skype.json")
    monkeypatch.setattr(config, "TENANT", "organizations")
    monkeypatch.setattr(config, "UPLOAD_DIR", None)
    monkeypatch.setattr(config, "READONLY", False)
    monkeypatch.setattr(config, "EXPERIMENTAL", False)
    monkeypatch.setattr(config, "KEYCHAIN", False)
    monkeypatch.setattr(config, "WORKERS", config.DEFAULT_WORKERS)
    monkeypatch.setattr(ops, "_NAMELESS", set())
    return home


@pytest.fixture(autouse=True)
def http():
    """Refuse every HTTP request that a test did not register: it raises requests' ConnectionError.

    A test that expects calls registers them on this fixture (`http.get(url, json=...)`) and reads
    what was sent from `http.calls`.
    """
    with responses.RequestsMock(assert_all_requests_are_fired=False) as mock:
        yield mock


@pytest.fixture(autouse=True)
def sleeps(monkeypatch) -> list[float]:
    """Record the waits of cotilla.client instead of sleeping: the AMS polling and the retries."""
    waits: list[float] = []
    monkeypatch.setattr(client.time, "sleep", waits.append)
    return waits


def skype_cache(**over: Any) -> dict:
    """A skype.json as cotilla writes it, fresh for an hour."""
    return {
        "token": "skype-token",
        "expires": time.time() + 3600,
        "chat": CHAT,
        "nss": NSS,
        "me": ME,
        "name": "Me",
        "upn": "me@acme.example",
        **over,
    }


@pytest.fixture
def experimental(monkeypatch) -> None:
    """Turn on the routes behind COTILLA_EXPERIMENTAL."""
    monkeypatch.setattr(config, "EXPERIMENTAL", True)


@pytest.fixture
def teams() -> Teams:
    """A real Teams session on a fresh cached skype token: its requests go to the `http` fixture."""
    config.STATE.mkdir(parents=True, exist_ok=True)
    config.SKYPE.write_text(json.dumps(skype_cache()))
    return Teams()


class RecordingTeams:
    """A fake Teams session for the operations: reads come from the given data, writes go to `calls`.

    Each write appends `(method name, *arguments)`, so a test can assert exactly what would be sent.
    """

    def __init__(
        self,
        conversations: list[dict] | None = None,
        messages: dict[str, list[dict]] | None = None,
        folders: dict | None = None,
        channels: dict[str, dict] | None = None,
    ) -> None:
        self.sk = skype_cache()
        self.region = "emea"
        self.calls: list[tuple] = []
        self.read_messages = 0  # how many messages pages() gave
        self._count = threading.Lock()  # several threads read through one session
        self.fetched: list[tuple[str, str]] = []  # the messages message() was asked for
        self._conversations = conversations or []
        self._messages = messages or {}
        self._folders = folders or {"folderHierarchyVersion": 1, "conversationFolders": []}
        self._channels = channels or {}
        self.rosters: dict[str, list[str]] = {}  # the members() of each thread; others fail
        self.images: dict[str, tuple[bytes, str]] = {}  # what ams_get returns for each URL; others fail
        self.downloaded: list[str] = []  # the URLs ams_get was asked for

    # reads

    def conversations(self, limit: int) -> list[dict]:
        return self._conversations[:limit]

    def messages(self, conv: str, limit: int, since: str | None) -> list[dict]:
        msgs = [m for m in self._messages.get(conv, []) if not since or m.get("originalarrivaltime", "") >= since]
        return msgs[-limit:]

    def pages(self, conv: str, since: str | None) -> Iterator[dict]:
        for m in reversed(self.messages(conv, len(self._messages.get(conv, [])), since)):
            with self._count:
                self.read_messages += 1
            yield m

    def message(self, conv: str, message: str) -> dict:
        self.fetched.append((conv, message))
        for m in self._messages.get(conv, []):
            if m.get("id") == message:
                return m
        raise CotillaError(f"chatsvc GET … -> HTTP 404 no message {message}")

    def folders(self) -> dict:
        return self._folders

    def ams_get(self, url: str) -> tuple[bytes, str]:
        self.downloaded.append(url)
        if url not in self.images:
            raise CotillaError(f"ams GET {url} -> HTTP 404")
        return self.images[url]

    def channels(self) -> dict[str, dict]:
        return self._channels

    def teams(self) -> list[dict]:
        """The teams of `_channels`, in the shape of the team list."""
        out: dict[str, dict] = {}
        for cid, c in self._channels.items():
            team = out.setdefault(c["team"], {"id": c["team"], "displayName": c["teamName"], "channels": []})
            team["channels"].append({"id": cid, "displayName": c["channel"]})
        return list(out.values())

    # writes

    def call(self, method: str, path: str, **kw: Any) -> dict:
        self.calls.append(("call", method, path, kw))
        return {}

    def send(self, conv: str, content: str, subject: str | None = None, props: dict | None = None) -> dict:
        self.calls.append(("send", conv, content, subject, *([props] if props else [])))
        return {"OriginalArrivalTime": 1}

    def edit(self, conv: str, message: str, content: str, props: dict | None = None) -> None:
        self.calls.append(("edit", conv, message, content, *([props] if props else [])))

    def members(self, conv: str) -> list[str]:
        if conv not in self.rosters:
            raise CotillaError(f"chatsvc GET /v1/threads/{conv} -> HTTP 404")
        return self.rosters[conv]

    def delete(self, conv: str, message: str) -> None:
        self.calls.append(("delete", conv, message))

    def leave(self, conv: str) -> None:
        self.calls.append(("leave", conv))

    def set_property(
        self, conv: str, name: str, value: str, params: dict | None = None, headers: dict | None = None
    ) -> None:
        self.calls.append(("set_property", conv, name, value))

    def react(self, conv: str, message: str, key: str, remove: bool = False) -> None:
        self.calls.append(("react", conv, message, key, remove))

    def create_chat(self, other: str) -> str:
        self.calls.append(("create_chat", other))
        return f"19:me_{other.rsplit(':', 1)[-1]}@unq.gbl.spaces"

    def set_picture(self, conv: str, url: str) -> None:
        self.calls.append(("set_picture", conv, url))

    def set_topic(self, conv: str, name: str) -> None:
        self.calls.append(("set_topic", conv, name))

    def ams_upload(self, conv: str, data: bytes, ctype: str, kind: str, content: str, view: str) -> str:
        self.calls.append(("ams_upload", conv, ctype, kind))
        return f"https://ams.example/{kind}/{view}"

    def share_file(self, name: str, data: bytes) -> dict:
        self.calls.append(("share_file", name, len(data)))
        return {"@type": "http://schema.skype.com/File", "fileName": name}

    def folder_actions(self, actions: list[dict], **extra: Any) -> dict:
        self.calls.append(("folder_actions", actions, extra))
        return {}

    def channel_notify(self, team: str, channel: str, tenant: str, body: dict) -> None:
        self.calls.append(("channel_notify", team, channel, tenant, body))


@pytest.fixture
def recording(monkeypatch) -> RecordingTeams:
    """A RecordingTeams that every operation in cotilla.ops opens instead of a real session."""
    fake = RecordingTeams()
    monkeypatch.setattr(ops, "Teams", lambda: fake)
    return fake
