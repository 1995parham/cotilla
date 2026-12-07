"""`call`: the checks before a browser starts, the dry run and its confirm token, and the MCP approval.

The browser itself (cotilla.call.ring and browser_login) is replaced here: it needs a signed-in
Teams web, so it is proven by hand against a live account.
"""

import base64
import json
import wave
from collections.abc import Generator
from contextlib import contextmanager
from pathlib import Path
from typing import Any

import pytest
from test_approval import Answers, text
from test_approval import call as mcp_call

from cotilla import call, cli, config, ops
from cotilla.errors import CotillaError

DM = "19:me_ada@unq.gbl.spaces"
GROUP = "19:prod@thread.v2"


def wav(path: Path, seconds: float = 1.0, rate: int = 8000) -> Path:
    with wave.open(str(path), "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(rate)
        w.writeframes(b"\0\0" * int(seconds * rate))
    return path


def jwt(claims: dict) -> str:
    body = base64.urlsafe_b64encode(json.dumps(claims).encode()).decode().rstrip("=")
    return f"e30.{body}.sig"


@pytest.fixture
def chats(recording):
    recording._conversations = [
        {"id": DM, "threadProperties": {}, "lastMessage": {"from": "8:orgid:ada", "imdisplayname": "Ada Example"}},
        {"id": GROUP, "threadProperties": {"topic": "alerts-prod"}},
    ]
    return recording


@pytest.fixture
def rings(monkeypatch) -> list[tuple]:
    """Record the calls cotilla.call.ring would place, and answer each one."""
    placed: list[tuple] = []

    def ring(*args, **_kwargs):
        placed.append(args)
        return {"phase": "answered", "clicked": True, "answered": True, "rang": 4.0, "hungUp": True}

    monkeypatch.setattr(call, "ring", ring)
    return placed


def test_audio_info_reads_a_wav(tmp_path):
    info = call.audio_info(str(wav(tmp_path / "a.wav", 2.0)))
    assert (info["seconds"], info["rate"], info["channels"]) == (2.0, 8000, 1)
    assert info["print"].startswith(f"{(tmp_path / 'a.wav').stat().st_size}:")


@pytest.mark.parametrize(
    ("make", "message"),
    [
        (lambda p: p.write_bytes(b"not audio"), "not a PCM WAV file"),
        (lambda p: wav(p, 0), "0.0 s of audio"),
        (lambda _p: None, "cannot read the audio file"),
    ],
)
def test_audio_info_refuses_what_it_cannot_play(tmp_path, make, message):
    make(tmp_path / "a.wav")
    with pytest.raises(CotillaError, match=message):
        call.audio_info(str(tmp_path / "a.wav"))


def test_audio_info_refuses_a_long_file(tmp_path, monkeypatch):
    monkeypatch.setattr(call, "MAX_AUDIO", 1)
    with pytest.raises(CotillaError, match="at most 1 s"):
        call.audio_info(str(wav(tmp_path / "a.wav", 2.0)))


def test_audio_info_keeps_to_its_folder(tmp_path):
    inside = tmp_path / "in"
    inside.mkdir()
    wav(inside / "a.wav")
    wav(tmp_path / "b.wav")
    assert call.audio_info("a.wav", inside)["file"] == str((inside / "a.wav").resolve())
    with pytest.raises(CotillaError, match="must come from"):
        call.audio_info("../b.wav", inside)


@pytest.mark.parametrize(
    ("headers", "me"),
    [
        ({"X-Skypetoken": jwt({"skypeid": "orgid:abc"})}, "8:orgid:abc"),
        ({"authentication": "skypetoken=" + jwt({"skypeid": "orgid:abc"})}, "8:orgid:abc"),
        ({"authorization": "Bearer " + jwt({"oid": "abc"})}, None),
        ({"x-skypetoken": "opaque"}, None),
        ({"x-skypetoken": "a.!!!.c"}, None),
        ({"x-skypetoken": jwt({"tid": "x"})}, None),
    ],
)
def test_skype_id_names_the_account_of_a_token(headers, me):
    assert call.skype_id(headers) == me


def test_chat_url_opens_the_chat_in_the_web_app():
    assert call.chat_url(DM) == "https://teams.cloud.microsoft/_#/l/chat/19%3Ame_ada%40unq.gbl.spaces/conversations"


@pytest.mark.usefixtures("chats")
def test_the_dry_run_rings_nobody(rings, tmp_path):
    audio = str(wav(tmp_path / "a.wav"))
    r = ops.op_call(DM, audio)
    assert r["dryRun"] is True
    assert (r["chat"], r["title"], r["ring"]) == (DM, "Ada Example", 30)
    assert r["audio"]["seconds"] == 1.0
    assert r["talk"] is None
    assert rings == []


@pytest.mark.usefixtures("chats")
def test_yes_rings_with_the_audio(rings, tmp_path):
    audio = str(wav(tmp_path / "a.wav"))
    token = ops.op_call(DM, audio, ring=20)["confirm"]
    r = ops.op_call(DM, audio, ring=20, yes=True, confirm=token)
    assert (r["dryRun"], r["phase"]) == (False, "answered")
    assert rings == [(DM, "Ada Example", "8:orgid:me", str(Path(audio).resolve()), 20, 60)]


@pytest.mark.usefixtures("chats")
def test_a_changed_file_needs_a_new_preview(rings, tmp_path):
    audio = wav(tmp_path / "a.wav")
    token = ops.op_call(DM, str(audio))["confirm"]
    wav(audio, 2.0)
    with pytest.raises(CotillaError, match="changed since the preview"):
        ops.op_call(DM, str(audio), yes=True, confirm=token)
    assert rings == []


@pytest.mark.usefixtures("chats")
def test_only_a_one_on_one_rings(rings):
    with pytest.raises(CotillaError, match="a call rings only a one-on-one"):
        ops.op_call("alerts-prod", yes=True)
    assert rings == []


@pytest.mark.parametrize(("ring", "talk", "message"), [(4, 60, "ring is 4 s"), (30, 601, "talk is 601 s")])
@pytest.mark.usefixtures("chats")
def test_times_have_limits(rings, ring, talk, message):
    with pytest.raises(CotillaError, match=message):
        ops.op_call(DM, ring=ring, talk=talk, yes=True)
    assert rings == []


@pytest.mark.usefixtures("chats")
def test_call_login_expects_the_account_of_the_login(monkeypatch):
    seen: list[str | None] = []
    monkeypatch.setattr(call, "browser_login", lambda me: seen.append(me) or {"me": me, "profile": "p"})
    assert ops.op_call_login()["me"] == "8:orgid:me"
    assert seen == ["8:orgid:me"]


def test_the_browser_profile_belongs_to_one_login(monkeypatch):
    monkeypatch.setattr(config, "PROFILE", "work")
    assert config.browser_path() == config.STATE / "browser-work"


def test_without_playwright_a_call_says_what_to_install(monkeypatch):
    import builtins  # noqa: PLC0415

    real = builtins.__import__

    def no_playwright(name, *args, **kwargs):
        if name.startswith("playwright"):
            raise ImportError(name)
        return real(name, *args, **kwargs)

    monkeypatch.setattr(builtins, "__import__", no_playwright)
    with pytest.raises(CotillaError, match=r"cotilla\[call\]"), call.browser(headless=True):
        pass


@pytest.mark.usefixtures("chats")
def test_the_cli_prints_the_dry_run(rings, tmp_path, capsys):
    audio = str(wav(tmp_path / "a.wav"))
    cli.main(["call", "--chat", DM, "--audio", audio])
    out = capsys.readouterr().out
    assert "DRY RUN — would call as you:" in out
    assert "ring Ada Example (19:me_ada@unq.gbl.spaces) for at most 30 s" in out
    assert f"once answered, play {Path(audio).resolve()} (1.0 s) and hang up" in out
    assert rings == []


@pytest.mark.usefixtures("chats")
def test_the_cli_prints_the_result(rings, capsys):
    cli.main(["call", "--chat", DM, "--yes"])
    out = capsys.readouterr().out
    assert "once answered, stay silent for at most 60 s and hang up" in out
    assert "result: answered after 4.0 s" in out
    assert len(rings) == 1


@pytest.mark.usefixtures("chats")
def test_mcp_call_asks_before_it_rings(rings, tmp_path, monkeypatch):
    monkeypatch.setattr(config, "UPLOAD_DIR", tmp_path)
    wav(tmp_path / "a.wav")
    answers = Answers("accept")
    result = mcp_call("call", {"chat": DM, "audio": "a.wav", "yes": True}, answers, mode="legacy")
    assert not result.is_error, text(result)
    played = (tmp_path / "a.wav").resolve()
    assert answers.questions == [
        f"Call Ada Example ({DM}) as you, ring for 30 s, and once answered play {played} (1.0 s)?"
    ]
    assert len(rings) == 1


@pytest.mark.usefixtures("chats")
def test_mcp_call_needs_the_token(rings):
    result = mcp_call("call", {"chat": DM, "yes": True})
    assert result.is_error
    assert "yes needs `confirm`" in text(result)
    assert rings == []


@pytest.mark.usefixtures("chats")
def test_mcp_audio_needs_no_upload_folder(rings, tmp_path):
    wav(tmp_path / "a.wav")
    result = mcp_call("call", {"chat": DM, "audio": str(tmp_path / "a.wav")})
    assert not result.is_error, text(result)
    assert rings == []


@pytest.mark.usefixtures("chats")
def test_mcp_audio_stays_in_the_upload_folder(rings, tmp_path, monkeypatch):
    monkeypatch.setattr(config, "UPLOAD_DIR", tmp_path / "uploads")
    (tmp_path / "uploads").mkdir()
    wav(tmp_path / "a.wav")
    result = mcp_call("call", {"chat": DM, "audio": str(tmp_path / "a.wav")})
    assert result.is_error
    assert rings == []


class Clock:
    """The time of a fake browser: it moves only when a page waits."""

    def __init__(self) -> None:
        self.now = 0.0


class FakeRequest:
    def __init__(self, url: str, headers: dict[str, str]) -> None:
        self.url = url
        self.headers = headers


class FakeLocator:
    def __init__(self, items: list[Any], on_click: Any = None, texts: list[str] | None = None) -> None:
        self.items = items
        self.on_click = on_click
        self.texts = texts or []

    def count(self) -> int:
        return len(self.items)

    def nth(self, _i: int) -> "FakeLocator":
        return self

    @property
    def first(self) -> "FakeLocator":
        return self

    def is_visible(self) -> bool:
        return bool(self.items)

    def all_text_contents(self) -> list[str]:
        return self.texts

    def click(self, trial: bool = False, timeout: float = 0) -> None:
        if not self.items:
            raise TimeoutError(f"no element in {timeout} ms")
        if not trial and self.on_click:
            self.on_click()


class FakeTeams:
    """Teams web in one page: the chat with its call button, then a call that rings and may be answered.

    `ui` is when the call window shows after the click, `answer` when the call connects (None: never),
    both in seconds after the click.
    """

    def __init__(
        self,
        me: str | None = "8:orgid:me",
        title: str = "Ada Example",
        button: bool = True,
        ui: float | None = 2,
        answer: float | None = 5,
    ) -> None:
        self.clock = Clock()
        self.me, self.title, self.button, self.ui, self.answer = me, title, button, ui, answer
        self.clicked: float | None = None
        self.hung = False
        self.played: list[str] = []
        self.scripts: list[str] = []
        self.listeners: list[Any] = []
        self.pages = [self]
        self.frames = [self]
        self.url = ""

    # the context
    def add_init_script(self, script: str) -> None:
        self.scripts.append(script)

    def on(self, _event: str, listener: Any) -> None:
        self.listeners.append(listener)

    def new_page(self) -> "FakeTeams":
        return self

    # the page
    def goto(self, url: str, wait_until: str = "") -> None:
        self.url = url
        token = {"x-skypetoken": jwt({"skypeid": self.me.removeprefix("8:")})} if self.me else {}
        for listener in self.listeners:
            listener(FakeRequest("https://cdn.example/app.js", {}))
            listener(FakeRequest("https://teams.cloud.microsoft/api/mt/emea/beta/me", token))

    def wait_for_timeout(self, ms: float) -> None:
        self.clock.now += ms / 1000

    def since_click(self) -> float | None:
        return None if self.clicked is None else self.clock.now - self.clicked

    def in_call(self) -> bool:
        t = self.since_click()
        return t is not None and self.ui is not None and t >= self.ui and not self.hung

    def connected(self) -> bool:
        t = self.since_click()
        return self.in_call() and self.answer is not None and t is not None and t >= self.answer

    def click_call(self) -> None:
        self.clicked = self.clock.now

    def hang_up(self) -> None:
        self.hung = True

    def locator(self, selector: str) -> FakeLocator:
        if "default-chat-call-audio-button" in selector:
            return FakeLocator([1] if self.button else [], self.click_call)
        return FakeLocator([1], texts=[f" {self.title} "])

    def get_by_role(self, _role: str, name: Any = None) -> FakeLocator:
        assert name is call.HANG_UP
        return FakeLocator([1] if self.in_call() else [], self.hang_up)

    def get_by_text(self, pattern: Any) -> FakeLocator:
        if pattern is call.TIMER:
            return FakeLocator([1] if self.in_call() else [])
        return FakeLocator([1] if self.in_call() and not self.connected() else [])

    def evaluate(self, script: str, arg: str | None = None) -> Any:
        if arg is None:
            return True
        self.played.append(arg)
        return 2.0


@pytest.fixture
def teams_web(monkeypatch) -> Any:
    """Make call.browser open a FakeTeams; set its attributes before the call."""
    holder: dict[str, Any] = {"page": FakeTeams()}

    @contextmanager
    def browser(headless: bool) -> Generator[FakeTeams]:
        holder["headless"] = headless
        yield holder["page"]

    monkeypatch.setattr(call, "browser", browser)
    monkeypatch.setattr(call.time, "monotonic", lambda: holder["page"].clock.now)
    return holder


def test_ring_plays_the_audio_once_answered(teams_web, tmp_path):
    audio = wav(tmp_path / "a.wav")
    r = call.ring(DM, "Ada Example", "8:orgid:me", str(audio), 30, 60)
    page = teams_web["page"]
    assert r == {"phase": "answered", "clicked": True, "answered": True, "rang": 3.0, "played": 2.0, "hungUp": True}
    assert page.played == [base64.b64encode(audio.read_bytes()).decode()]
    assert page.url == call.chat_url(DM)
    assert page.scripts == [call.INIT_SCRIPT]
    assert teams_web["headless"] is True


def test_ring_without_audio_waits_for_the_other_side_to_hang_up(teams_web):
    r = call.ring(DM, "Ada Example", "8:orgid:me", None, 30, 10)
    assert r["phase"] == "answered"
    assert r["hungUp"] is True
    assert teams_web["page"].played == []


def test_ring_hangs_up_when_nobody_answers(teams_web):
    teams_web["page"].answer = None
    r = call.ring(DM, "Ada Example", "8:orgid:me", None, 10, 60)
    assert (r["phase"], r["answered"], r["hungUp"]) == ("not-answered", False, True)


def test_ring_reports_a_call_window_it_never_saw(teams_web):
    teams_web["page"].ui = None
    r = call.ring(DM, "Ada Example", "8:orgid:me", None, 10, 60)
    assert (r["phase"], r["clicked"], r["hungUp"]) == ("call-window-not-seen", True, False)


@pytest.mark.parametrize(
    ("change", "message"),
    [
        ({"me": "8:orgid:eve"}, "signed in as 8:orgid:eve"),
        ({"me": None}, "did not show who is signed in"),
        ({"button": False}, "no 'Audio call' button"),
        ({"title": "Eve Example"}, "not titled 'Ada Example'"),
    ],
)
def test_ring_clicks_nothing_when_a_check_fails(teams_web, change, message):
    page = teams_web["page"]
    for key, value in change.items():
        setattr(page, key, value)
    with pytest.raises(CotillaError, match=message):
        call.ring(DM, "Ada Example", "8:orgid:me", None, 10, 60)
    assert page.clicked is None


def test_ring_cannot_check_a_title_it_does_not_know(teams_web):
    teams_web["page"].title = "Ada Example"
    r = call.ring(DM, "1:1 with 3f2a9c1e", "8:orgid:me", None, 10, 60)
    assert r["clicked"] is True


def test_browser_login_keeps_the_account_of_the_login(teams_web):
    assert call.browser_login("8:orgid:me")["me"] == "8:orgid:me"
    assert teams_web["headless"] is False


def test_browser_login_refuses_another_account(teams_web):
    teams_web["page"].me = "8:orgid:eve"
    with pytest.raises(CotillaError, match="sign in as that account"):
        call.browser_login("8:orgid:me")


def test_browser_login_without_a_sign_in(teams_web):
    teams_web["page"].me = None
    with pytest.raises(CotillaError, match="not signed in"):
        call.browser_login("8:orgid:me")
