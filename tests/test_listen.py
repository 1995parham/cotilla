"""`listen` gives each new message once, loses none, and says when nobody answered."""

import json
from datetime import UTC, datetime, timedelta

import pytest

from cotilla import cli, listen
from cotilla.errors import CotillaError

CHAT, OTHER = "19:a@thread.v2", "19:b@thread.v2"
START = datetime(2026, 11, 22, 10, 0, tzinfo=UTC)


def raw(minutes: float, text: str = "hi", who: str = "ada") -> dict:
    """A message sent `minutes` after START; its id is that time, as the chat service makes it."""
    at = START + timedelta(minutes=minutes)
    return {
        "id": str(int(at.timestamp() * 1000)),
        "from": f"https://emea.ng.msg.teams.microsoft.com/v1/users/ME/contacts/8:orgid:{who}",
        "imdisplayname": who.title(),
        "originalarrivaltime": at.strftime("%Y-%m-%dT%H:%M:%S.%f0Z"),
        "content": text,
        "messagetype": "Text",
    }


class Clock:
    """Time that passes only when listen sleeps; `script` adds messages at each sleep."""

    def __init__(self, teams, script: list[list[tuple[str, dict]]]) -> None:
        self.now, self.teams, self.script = 0.0, teams, list(script)

    def monotonic(self) -> float:
        return self.now

    def sleep(self, seconds: float) -> None:
        self.now += seconds
        for chat, message in self.script.pop(0) if self.script else []:
            self.teams._messages[chat].append(message)


@pytest.fixture
def chats(recording, monkeypatch):
    recording._messages = {CHAT: [raw(0, "old")], OTHER: []}

    class Now(datetime):
        @classmethod
        def now(cls, tz=None):  # noqa: ARG003 - the real signature
            return START + timedelta(seconds=30)

    monkeypatch.setattr(listen, "datetime", Now)

    def run(script):
        monkeypatch.setattr(listen, "time", Clock(recording, script))
        return recording

    return run


def texts(batches) -> list[str]:
    return [m["text"] for batch in batches for m in batch]


def test_only_what_comes_after_the_start_is_given_and_only_once(chats):
    chats([[], [(CHAT, raw(1, "one"))], [], [(CHAT, raw(2, "two"))]])
    assert texts(listen.listen([CHAT], count=2, timeout=600)) == ["one", "two"]


def test_a_message_that_arrives_late_is_not_lost(chats):
    """Two messages can become visible in the wrong order; the older one still counts."""
    chats([[(CHAT, raw(1.5, "second"))], [(CHAT, raw(1.2, "first"))]])
    assert texts(listen.listen([CHAT], count=2, timeout=600)) == ["second", "first"]


def test_after_starts_from_that_message(chats):
    teams = chats([])
    teams._messages[CHAT] = [raw(-5, "older"), raw(-4, "question", "me"), raw(-3, "answer")]
    assert texts(listen.listen([CHAT], count=1, timeout=1, after=raw(-4)["id"])) == ["answer"]


def test_after_needs_one_chat_and_a_message_id(chats):
    chats([])
    with pytest.raises(CotillaError, match="exactly one chat"):
        next(listen.listen([CHAT, OTHER], after="5"))
    with pytest.raises(CotillaError, match="not a message id"):
        next(listen.listen([CHAT], after="yesterday"))


def test_every_message_of_the_last_read_is_given(chats):
    chats([[(CHAT, raw(1, "one")), (OTHER, raw(1.1, "two")), (CHAT, raw(1.2, "three"))]])
    assert texts(listen.listen([CHAT, OTHER], count=1, timeout=60)) == ["one", "two", "three"]


def test_own_messages_are_left_out_when_asked(chats):
    chats([[(CHAT, raw(1, "mine", "me"))], [(CHAT, raw(2, "theirs"))]])
    assert texts(listen.listen([CHAT], count=1, timeout=60, incoming=True)) == ["theirs"]


def test_a_failed_read_is_tried_again_and_then_reported(chats, monkeypatch):
    teams = chats([[], [(CHAT, raw(1, "one"))]])
    read, broken = teams.pages, [False, True, True]

    def pages(conv, since):
        if broken and broken.pop(0):
            raise CotillaError("HTTP 502")
        return read(conv, since)

    monkeypatch.setattr(teams, "pages", pages)
    assert texts(listen.listen([CHAT], count=1, timeout=600)) == ["one"]
    broken += [False, *[True] * listen.FAILURES]
    with pytest.raises(CotillaError, match="10 times in a row: HTTP 502"):
        list(listen.listen([CHAT], timeout=600))


def test_the_operation_says_that_nobody_answered(chats):
    chats([])
    assert listen.op_listen([CHAT], timeout=30) == {"messages": [], "timedOut": True}
    chats([[(CHAT, raw(3, "yes"))]])
    got = listen.op_listen([CHAT], timeout=30)
    assert not got["timedOut"]
    assert (got["messages"][0]["text"], got["messages"][0]["chatId"]) == ("yes", CHAT)


def test_the_command_exits_with_3_on_a_timeout(chats, capsys):
    chats([[(CHAT, raw(1, "one"))]])
    with pytest.raises(SystemExit) as stop:
        cli.main(["listen", "--chat", CHAT, "--count", "2", "--timeout", "30", "--json"])
    assert stop.value.code == cli.LISTEN_TIMED_OUT
    out, err = capsys.readouterr()
    assert json.loads(out)["text"] == "one"
    assert "1 of 2 messages" in err


def test_the_command_prints_each_message(chats, capsys):
    chats([[(CHAT, raw(1, "one"))]])
    cli.main(["listen", "--chat", CHAT, "--count", "1"])
    assert "Ada  #" in capsys.readouterr().out


def test_a_pause_of_zero_is_refused(chats):
    chats([])
    with pytest.raises(CotillaError, match="more than 0"):
        next(listen.listen([CHAT], every=0))
