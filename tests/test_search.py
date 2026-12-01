"""op_search: one chat that cannot be read is skipped and named, and the hits of the others are kept."""

from datetime import UTC, datetime

import pytest
from conftest import RecordingTeams

from cotilla import ops
from cotilla.errors import CotillaError
from cotilla.text import SNIPPET, snippet

NOW = datetime.now(UTC).isoformat()


def conversation(cid: str, topic: str) -> dict:
    last = {"originalarrivaltime": NOW, "messagetype": "RichText/Html", "content": "x", "imdisplayname": "Ada"}
    return {"id": cid, "threadProperties": {"topic": topic}, "lastMessage": last}


def message(text: str) -> dict:
    return {"id": "1", "originalarrivaltime": NOW, "messagetype": "RichText/Html", "content": text}


class FlakyTeams(RecordingTeams):
    def messages(self, conv: str, limit: int, since: str | None) -> list[dict]:
        if conv == "19:old-team@thread.v2":
            raise CotillaError("chatsvc GET … -> HTTP 403 not a member")
        return super().messages(conv, limit, since)


@pytest.fixture
def flaky(monkeypatch) -> FlakyTeams:
    fake = FlakyTeams(
        conversations=[
            conversation("19:alerts-prod@thread.v2", "alerts-prod"),
            conversation("19:old-team@thread.v2", "old-team"),
            conversation("19:handover@thread.v2", "handover"),
        ],
        messages={
            "19:alerts-prod@thread.v2": [message("disk full on node-1"), message("all good")],
            "19:handover@thread.v2": [message("Disk swapped")],
        },
    )
    monkeypatch.setattr(ops, "Teams", lambda: fake)
    return fake


@pytest.mark.usefixtures("flaky")
def test_search_skips_failing_chat_and_keeps_hits():
    found = ops.op_search("disk")
    assert [(h["chat"], h["text"]) for h in found["hits"]] == [
        ("alerts-prod", "disk full on node-1"),
        ("handover", "Disk swapped"),
    ]
    assert found["skipped"] == [
        {"chatId": "19:old-team@thread.v2", "chat": "old-team", "error": "chatsvc GET … -> HTTP 403 not a member"}
    ]


@pytest.mark.usefixtures("flaky")
def test_search_with_no_failure_skips_nothing():
    assert ops.op_search("disk", chats=1)["skipped"] == []


def test_snippet_of_a_short_text_is_the_text_on_one_line():
    assert snippet("disk\n  full", "disk") == "disk full"


def test_snippet_centres_on_the_match():
    text = "a" * 300 + " Disk full on node-1 " + "b" * 300
    s = snippet(text, "disk")
    assert len(s) == SNIPPET + 2
    assert s.startswith("…")
    assert s.endswith("…")
    assert "Disk full on node-1" in s
    assert abs(s.index("Disk") - SNIPPET // 2) < 10


def test_snippet_at_the_edges_has_one_ellipsis():
    text = "disk " + "x" * 400
    assert snippet(text, "disk") == text[:SNIPPET] + "…"
    assert snippet(text, "nothing") == text[:SNIPPET] + "…"
    tail = "x" * 400 + " disk"
    assert snippet(tail, "disk") == "…" + tail[-SNIPPET:]


def test_snippet_finds_a_casefold_only_match():
    text = "x" * 300 + " STRASSE " + "y" * 300
    assert "STRASSE" in snippet(text, "straße")
