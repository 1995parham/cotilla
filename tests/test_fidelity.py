"""Message fidelity: what history and search return is complete, encodable and correctly windowed."""

import asyncio
import json

import pytest
from conftest import ME, RecordingTeams
from mcp import Client
from mcp.types import TextContent

from cotilla import ops, server, text

HALF = "\ud83d"  # the first half of an emoji, which json.loads keeps from "\\ud83d"
CHAT = "19:alerts-prod@thread.v2"


def message(content: str, mtype: str = "RichText/Html", **over: object) -> dict:
    return {
        "id": "1",
        "from": "https://emea.ng.msg.teams.microsoft.com/v1/users/ME/contacts/8:orgid:other",
        "imdisplayname": "Ada",
        "originalarrivaltime": "2026-11-30T10:00:00.000Z",
        "messagetype": mtype,
        "content": content,
        **over,
    }


def test_lone_surrogate_is_replaced():
    m = json.loads(json.dumps(message(f"a {HALF} b", imdisplayname=f"Ada {HALF}")))
    s = text.simplify_msg(m, ME)
    assert s["text"] == "a � b"
    assert s["from"] == "Ada �"
    json.dumps(s, ensure_ascii=False).encode()


def test_a_whole_surrogate_pair_becomes_its_emoji():
    assert text.clean("😎") == "😎"


def test_summarise_replaces_lone_surrogates():
    conv = {"id": CHAT, "threadProperties": {"topic": f"ops {HALF}"}, "lastMessage": message(f"x {HALF}")}
    row = text.summarise(conv, ME)
    assert row["title"] == "ops �"
    assert row["lastText"] == "x �"


def test_history_with_a_lone_surrogate_survives_mcp(monkeypatch):
    fake = RecordingTeams(messages={CHAT: [message(f"<p>broken {HALF} emoji</p>")]})
    monkeypatch.setattr(ops, "Teams", lambda: fake)

    async def go():
        async with Client(server.build_server()) as client:
            return await client.call_tool("history", {"chat": CHAT})

    result = asyncio.run(go())
    assert not result.is_error
    body = "".join(c.text for c in result.content if isinstance(c, TextContent))
    assert "broken � emoji" in json.loads(body)["messages"][0]["text"]


@pytest.mark.parametrize("value", [None, 3, True])
def test_cleaned_leaves_other_values(value):
    assert text.cleaned(value) is value


def test_plain_text_with_angle_brackets_kept():
    assert text.text_of("a < b and c > d &amp; e", "Text") == "a < b and c > d &amp; e"


def test_html_text_is_still_stripped_and_unescaped():
    assert text.text_of("<p>a &lt; b</p>", "RichText/Html") == "a < b"
