"""The argument parser and the MCP tool list.

Every subcommand parses with its minimal arguments, send defaults to a dry run,
the read commands offer --json, and the MCP server exposes one tool per
operation. A typo otherwise shows only when someone runs that one command.
"""

import argparse
import asyncio
import json

import pytest
import requests
from mcp.types import ToolAnnotations

import cotilla
from cotilla import cli, config, server
from cotilla.errors import CotillaError

MINIMAL = {
    "login": [],
    "logout": [],
    "mcp": [],
    "whoami": [],
    "chats": [],
    "waiting": [],
    "history": ["--chat", "x"],
    "search": ["--query", "x"],
    "get": ["--chat", "x", "--message", "1"],
    "mentions": [],
    "calls": [],
    "calendar": [],
    "replies": ["--chat", "x", "--post", "1"],
    "catchup": [],
    "sections": [],
    "channels": [],
    "send": ["--chat", "x", "--text", "hi"],
    "read": ["--chat", "x"],
    "section": ["--name", "x", "--chat", "y"],
    "notify": ["--chat", "x", "--level", "off"],
    "show-channel": ["--chat", "x"],
    "leave": ["--chat", "x"],
    "call-login": [],
    "call": ["--chat", "x"],
    "alias": [],
    "image": ["--chat", "x", "--message", "1"],
    "groups": [],
    "broadcast": ["--group", "on-call", "--text", "hi"],
    "react": ["--chat", "x", "--message", "1"],
    "edit": ["--chat", "x", "--message", "1", "--text", "hi"],
    "delete": ["--chat", "x", "--message", "1"],
    "open-chat": ["--user", "x"],
    "picture": ["--chat", "x", "--file", "a.png"],
    "rename": ["--chat", "x", "--name", "y"],
    "listen": ["--chat", "x"],
    "members": ["--chat", "x"],
    "export": ["--chat", "x", "--out", "y"],
    "index": [],
}
READS = [
    "whoami",
    "chats",
    "waiting",
    "catchup",
    "history",
    "get",
    "image",
    "replies",
    "mentions",
    "calls",
    "calendar",
    "search",
    "sections",
    "channels",
    "groups",
]


@pytest.mark.parametrize("cmd", sorted(MINIMAL))
def test_every_command_parses(cmd):
    args = cli.build_parser().parse_args([cmd, *MINIMAL[cmd]])
    assert args.cmd == cmd


@pytest.mark.parametrize("cmd", ["send", "broadcast", "react", "picture", "rename", "edit", "delete", "call"])
def test_writes_to_people_are_dry_runs_by_default(cmd):
    args = cli.build_parser().parse_args([cmd, *MINIMAL[cmd]])
    assert args.yes is False


def test_broadcast_takes_text_or_file_not_both():
    with pytest.raises(SystemExit):
        cli.build_parser().parse_args(["broadcast", "--group", "g", "--text", "a", "--file", "b"])


@pytest.mark.parametrize("cmd", READS)
def test_reads_offer_json(cmd):
    args = cli.build_parser().parse_args([cmd, *MINIMAL[cmd], "--json"])
    assert args.json is True


def test_notify_levels_match_the_table():
    with pytest.raises(SystemExit):
        cli.build_parser().parse_args(["notify", "--chat", "x", "--level", "loud"])


def test_mcp_tools():
    tools = asyncio.run(server.build_server().list_tools())
    names = {t.name for t in tools}
    assert names == {
        "whoami",
        "chats",
        "waiting",
        "history",
        "get",
        "replies",
        "mentions",
        "calls",
        "calendar",
        "catchup",
        "search",
        "listen",
        "members",
        "sections",
        "channels",
        "send",
        "read",
        "section",
        "notify",
        "show_channel",
        "leave",
        "groups",
        "image",
        "broadcast",
        "react",
        "edit",
        "delete",
        "open_chat",
        "picture",
        "rename",
        "call",
    }
    send = next(t for t in tools if t.name == "send")
    assert send.input_schema["properties"]["yes"]["default"] is False
    broadcast = next(t for t in tools if t.name == "broadcast")
    assert broadcast.input_schema["properties"]["yes"]["default"] is False
    for name in ("react", "picture", "rename"):
        tool = next(t for t in tools if t.name == name)
        assert tool.input_schema["properties"]["yes"]["default"] is False


def test_mcp_tool_annotations():
    tools = {t.name: t.annotations for t in asyncio.run(server.build_server().list_tools())}

    def annotations(name: str) -> ToolAnnotations:
        a = tools[name]
        assert a is not None, f"{name} has no annotations"
        return a

    assert annotations("history").read_only_hint is True
    assert annotations("send").read_only_hint is False
    assert annotations("send").open_world_hint is True
    assert annotations("groups").read_only_hint is True
    assert annotations("broadcast").open_world_hint is True
    assert annotations("show_channel").read_only_hint is False
    assert annotations("leave").destructive_hint is True
    assert annotations("react").open_world_hint is True
    assert annotations("picture").open_world_hint is True
    assert annotations("call").read_only_hint is False
    assert annotations("call").open_world_hint is True


def test_react_defaults_to_like():
    args = cli.build_parser().parse_args(["react", "--chat", "x", "--message", "1"])
    assert args.emoji == "like"
    assert args.remove is False


def test_send_takes_several_images():
    args = cli.build_parser().parse_args(["send", "--chat", "x", "--text", "t", "--image", "a.png", "--image", "b.jpg"])
    assert args.image == ["a.png", "b.jpg"]


def test_mcp_server_reports_the_package_version():
    mcp = server.build_server()
    assert (mcp.name, mcp.version) == ("cotilla", cotilla.__version__)


def test_main_prints_a_cotilla_error_and_exits(monkeypatch):
    def fail(_args):
        raise CotillaError("not logged in")

    monkeypatch.setattr(cli, "run", fail)
    with pytest.raises(SystemExit, match=r"^cotilla: not logged in$"):
        cli.main(["whoami"])


@pytest.mark.parametrize(
    ("error", "shown"),
    [
        (
            requests.ConnectionError(request=requests.Request("GET", "https://acme.example/a?token=secret").prepare()),
            "cotilla: acme.example: ConnectionError",
        ),
        (requests.JSONDecodeError("Expecting value", "", 0), "cotilla: network: JSONDecodeError"),
    ],
)
def test_main_network_error_is_reported(monkeypatch, error, shown):
    def fail(_args):
        raise error

    monkeypatch.setattr(cli, "run", fail)
    with pytest.raises(SystemExit) as e:
        cli.main(["whoami"])
    assert e.value.code == shown


def test_every_command_has_one_handler():
    sub = next(a for a in cli.build_parser()._actions if isinstance(a, argparse._SubParsersAction))
    assert set(cli.COMMANDS) == set(sub.choices) == set(MINIMAL)


def test_run_dispatches_to_the_command(monkeypatch, capsys):
    me = {"name": "Ada Example", "upn": "ada@acme.example", "me": "8:orgid:x", "chat": "emea"}
    monkeypatch.setattr(cli, "op_whoami", lambda: me)
    cli.main(["whoami"])
    assert capsys.readouterr().out == "Ada Example <ada@acme.example>  8:orgid:x  via emea\n"
    cli.main(["whoami", "--json"])
    assert json.loads(capsys.readouterr().out) == me


def test_send_prints_the_dry_run(monkeypatch, capsys):
    preview = {"dryRun": True, "to": "19:prod@thread.v2", "title": "alerts-prod", "html": "<p>hi</p>", "images": []}
    monkeypatch.setattr(cli, "op_send", lambda *_, **__: preview)
    cli.main(["send", "--chat", "alerts-prod", "--text", "hi"])
    assert capsys.readouterr().out == (
        "DRY RUN — would post to alerts-prod (19:prod@thread.v2):\n<p>hi</p>\n\nre-run with --yes to send\n"
    )


def test_logout_removes_the_token_caches(capsys):
    config.TOKEN.parent.mkdir(parents=True, exist_ok=True)
    config.SKYPE.parent.mkdir(parents=True, exist_ok=True)
    config.TOKEN.write_text("{}")
    config.SKYPE.write_text("{}")
    config.LEGACY_SKYPE.write_text("{}")
    config.names_path().write_text("{}")
    cli.main(["logout"])
    assert not config.TOKEN.exists()
    assert not config.SKYPE.exists()
    assert not config.LEGACY_SKYPE.exists()
    assert not config.names_path().exists()
    assert capsys.readouterr().out == "removed the token caches and the name cache\n"
