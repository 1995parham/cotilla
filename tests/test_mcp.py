"""The MCP surface as a client sees it: a CotillaError reaches the model with its text."""

import asyncio
from typing import Any

import pytest
from mcp import Client
from mcp.types import CallToolResult, TextContent

from cotilla import auth, ops, server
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
    assert set(tools["history"].input_schema["properties"]) == {"chat", "since", "limit", "thread"}
    assert tools["history"].input_schema["required"] == ["chat"]


@pytest.mark.usefixtures("teams")
def test_request_exception_becomes_tool_error():
    """The network guard refuses the conversations request; the client reads which host failed."""
    result = call("chats")
    assert result.is_error
    assert "GET emea.ng.msg.teams.microsoft.com: ConnectionError" in text(result)
