"""What each command prints, with the operations patched to canned results."""

import os
import time

import pytest

from cotilla import cli

CHAT = {
    "id": "19:alerts-prod@thread.v2",
    "title": "alerts-prod",
    "kind": "group",
    "unread": True,
    "last": "2026-10-01T09:30:00Z",
    "lastFrom": "Ada Example",
    "lastText": "disk full\non node-1",
}
MESSAGE = {
    "id": "1",
    "created": "2026-10-01T09:30:00Z",
    "from": "Ada Example",
    "edited": True,
    "subject": "Incident",
    "text": "disk full\non node-1",
    "files": ["df.png", None],
    "reactions": [{"key": "like", "count": 2, "mine": True}, {"key": "heart", "count": 1, "mine": False}],
}
IMAGE = {"path": "a.png", "width": 800, "height": 400}


@pytest.fixture(autouse=True)
def utc():
    """Print times in UTC, whatever the machine's zone, and restore the zone afterwards."""
    saved = os.environ.get("TZ")
    os.environ["TZ"] = "UTC"
    time.tzset()
    yield
    if saved is None:
        del os.environ["TZ"]
    else:
        os.environ["TZ"] = saved
    time.tzset()


def out(monkeypatch, capsys, argv: list[str], **ops: object) -> str:
    """Run `cotilla <argv>` with each op_<name> returning the given value."""
    for name, value in ops.items():
        monkeypatch.setattr(cli, f"op_{name}", lambda *_a, value=value, **_k: value)
    cli.main(argv)
    return capsys.readouterr().out


def test_chats(monkeypatch, capsys):
    assert out(monkeypatch, capsys, ["chats"], chats=[CHAT]) == (
        "● 2026-10-01 09:30  alerts-prod  [group]\n    19:alerts-prod@thread.v2\n    Ada Example: disk full on node-1\n"
    )


def test_waiting_prints_a_chat_with_no_text(monkeypatch, capsys):
    quiet = {**CHAT, "unread": False, "last": None, "lastFrom": None, "lastText": None}
    assert out(monkeypatch, capsys, ["waiting"], waiting=[quiet]) == (
        "  ?  alerts-prod  [group]\n    19:alerts-prod@thread.v2\n"
    )


def test_history(monkeypatch, capsys):
    text = out(monkeypatch, capsys, ["history", "--chat", "alerts-prod"], history={"messages": [MESSAGE]})
    assert text == (
        "[2026-10-01 09:30] Ada Example (edited)  #1\n"
        "  ## Incident\n"
        "  disk full\n"
        "  on node-1\n"
        "  📎 df.png\n"
        "  like 2 (you)  heart 1\n"
        "\n"
    )


def test_history_of_a_bare_message(monkeypatch, capsys):
    bare = {**MESSAGE, "edited": False, "subject": None, "text": None, "files": [], "reactions": []}
    text = out(monkeypatch, capsys, ["history", "--chat", "x"], history={"messages": [bare]})
    assert text == "[2026-10-01 09:30] Ada Example  #1\n\n"


def test_history_compact(monkeypatch, capsys):
    row = {"id": "2", "from": "Ada", "created": "2026-10-01T09:30:00Z", "kind": "text", "text": "disk full…"}
    compact = {**row, "files": ["log.txt"], "reactions": [{"key": "like", "count": 1, "mine": False}]}
    text = out(monkeypatch, capsys, ["history", "--chat", "x", "--compact"], history={"messages": [compact]})
    assert text == "[2026-10-01 09:30] Ada  #2\n  disk full…\n  📎 log.txt\n  like 1\n\n"


def test_search(monkeypatch, capsys):
    hit = {
        "created": "2026-10-01T09:30:00Z",
        "from": "Ada Example",
        "chat": "alerts-prod",
        "id": "1",
        "snippet": "disk full",
    }
    skipped = {"chatId": "19:old@thread.v2", "chat": "old-team", "error": "chatsvc GET … -> HTTP 403"}
    found = {"hits": [hit], "total": 1, "truncated": False, "skipped": [skipped]}
    assert out(monkeypatch, capsys, ["search", "--query", "disk"], search=found) == (
        "[2026-10-01 09:30] Ada Example  in alerts-prod  #1\n  disk full\n\n"
    )
    monkeypatch.setattr(cli, "op_search", lambda *_a: found)
    cli.main(["search", "--query", "disk"])
    assert capsys.readouterr().err == "skipped old-team: chatsvc GET … -> HTTP 403\n"


def test_search_full_and_truncated(monkeypatch, capsys):
    hit = {"created": "2026-10-01T09:30:00Z", "from": "Ada", "chat": "alerts-prod", "id": "2", "text": "disk\nfull"}
    found = {"hits": [hit], "total": 4, "truncated": True, "skipped": []}
    monkeypatch.setattr(cli, "op_search", lambda *_a: found)
    cli.main(["search", "--query", "disk"])
    printed = capsys.readouterr()
    assert printed.out == "[2026-10-01 09:30] Ada  in alerts-prod  #2\n  disk full\n\n"
    assert printed.err == "1 of 4 matches shown, newest first: raise --limit or narrow --query\n"


def test_search_passes_limit_and_full(monkeypatch, capsys):
    seen = []
    monkeypatch.setattr(cli, "op_search", lambda *a: seen.append(a) or {"hits": [], "skipped": []})
    cli.main(["search", "--query", "disk"])
    cli.main(["search", "--query", "disk", "--days", "3", "--chats", "9", "--limit", "5", "--full"])
    assert seen == [("disk", 14, 50, 30, False), ("disk", 3, 9, 5, True)]
    assert capsys.readouterr().out == ""


def test_sections(monkeypatch, capsys):
    section = {"name": "On call", "type": "UserCreated", "count": 2, "id": "f1"}
    assert out(monkeypatch, capsys, ["sections"], sections=[section]) == "On call  [UserCreated]  2 item(s)  f1\n"


def test_channels(monkeypatch, capsys):
    rows = [
        {"member": True, "teamName": "Acme", "channel": "General", "id": "19:a@thread.tacv2"},
        {"member": False, "teamName": "Acme", "channel": "Hidden", "id": "19:b@thread.tacv2"},
    ]
    assert out(monkeypatch, capsys, ["channels"], channels=rows) == (
        "✓ Acme / General  19:a@thread.tacv2\n  Acme / Hidden  19:b@thread.tacv2\n"
    )


def test_groups(monkeypatch, capsys):
    groups = {"on-call": ["alerts-prod", "alerts-stage"], "all": ["general"]}
    assert out(monkeypatch, capsys, ["groups"], groups=groups) == "all: general\non-call: alerts-prod, alerts-stage\n"


def broadcast_result(dry: bool) -> dict:
    return {
        "dryRun": dry,
        "group": "on-call",
        "subject": None,
        "html": "<p>hi</p>",
        "targets": [
            {"ref": "alerts-prod", "id": "19:a@thread.v2", "sent": not dry},
            {"ref": "gone", "id": None, "error": "no chat matches 'gone'"},
        ],
    }


def test_broadcast_dry_run(monkeypatch, capsys):
    argv = ["broadcast", "--group", "on-call", "--text", "hi"]
    text = out(monkeypatch, capsys, argv, broadcast=broadcast_result(True))
    assert text == (
        "  alerts-prod  19:a@thread.v2  would send\n"
        "  gone    error: no chat matches 'gone'\n"
        "\nDRY RUN — on-call, subject None:\n<p>hi</p>\n\nre-run with --yes to send\n"
    )


def test_broadcast_reads_the_file(monkeypatch, capsys, tmp_path):
    note = tmp_path / "note.md"
    note.write_text("from a file")
    seen: list[str] = []

    def broadcast(_group, text, *_rest):
        seen.append(text)
        return broadcast_result(False)

    monkeypatch.setattr(cli, "op_broadcast", broadcast)
    cli.main(["broadcast", "--group", "on-call", "--file", str(note), "--yes"])
    assert seen == ["from a file"]
    assert capsys.readouterr().out.startswith("  alerts-prod  19:a@thread.v2  sent\n")


def test_send_with_images(monkeypatch, capsys):
    sent = {"dryRun": False, "to": "alerts-prod", "html": "<p>hi</p>", "images": [IMAGE]}
    text = out(monkeypatch, capsys, ["send", "--chat", "alerts-prod", "--text", "hi", "--yes"], send=sent)
    assert text == "sent to alerts-prod\n  🖼 a.png (800×400)\n"


@pytest.mark.parametrize(
    ("dry", "remove", "shown"),
    [
        (
            True,
            False,
            "DRY RUN — would add like on #1 by Ada Example in alerts-prod:\n  disk full\n\nre-run with --yes\n",
        ),
        (False, True, "done: take back like on #1 by Ada Example in alerts-prod:\n  disk full\n"),
    ],
)
def test_react(monkeypatch, capsys, dry, remove, shown):
    r = {"dryRun": dry, "remove": remove, "reaction": "like", "message": "1", "from": "Ada Example"}
    r |= {"chat": "alerts-prod", "text": "disk full"}
    assert out(monkeypatch, capsys, ["react", "--chat", "alerts-prod", "--message", "1"], react=r) == shown


@pytest.mark.parametrize(
    ("dry", "shown"),
    [
        (True, "DRY RUN — would set alerts-prod (19:prod@thread.v2) picture <- a.png (800×400)\n\nre-run with --yes\n"),
        (False, "set alerts-prod (19:prod@thread.v2) picture <- a.png (800×400)\n"),
    ],
)
def test_picture(monkeypatch, capsys, dry, shown):
    r = {
        "dryRun": dry,
        "chat": "19:prod@thread.v2",
        "title": "alerts-prod",
        "file": "a.png",
        "width": 800,
        "height": 400,
    }
    assert out(monkeypatch, capsys, ["picture", "--chat", "alerts-prod", "--file", "a.png"], picture=r) == shown


@pytest.mark.parametrize(
    ("dry", "shown"),
    [
        (True, "DRY RUN — would rename alerts-prod (19:prod@thread.v2) -> Alerts\n\nre-run with --yes\n"),
        (False, "renamed alerts-prod (19:prod@thread.v2) -> Alerts\n"),
    ],
)
def test_rename(monkeypatch, capsys, dry, shown):
    r = {"dryRun": dry, "chat": "19:prod@thread.v2", "title": "alerts-prod", "name": "Alerts"}
    assert out(monkeypatch, capsys, ["rename", "--chat", "alerts-prod", "--name", "Alerts"], rename=r) == shown


def test_open_chat(monkeypatch, capsys):
    chat = "19:me_00000000-0000-4000-8000-000000000001@unq.gbl.spaces"
    done = {"dryRun": False, "user": "8:orgid:x", "id": chat}
    assert out(monkeypatch, capsys, ["open-chat", "--user", "x", "--yes"], open_chat=done) == chat + "\n"


def test_open_chat_dry_run(monkeypatch, capsys):
    dry = {"dryRun": True, "user": "8:orgid:x", "confirm": "abc"}
    assert out(monkeypatch, capsys, ["open-chat", "--user", "x"], open_chat=dry) == (
        "DRY RUN — would open the one-on-one with 8:orgid:x\n\nre-run with --yes\n"
    )


CHANNEL = {"id": "19:b@thread.tacv2", "team": "Acme", "channel": "Hidden"}


@pytest.mark.parametrize(
    ("dry", "shown"),
    [
        (True, "DRY RUN — would join and show:\n  Acme / Hidden  19:b@thread.tacv2\n\nre-run with --yes\n"),
        (False, "shown Acme / Hidden  19:b@thread.tacv2\n"),
    ],
)
def test_show_channel(monkeypatch, capsys, dry, shown):
    r = {"dryRun": dry, "channels": [CHANNEL]}
    assert out(monkeypatch, capsys, ["show-channel", "--chat", "x"], show_channel=r) == shown


LEFT = [
    {"id": "19:a@thread.v2", "kind": "group", "title": "Lunch"},
    {"id": "19:g@thread.tacv2", "kind": "team", "title": "Acme", "channels": ["General", "Hidden"]},
]


@pytest.mark.parametrize(
    ("dry", "shown"),
    [
        (
            True,
            "DRY RUN — would leave:\n  group Lunch (19:a@thread.v2)\n"
            "  team Acme (19:g@thread.tacv2): General, Hidden\n\nre-run with --yes\n",
        ),
        (False, "left group Lunch (19:a@thread.v2)\nleft team Acme (19:g@thread.tacv2): General, Hidden\n"),
    ],
)
def test_leave(monkeypatch, capsys, dry, shown):
    r = {"dryRun": dry, "left": LEFT}
    assert out(monkeypatch, capsys, ["leave", "--chat", "x"], leave=r) == shown


def test_leave_says_what_failed_and_exits_with_an_error(monkeypatch, capsys):
    monkeypatch.setattr(cli, "op_leave", lambda *_a: {"dryRun": False, "left": [{**LEFT[0], "error": "403"}, LEFT[1]]})
    with pytest.raises(SystemExit) as e:
        cli.main(["leave", "--chat", "x", "--yes"])
    assert "1 of 2 failed" in str(e.value)
    printed = capsys.readouterr().out
    assert "not left group Lunch (19:a@thread.v2): 403\nleft team Acme" in printed


def test_read(monkeypatch, capsys):
    done = {
        "read": ["19:a@thread.v2"],
        "upTo": {"19:a@thread.v2": "7"},
        "skipped": [{"ref": "old", "chatId": "19:o@thread.v2", "reason": "gone"}],
    }
    monkeypatch.setattr(cli, "op_read", lambda *_a: done)
    cli.main(["read", "--chat", "x"])
    printed = capsys.readouterr()
    assert printed.out == "marked read 19:a@thread.v2 up to #7\n"
    assert printed.err == "skipped old: gone\n"


@pytest.mark.parametrize(
    ("argv", "op"),
    [
        (["section", "--name", "On call", "--chat", "x"], "section"),
        (["notify", "--chat", "x", "--level", "off"], "notify"),
    ],
)
def test_line_commands(monkeypatch, capsys, argv, op):
    assert out(monkeypatch, capsys, argv, **{op: ["first", "second"]}) == "first\nsecond\n"


def test_alias(monkeypatch, capsys):
    aliases = {"prod": "19:a@thread.v2", "alerts": "19:b@thread.v2"}
    assert out(monkeypatch, capsys, ["alias"], alias=aliases) == (
        f"{'alerts':24} 19:b@thread.v2\n{'prod':24} 19:a@thread.v2\n"
    )


def test_login(monkeypatch, capsys):
    monkeypatch.setattr(cli, "login", lambda: "ada@acme.example")
    cli.main(["login"])
    assert capsys.readouterr().out == "logged in as ada@acme.example\n"


def test_mcp_serves_over_stdio(monkeypatch):
    transports: list[str] = []

    class Server:
        def run(self, transport: str) -> None:
            transports.append(transport)

    monkeypatch.setattr(cli, "build_server", Server)
    cli.main(["mcp"])
    assert transports == ["stdio"]


def test_get_prints_the_message_between_its_neighbours(monkeypatch, capsys):
    before, after = {**MESSAGE, "id": "0", "edited": False}, {**MESSAGE, "id": "2", "edited": False}
    got = {"id": CHAT["id"], "message": MESSAGE, "before": [before], "after": [after]}
    text = out(monkeypatch, capsys, ["get", "--chat", "alerts-prod", "--message", "1", "--context", "1"], get=got)
    assert [line for line in text.splitlines() if line.startswith("[")] == [
        "[2026-10-01 09:30] Ada Example  #0",
        "[2026-10-01 09:30] Ada Example (edited)  #1",
        "[2026-10-01 09:30] Ada Example  #2",
    ]


def test_mentions(monkeypatch, capsys):
    row = {
        "kind": "mention",
        "chat": None,
        "chatId": "19:general@thread.tacv2",
        "id": "5",
        "from": "Ada Example",
        "created": "2026-10-01T09:30:00Z",
        "text": "can you look?",
        "link": "https://teams.microsoft.com/l/message/x/5",
    }
    found = {"mentions": [row], "source": "feed", "truncated": True, "skipped": [{"chat": "a", "error": "403"}]}
    monkeypatch.setattr(cli, "op_mentions", lambda *_a: found)
    cli.main(["mentions"])
    printed = capsys.readouterr()
    assert printed.out == (
        "[2026-10-01 09:30] mention  Ada Example  in 19:general@thread.tacv2  #5\n"
        "  can you look?\n  https://teams.microsoft.com/l/message/x/5\n\n"
    )
    assert printed.err == "more remain: raise --limit or lower --days\nskipped a: 403\n"


def test_catchup(monkeypatch, capsys):
    chat = {"chatId": CHAT["id"], "chat": "alerts-prod", "kind": "group", "messages": [MESSAGE], "more": True}
    monkeypatch.setattr(cli, "op_catchup", lambda *_a: {"chats": [chat], "skipped": [{"chat": "b", "error": "403"}]})
    cli.main(["catchup", "--section", "Alerts"])
    printed = capsys.readouterr()
    assert printed.out.startswith("== alerts-prod  [group]  19:alerts-prod@thread.v2\n\n[2026-10-01 09:30] Ada Example")
    assert printed.err == "more new messages in alerts-prod: raise --per-chat\nskipped b: 403\n"


def test_read_unread(monkeypatch, capsys):
    done = {"read": ["19:a@thread.v2"], "upTo": {"19:a@thread.v2": None}, "skipped": []}
    seen = []
    monkeypatch.setattr(cli, "op_read", lambda *a: seen.append(a) or done)
    cli.main(["read", "--chat", "x", "--unread"])
    assert capsys.readouterr().out == "marked unread 19:a@thread.v2\n"
    assert seen == [(["x"], None, True)]


def test_edit_prints_the_dry_run(monkeypatch, capsys):
    r = {"dryRun": True, "chat": "19:a", "title": "a", "message": "1", "was": "teh", "html": "<p>the</p>"}
    r["keeps"] = {"quote": True, "images": 2, "files": ["plan.pdf"]}
    text = out(monkeypatch, capsys, ["edit", "--chat", "a", "--message", "1", "--text", "the"], edit=r)
    assert text == (
        "DRY RUN — would edit #1 in a (19:a):\n  was: teh\n  keeps: the quoted message, 2 image(s), plan.pdf\n"
        "  now: <p>the</p>\n\nre-run with --yes\n"
    )
    argv = ["edit", "--chat", "a", "--message", "1", "--text", "the"]
    text = out(monkeypatch, capsys, argv, edit=r | {"dryRun": False})
    assert text == "edited #1 in a (19:a):\n  was: teh\n  keeps: the quoted message, 2 image(s), plan.pdf\n"


def test_delete_prints_the_dry_run(monkeypatch, capsys):
    r = {"dryRun": True, "chat": "19:a", "title": None, "message": "1", "text": "oops"}
    text = out(monkeypatch, capsys, ["delete", "--chat", "a", "--message", "1"], delete=r)
    assert text == "DRY RUN — would delete #1 in 19:a:\n  oops\n\nre-run with --yes\n"
    text = out(monkeypatch, capsys, ["delete", "--chat", "a", "--message", "1"], delete=r | {"dryRun": False})
    assert text == "deleted #1 in 19:a:\n  oops\n"


def test_replies_and_reply_counts(monkeypatch, capsys):
    post = {**MESSAGE, "edited": False, "replyCount": 2}
    text = out(monkeypatch, capsys, ["replies", "--chat", "General", "--post", "1"], replies={"messages": [post]})
    assert text.startswith("[2026-10-01 09:30] Ada Example  #1  (2 replies)\n")
