"""Regressions from the first run against a live account, each on an anonymised copy of the shape the
real data had: invented names and ids, the real structure."""

import pytest
from conftest import CHAT, ME, RecordingTeams

from cotilla import cli, ops, text

GROUP = "19:0123456789abcdef0123456789abcdef@thread.v2"
ADA = "8:orgid:00000000-0000-4000-8000-000000000011"


def raw(mid: str, content: str, mtype: str = "RichText/Html", sender: str = ADA, **over: object) -> dict:
    """A chat service message as the live history returned it."""
    return {
        "id": mid,
        "from": f"{CHAT}/v1/users/ME/contacts/{sender}",
        "imdisplayname": "Me" if sender == ME else "Ada Example",
        "originalarrivaltime": f"2026-11-30T10:{int(mid):02d}:00.000Z",
        "messagetype": mtype,
        "contenttype": "text",
        "content": content,
        **over,
    }


def use(monkeypatch, conversations: list[dict] | None = None, messages: dict | None = None) -> RecordingTeams:
    fake = RecordingTeams(conversations=conversations, messages=messages)
    monkeypatch.setattr(ops, "Teams", lambda: fake)
    return fake


# paragraphs: the chat service puts "\n\r\n\n\r\n" between them

PARAGRAPHS = "<p>line one 🙏</p>\n\r\n\n\r\n<p>line two</p>\n\r\n  \n\r\n<p>&nbsp;</p>\r\n<p>line three</p>"


@pytest.mark.parametrize(
    ("content", "mtype"),
    [
        ("line one 🙏\n\r\n\n\r\nline two  \r\n \t \r\n\r\nline three", "Text"),
        ("line one 🙏\n\r\n\n\r\nline two\r\n   \r\nline three", "RichText/Html"),
        (PARAGRAPHS, "RichText/Html"),
    ],
)
def test_no_line_holds_only_spaces(content, mtype):
    shown = text.text_of(content, mtype)
    assert "\r" not in shown
    assert all(line == line.rstrip() for line in shown.split("\n"))
    assert "\n\n\n" not in shown
    assert shown.replace("\n\n", "\n") == "line one 🙏\nline two\nline three"


def test_history_and_get_show_the_paragraphs_with_one_blank_line(monkeypatch, capsys):
    use(monkeypatch, messages={GROUP: [raw("1", "line one 🙏\n\r\n\n\r\nline two")]})
    assert ops.op_history(GROUP)["messages"][0]["text"] == "line one 🙏\n\nline two"
    cli.main(["get", "--chat", GROUP, "--message", "1"])
    assert "  line one 🙏\n\n  line two\n" in capsys.readouterr().out


def test_tidy_keeps_the_indent_of_a_line():
    assert text.tidy("a\r\n    indented\rb") == "a\n    indented\nb"
