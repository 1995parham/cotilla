"""op_history's compact rows and its cut of long texts, in the command and the MCP tool."""

import asyncio

import pytest
from conftest import RecordingTeams

from cotilla import cli, ops, server
from cotilla.errors import CotillaError

CHAT = "19:alerts-prod@thread.v2"
LONG = "disk full on node-1 " * 20


def message(content: str, mid: str) -> dict:
    return {
        "id": mid,
        "originalarrivaltime": f"2026-11-30T10:0{mid}:00.000Z",
        "messagetype": "RichText/Html",
        "content": content,
        "imdisplayname": "Ada",
        "properties": {"files": '[{"fileName": "log.txt"}]', "emotions": [{"key": "like", "users": [{"mri": "8:x"}]}]},
    }


@pytest.fixture(autouse=True)
def chat(monkeypatch) -> RecordingTeams:
    fake = RecordingTeams(messages={CHAT: [message("<p>short</p>", "1"), message(f"<p>{LONG}</p>", "2")]})
    monkeypatch.setattr(ops, "Teams", lambda: fake)
    return fake


def test_history_compact_shape():
    msgs = ops.op_history(CHAT, compact=True)["messages"]
    assert [set(m) for m in msgs] == [set(ops.COMPACT)] * 2
    assert msgs[0] == {
        "id": "1",
        "from": "Ada",
        "created": "2026-11-30T10:01:00.000Z",
        "kind": "text",
        "text": "short",
        "files": ["log.txt"],
        "reactions": [{"key": "like", "count": 1, "mine": False}],
    }
    assert msgs[1]["text"] == LONG.strip()


def test_history_max_chars_cuts_the_text():
    full, compact = (ops.op_history(CHAT, max_chars=20, compact=c)["messages"] for c in (False, True))
    assert [m["text"] for m in full] == ["short", LONG[:19] + "…"]
    assert [m["text"] for m in compact] == ["short", LONG[:19] + "…"]
    assert "fromId" in full[1]
    assert "fromId" not in compact[1]


def test_history_without_options_keeps_every_field_and_the_whole_text():
    msgs = ops.op_history(CHAT)["messages"]
    assert msgs[1]["text"] == LONG.strip()
    assert {"fromId", "mine", "type", "subject", "images", "edited"} <= set(msgs[1])


def test_history_refuses_max_chars_below_one():
    with pytest.raises(CotillaError, match="max_chars must be at least 1"):
        ops.op_history(CHAT, max_chars=0)


def test_cli_history_passes_compact_and_max_chars(monkeypatch, capsys):
    seen = []
    monkeypatch.setattr(cli, "op_history", lambda *a: seen.append(a) or {"messages": []})
    cli.main(["history", "--chat", "x", "--compact", "--max-chars", "80"])
    assert seen == [("x", None, 50, None, False, True, 80)]
    assert capsys.readouterr().out == ""


def test_history_tool_takes_compact_and_max_chars():
    tools = {t.name: t for t in asyncio.run(server.build_server().list_tools())}
    props = tools["history"].input_schema["properties"]
    assert props["compact"]["default"] is False
    assert "max_chars" in props
    assert "compact=true" in (tools["history"].description or "")
