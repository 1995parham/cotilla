"""The MCP prompts and resources, as a client reads them."""

import asyncio
import json
from urllib.parse import quote

import pytest
from mcp import Client, MCPError

from cotilla import config, server

CHAT = "19:a@thread.v2"


def ask(question):
    async def go():
        async with Client(server.build_server()) as client:
            return await question(client)

    return asyncio.run(go())


def prompt(name: str, arguments: dict[str, str] | None = None) -> str:
    return ask(lambda c: c.get_prompt(name, arguments or {})).messages[0].content.text


def names() -> set[str]:
    return {p.name for p in ask(lambda c: c.list_prompts()).prompts}


def test_a_reply_is_offered_only_when_the_server_can_write(monkeypatch):
    assert names() == {"triage", "summarize", "waiting_on_me", "reply"}
    monkeypatch.setattr(config, "READONLY", True)
    assert names() == {"triage", "summarize", "waiting_on_me"}


def test_the_prompts_name_the_tools_they_need():
    tools = {t.name for t in asyncio.run(server.build_server().list_tools())}
    texts = [prompt("triage", {"section": "Alerts"}), prompt("reply", {"chat": "Ada", "intent": "yes"})]
    texts += [prompt("summarize", {"chat": "Ada"}), prompt("waiting_on_me")]
    words = {w for t in texts for w in t.split("`")[1::2]}
    assert words - tools == {"since", "limit", "more"}
    assert "section='Alerts'" in texts[0]
    assert "the gist: yes" in texts[1]


def test_the_resources_are_reads(recording):
    recording._messages = {CHAT: [{"id": "1", "content": "hi", "messagetype": "Text", "imdisplayname": "Ada"}]}
    listed = {str(r.uri) for r in ask(lambda c: c.list_resources()).resources}
    assert listed == {"teams://unread", "teams://mentions", "teams://waiting", "teams://calendar"}
    for uri in listed - {"teams://calendar"}:
        assert json.loads(ask(lambda c, uri=uri: c.read_resource(uri)).contents[0].text) is not None
    got = ask(lambda c: c.read_resource(f"teams://chat/{quote(CHAT, safe='')}")).contents[0]
    assert json.loads(got.text)["messages"][0]["text"] == "hi"
    assert got.mime_type == "application/json"


@pytest.mark.usefixtures("recording")
def test_a_failed_resource_says_why():
    async def failing(client):
        with pytest.raises(MCPError, match="no chat matches 'nobody'"):
            await client.read_resource("teams://chat/nobody")

    ask(failing)
