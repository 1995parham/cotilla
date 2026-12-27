"""The MCP surface as a client sees it: a CotillaError reaches the model with its text."""

import asyncio
import subprocess
import sys
from pathlib import Path
from typing import Any

import pytest
from mcp import Client
from mcp.types import CallToolResult, TextContent

from cotilla import auth, config, ops, server
from cotilla.errors import CotillaError


def call(name: str, arguments: dict[str, Any] | None = None) -> CallToolResult:
    """Call one tool of a fresh server through an in-process MCP client."""

    async def go() -> CallToolResult:
        async with Client(server.build_server()) as client:
            return await client.call_tool(name, arguments or {})

    return asyncio.run(go())


def text(result: CallToolResult) -> str:
    return "\n".join(c.text for c in result.content if isinstance(c, TextContent))


class NoAccountApp:
    """An MSAL application with an empty token cache."""

    def get_accounts(self) -> list:
        return []


@pytest.fixture
def no_login(monkeypatch):
    monkeypatch.setattr(auth, "_app", lambda: (NoAccountApp(), auth.msal.SerializableTokenCache()))


@pytest.mark.usefixtures("recording")
def test_ambiguous_title_reaches_client(monkeypatch):
    def ambiguous(_t, ref):
        raise CotillaError(f"{ref!r} is ambiguous:\n  19:a@thread.v2  alerts-prod\n  19:b@thread.v2  alerts-stage")

    monkeypatch.setattr(ops, "resolve", ambiguous)
    result = call("history", {"chat": "alerts"})
    assert result.is_error
    assert "19:a@thread.v2  alerts-prod" in text(result)
    assert "19:b@thread.v2  alerts-stage" in text(result)


@pytest.mark.usefixtures("no_login")
def test_not_logged_in_reaches_client():
    result = call("whoami")
    assert result.is_error
    assert "run `cotilla login`" in text(result)


def test_a_crash_keeps_its_text_on_the_server(monkeypatch):
    def crash():
        raise RuntimeError("internal detail")

    monkeypatch.setattr(server, "op_whoami", crash)
    result = call("whoami")
    assert result.is_error
    assert "internal detail" not in text(result)


def test_a_wrapped_tool_keeps_its_schema():
    tools = {t.name: t for t in asyncio.run(server.build_server().list_tools())}
    assert (tools["history"].description or "").startswith("Messages of one conversation")
    assert set(tools["history"].input_schema["properties"]) == {
        "chat",
        "since",
        "limit",
        "thread",
        "include_deleted",
        "compact",
        "max_chars",
    }
    assert tools["history"].input_schema["required"] == ["chat"]


def test_search_tool_schema_has_limit():
    tools = {t.name: t for t in asyncio.run(server.build_server().list_tools())}
    props = tools["search"].input_schema["properties"]
    assert set(props) == {"query", "days", "chats", "limit", "full", "local"}
    assert props["limit"]["default"] == 30
    assert props["full"]["default"] is False
    assert "limit" in (tools["search"].description or "")


@pytest.mark.usefixtures("teams")
def test_request_exception_becomes_tool_error():
    """The network guard refuses the conversations request; the client reads which host failed."""
    result = call("chats")
    assert result.is_error
    assert "GET emea.ng.msg.teams.microsoft.com: ConnectionError" in text(result)


UPLOADS = Path("/uploads")
TOOL_CALLS = {
    "whoami": ({}, ()),
    "chats": ({"unread": True, "kind": "group", "query": "alerts", "limit": 5}, (True, "group", "alerts", 5)),
    "waiting": ({"days": 3, "ignore": ["Workflows"]}, (3, ("Workflows",))),
    "history": (
        {"chat": "alerts-prod", "since": "2026-10-01", "limit": 5},
        ("alerts-prod", "2026-10-01", 5, None, False, False, None),
    ),
    "get": ({"chat": "alerts-prod", "message": "5", "context": 2}, ("alerts-prod", "5", 2)),
    "image": ({"chat": "alerts-prod", "message": "5", "index": 2}, ("alerts-prod", "5", 2, False, 4 * 2**20)),
    "catchup": ({"section": "On call", "per_chat": 3}, ("On call", 3, True)),
    "replies": ({"chat": "General", "post": "5", "compact": True}, ("General", "5", 50, True, None)),
    "mentions": ({"days": 3, "limit": 5}, (3, 50, 5, ("mention",))),
    "calls": ({"hours": 2, "ended": True}, (2, 50, True)),
    "calendar": ({"day": "2026-12-08", "days": 2}, ("2026-12-08", 2)),
    "search": ({"query": "disk", "limit": 10, "full": True}, ("disk", 14, 50, 10, True)),
    "members": ({"chat": "alerts-prod"}, ("alerts-prod",)),
    "listen": ({"chats": ["x"], "timeout": 900, "after": "5"}, (["x"], 1, 300, "5")),
    "sections": ({"with_chats": True}, (None, True)),
    "channels": ({"team": "Acme"}, ("Acme",)),
    "send": (
        {"chat": "alerts-prod", "text": "hi", "reply_to": "7"},
        ("alerts-prod", "hi", False, None, None, UPLOADS, "7", None),
    ),
    "react": ({"chat": "alerts-prod", "message": "1"}, ("alerts-prod", "1", "like", False, False)),
    "edit": ({"chat": "alerts-prod", "message": "1", "text": "the disk"}, ("alerts-prod", "1", "the disk", False)),
    "delete": ({"chat": "alerts-prod", "message": "1"}, ("alerts-prod", "1", False)),
    "open_chat": ({"user": "8:orgid:x"}, ("8:orgid:x", False)),
    "picture": ({"chat": "alerts-prod", "file": "a.png"}, ("alerts-prod", "a.png", False, UPLOADS)),
    "rename": ({"chat": "alerts-prod", "name": "Alerts"}, ("alerts-prod", "Alerts", False)),
    "groups": ({}, ()),
    "broadcast": ({"group": "on-call", "text": "hi"}, ("on-call", "hi", False, None)),
    "read": ({"chats": ["x"], "until": "5"}, (["x"], "5", False)),
    "section": ({"name": "On call", "chats": ["x"]}, ("On call", ["x"], None)),
    "notify": ({"chats": ["x"], "level": "off"}, (["x"], "off")),
    "show_channel": ({"chats": ["x"]}, (["x"], False)),
    "leave": ({"chats": ["x"]}, (["x"], False)),
    "call": ({"chat": "x", "ring": 20}, ("x", None, 20, 60, False, UPLOADS)),
}
# what each operation returns, in the shape its tool declares
RETURNS = {
    "search": {"hits": [], "total": 0, "truncated": False, "skipped": []},
    "read": {"read": [], "upTo": {}, "skipped": []},
    "catchup": {"chats": [], "skipped": []},
    "calls": {"ongoing": [], "ended": [], "skipped": []},
    "calendar": {"from": "", "to": "", "events": []},
    "image": {"id": "19:x", "message": "5", "count": 0, "images": []},
    "mentions": {"mentions": [], "source": "scan", "truncated": False, "skipped": []},
    **{
        key: {}
        for key in (
            "whoami",
            "get",
            "replies",
            "history",
            "members",
            "listen",
            "send",
            "react",
            "edit",
            "delete",
            "open_chat",
            "picture",
            "rename",
            "broadcast",
            "groups",
            "show_channel",
            "leave",
            "call",
        )
    },
}


@pytest.mark.parametrize("name", sorted(TOOL_CALLS))
def test_every_tool_passes_its_arguments_to_its_operation(monkeypatch, name):
    """A write is called as a dry run here; tests/test_approval.py covers the confirmed calls."""
    arguments, expected = TOOL_CALLS[name]
    seen: list[tuple] = []

    def op(*args, **kwargs):
        seen.append(args + tuple(kwargs.values()))
        return RETURNS.get(name, [])

    monkeypatch.setattr(server, f"op_{name}", op)
    monkeypatch.setattr(config, "UPLOAD_DIR", UPLOADS)
    result = call(name, arguments)
    assert not result.is_error, text(result)
    assert seen == [expected]


def test_the_tool_table_covers_every_tool():
    assert {t.name for t in asyncio.run(server.build_server().list_tools())} == set(TOOL_CALLS)


def test_readonly_registers_no_write_tools(monkeypatch):
    monkeypatch.setattr(config, "READONLY", True)
    built = server.build_server()
    tools = asyncio.run(built.list_tools())
    assert {t.name for t in tools} == {
        "whoami",
        "chats",
        "listen",
        "members",
        "waiting",
        "history",
        "get",
        "replies",
        "mentions",
        "calls",
        "calendar",
        "catchup",
        "search",
        "sections",
        "channels",
        "groups",
        "image",
    }
    assert all(t.annotations and t.annotations.read_only_hint for t in tools)
    assert "READ-ONLY" in (built.instructions or "")


def test_every_tool_left_out_of_readonly_is_marked_as_a_write():
    tools = asyncio.run(server.build_server().list_tools())
    reads = {t.name for t in tools if t.annotations and t.annotations.read_only_hint}
    assert reads == {
        "whoami",
        "chats",
        "listen",
        "members",
        "waiting",
        "history",
        "get",
        "replies",
        "mentions",
        "calls",
        "calendar",
        "catchup",
        "search",
        "sections",
        "channels",
        "groups",
        "image",
    }


@pytest.mark.parametrize(("value", "on"), [("1", True), ("true", True), ("0", False), ("", False)])
def test_the_readonly_variable(monkeypatch, value, on):
    monkeypatch.setenv("COTILLA_READONLY", value)
    code = "from cotilla import config; print(config.READONLY)"
    out = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, check=True).stdout
    assert out.strip() == str(on)


@pytest.mark.parametrize("name", ["history", "replies", "get", "image", "mentions", "catchup", "search"])
def test_message_text_is_marked_untrusted(name):
    tools = {t.name: t for t in asyncio.run(server.build_server().list_tools())}
    assert "UNTRUSTED" in (tools[name].description or "")


def test_the_instructions_start_with_catchup_or_mentions():
    instructions = server.build_server().instructions or ""
    assert "Start with `catchup`" in instructions
    assert "`mentions`" in instructions
    assert "COTILLA_EXPERIMENTAL" not in instructions


def test_the_instructions_name_the_experimental_routes(monkeypatch):
    monkeypatch.setattr(config, "EXPERIMENTAL", True)
    assert "`read` takes `until` and `unread`" in (server.build_server().instructions or "")
    monkeypatch.setattr(config, "READONLY", True)
    assert "COTILLA_EXPERIMENTAL" not in (server.build_server().instructions or "")


README = Path(__file__).parent.parent / "README.md"


@pytest.mark.skipif(not README.exists(), reason="the README is not shipped with the tests")
def test_the_readme_names_every_tool():
    readme = README.read_text()
    missing = [t.name for t in asyncio.run(server.build_server().list_tools()) if f"`{t.name}`" not in readme]
    assert missing == []
