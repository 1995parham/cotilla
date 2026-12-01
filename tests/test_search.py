"""op_search: newest hits first, a limit, compact rows with a snippet, totals, and the chats it skips."""

from collections.abc import Iterator
from datetime import UTC, datetime, timedelta

import pytest
from conftest import RecordingTeams

from cotilla import config, ops
from cotilla.errors import CotillaError
from cotilla.text import SNIPPET, snippet, utc


def hours_ago(n: float) -> str:
    return utc(datetime.now(UTC) - timedelta(hours=n))


def conversation(cid: str, topic: str, last: float = 0) -> dict:
    message = {"originalarrivaltime": hours_ago(last), "messagetype": "RichText/Html", "content": "x"}
    return {"id": cid, "threadProperties": {"topic": topic}, "lastMessage": {**message, "imdisplayname": "Ada"}}


def message(text: str, age: float = 1, mid: str = "1") -> dict:
    return {
        "id": mid,
        "originalarrivaltime": hours_ago(age),
        "messagetype": "RichText/Html",
        "content": text,
        "imdisplayname": "Ada",
        "properties": {"emotions": []},
    }


class SearchTeams(RecordingTeams):
    """Records which chats were read, and fails to read the one named `broken`."""

    def __init__(self, *args, broken: str | None = None, **kw) -> None:
        super().__init__(*args, **kw)
        self.broken = broken
        self.read: list[str] = []

    def pages(self, conv: str, since: str | None) -> Iterator[dict]:
        self.read.append(conv)
        if conv == self.broken:
            raise CotillaError("chatsvc GET … -> HTTP 403 not a member")
        yield from super().pages(conv, since)


def use(monkeypatch, conversations: list[dict], messages: dict[str, list[dict]], **kw) -> SearchTeams:
    fake = SearchTeams(conversations=conversations, messages=messages, **kw)
    monkeypatch.setattr(ops, "Teams", lambda: fake)
    return fake


@pytest.fixture
def flaky(monkeypatch) -> SearchTeams:
    return use(
        monkeypatch,
        [
            conversation("19:alerts-prod@thread.v2", "alerts-prod"),
            conversation("19:old-team@thread.v2", "old-team", last=2),
            conversation("19:handover@thread.v2", "handover", last=1),
        ],
        {
            "19:alerts-prod@thread.v2": [message("disk full on node-1", 2, "a1"), message("all good", 1, "a2")],
            "19:handover@thread.v2": [message("Disk swapped", 3, "h1")],
        },
        broken="19:old-team@thread.v2",
    )


@pytest.mark.usefixtures("flaky")
def test_search_skips_failing_chat_and_keeps_hits():
    found = ops.op_search("disk")
    assert [(h["chat"], h["snippet"]) for h in found["hits"]] == [
        ("alerts-prod", "disk full on node-1"),
        ("handover", "Disk swapped"),
    ]
    assert found["skipped"] == [
        {"chatId": "19:old-team@thread.v2", "chat": "old-team", "error": "chatsvc GET … -> HTTP 403 not a member"}
    ]


@pytest.mark.usefixtures("flaky")
def test_search_with_no_failure_skips_nothing():
    assert ops.op_search("disk", chats=1)["skipped"] == []


def test_search_newest_first(monkeypatch):
    use(
        monkeypatch,
        [conversation("19:a@thread.v2", "a"), conversation("19:b@thread.v2", "b")],
        {
            "19:a@thread.v2": [message("disk 5h", 5, "a5"), message("disk 1h", 1, "a1")],
            "19:b@thread.v2": [message("disk 3h", 3, "b3"), message("disk 2h", 2, "b2")],
        },
    )
    assert [h["id"] for h in ops.op_search("disk")["hits"]] == ["a1", "b2", "b3", "a5"]


def test_search_limit_and_truncated(monkeypatch):
    use(
        monkeypatch,
        [conversation(f"19:c{i}@thread.v2", f"c{i}") for i in range(3)],
        {f"19:c{i}@thread.v2": [message(f"disk {i}{j}", 10 * i + j, f"{i}{j}") for j in range(4)] for i in range(3)},
    )
    found = ops.op_search("disk", limit=5)
    assert [h["id"] for h in found["hits"]] == ["00", "01", "02", "03", "10"]
    assert found["total"] == 12
    assert found["truncated"] is True
    whole = ops.op_search("disk", limit=30)
    assert len(whole["hits"]) == whole["total"] == 12
    assert whole["truncated"] is False


def test_search_caps_the_hits_of_one_chat(monkeypatch):
    use(
        monkeypatch,
        [conversation("19:loud@thread.v2", "loud"), conversation("19:quiet@thread.v2", "quiet", last=50)],
        {
            "19:loud@thread.v2": [message(f"disk {i}", i + 1, f"l{i}") for i in range(20)],
            "19:quiet@thread.v2": [message("disk once", 60, "q")],
        },
    )
    found = ops.op_search("disk", limit=9)
    assert [h["id"] for h in found["hits"]] == ["l0", "l1", "l2", "l3", "l4", "q"]
    assert found["total"] == 21
    assert found["truncated"] is True


@pytest.mark.parametrize("workers", [1, 8])
def test_search_stops_reading_chats_older_than_the_oldest_hit_kept(monkeypatch, workers):
    """One at a time, the old chat is never read; read concurrently, it may be read ahead, but its
    hits are dropped all the same, so the answer is the same."""
    monkeypatch.setattr(config, "WORKERS", workers)
    fake = use(
        monkeypatch,
        [conversation("19:new@thread.v2", "new"), conversation("19:old@thread.v2", "old", last=48)],
        {
            "19:new@thread.v2": [message(f"disk {i}", i + 1, f"n{i}") for i in range(5)],
            "19:old@thread.v2": [message("disk long ago", 48, "o")],
        },
    )
    found = ops.op_search("disk", limit=5)
    assert sorted(fake.read) == (["19:new@thread.v2"] if workers == 1 else ["19:new@thread.v2", "19:old@thread.v2"])
    assert [h["id"] for h in found["hits"]] == ["n0", "n1", "n2", "n3", "n4"]
    assert found["total"] == 5
    assert found["truncated"] is True


def test_search_skips_stale_chats_and_matches_casefold(monkeypatch):
    fake = use(
        monkeypatch,
        [conversation("19:fresh@thread.v2", "fresh"), conversation("19:stale@thread.v2", "stale", last=24 * 30)],
        {
            "19:fresh@thread.v2": [message("Die STRASSE ist gesperrt", 1, "f")],
            "19:stale@thread.v2": [message("straße", 24 * 30, "s")],
        },
    )
    found = ops.op_search("Straße", days=14)
    assert [h["id"] for h in found["hits"]] == ["f"]
    assert found["hits"][0]["snippet"] == "Die STRASSE ist gesperrt"
    assert fake.read == ["19:fresh@thread.v2"]


def test_search_snippet_centres_on_match(monkeypatch):
    text = "a" * 400 + " the disk is full " + "b" * 400
    use(monkeypatch, [conversation("19:a@thread.v2", "a")], {"19:a@thread.v2": [message(text)]})
    (hit,) = ops.op_search("DISK")["hits"]
    assert hit == {
        "chat": "a",
        "chatId": "19:a@thread.v2",
        "id": "1",
        "from": "Ada",
        "created": hit["created"],
        "kind": "text",
        "snippet": snippet(text, "DISK"),
        "link": "https://teams.microsoft.com/l/message/19%3Aa%40thread.v2/1?context=%7B%22contextType%22%3A%22chat%22%7D",
    }
    assert "the disk is full" in hit["snippet"]
    assert len(hit["snippet"]) <= SNIPPET + 2


def test_search_full_returns_all_fields(monkeypatch):
    use(monkeypatch, [conversation("19:a@thread.v2", "a")], {"19:a@thread.v2": [message("disk full")]})
    (hit,) = ops.op_search("disk", full=True)["hits"]
    assert {"chat", "chatId", "text", "fromId", "mine", "type", "files", "images", "reactions", "edited"} <= set(hit)
    assert "snippet" not in hit
    assert hit["text"] == "disk full"


def test_search_refuses_a_limit_below_one():
    with pytest.raises(CotillaError, match="limit must be at least 1"):
        ops.op_search("disk", limit=0)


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
