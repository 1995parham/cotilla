"""The argument parser and the MCP tool list.

Every subcommand parses with its minimal arguments, send defaults to a dry run,
the read commands offer --json, and the MCP server exposes one tool per
operation. A typo otherwise shows only when someone runs that one command.
"""

import asyncio

import pytest

import cotilla as c

MINIMAL = {
    "login": [],
    "logout": [],
    "mcp": [],
    "whoami": [],
    "chats": [],
    "waiting": [],
    "history": ["--chat", "x"],
    "search": ["--query", "x"],
    "sections": [],
    "channels": [],
    "send": ["--chat", "x", "--text", "hi"],
    "read": ["--chat", "x"],
    "section": ["--name", "x", "--chat", "y"],
    "notify": ["--chat", "x", "--level", "off"],
    "show-channel": ["--chat", "x"],
    "alias": [],
}
READS = ["whoami", "chats", "waiting", "history", "search", "sections", "channels"]


@pytest.mark.parametrize("cmd", sorted(MINIMAL))
def test_every_command_parses(cmd):
    args = c.build_parser().parse_args([cmd, *MINIMAL[cmd]])
    assert args.cmd == cmd


def test_send_is_a_dry_run_by_default():
    args = c.build_parser().parse_args(["send", *MINIMAL["send"]])
    assert args.yes is False


@pytest.mark.parametrize("cmd", READS)
def test_reads_offer_json(cmd):
    args = c.build_parser().parse_args([cmd, *MINIMAL[cmd], "--json"])
    assert args.json is True


def test_notify_levels_match_the_table():
    with pytest.raises(SystemExit):
        c.build_parser().parse_args(["notify", "--chat", "x", "--level", "loud"])


def test_mcp_tools():
    tools = asyncio.run(c.build_server().list_tools())
    names = {t.name for t in tools}
    assert names == {
        "whoami",
        "chats",
        "waiting",
        "history",
        "search",
        "sections",
        "channels",
        "send",
        "read",
        "section",
        "notify",
        "show_channel",
    }
    send = next(t for t in tools if t.name == "send")
    assert send.input_schema["properties"]["yes"]["default"] is False


def test_mcp_tool_annotations():
    tools = {t.name: t for t in asyncio.run(c.build_server().list_tools())}
    assert tools["history"].annotations.read_only_hint is True
    assert tools["send"].annotations.read_only_hint is False
    assert tools["send"].annotations.open_world_hint is True
