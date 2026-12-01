"""A quoted reply in a chat (`send --reply-to`): the quote the Teams client writes, and what goes out."""

import json

import pytest

from cotilla import cli, ops, text
from cotilla.errors import CotillaError

GROUP = "19:team@thread.v2"
CHANNEL = "19:general@thread.tacv2"
ADA = "8:orgid:00000000-0000-4000-8000-000000000011"


def message(mid: str, content: str, mtype: str = "RichText/Html", **props: object) -> dict:
    return {
        "id": mid,
        "from": f"https://emea.ng.msg.teams.microsoft.com/v1/users/ME/contacts/{ADA}",
        "imdisplayname": "Ada <Example>",
        "originalarrivaltime": "2026-11-30T10:00:00.000Z",
        "messagetype": mtype,
        "content": content,
        "properties": props,
    }


@pytest.fixture
def team(recording):
    recording._conversations = [
        {"id": GROUP, "threadProperties": {"topic": "team"}},
        {"id": CHANNEL, "threadProperties": {"topic": "general"}},
    ]
    recording._messages = {
        GROUP: [
            message("1796151040310", "<p>is List&lt;String&gt; ok?</p>"),
            message("1796151040311", "<p>gone</p>", deletetime="1"),
            message("1796151040312", "<addmember/>", "ThreadActivity/AddMember"),
        ],
        CHANNEL: [message("1796151040313", "<p>a post</p>")],
    }
    return recording


ROW = {"id": "1796151040310", "fromId": ADA, "from": "Ada <Example>", "text": "is List<String> ok?"}
ROW |= {"created": "2026-11-30T10:00:00.000Z"}


def test_the_quote_is_what_the_teams_client_writes():
    assert text.reply_quote(ROW) == (
        '<blockquote itemscope itemtype="http://schema.skype.com/Reply" itemid="1796151040310">'
        f'<strong itemprop="mri" itemid="{ADA}">Ada &lt;Example&gt;</strong>'
        '<span itemprop="time" itemid="1796151040310"></span>'
        '<p itemprop="preview">is List&lt;String&gt; ok?</p></blockquote>\n'
    )


def test_the_quote_cuts_a_long_message_to_one_line():
    quote = text.reply_quote(ROW | {"text": "word\n" * 100})
    preview = quote.split('itemprop="preview">')[1].split("</p>")[0]
    assert "\n" not in preview
    assert len(preview) <= text.REPLY_PREVIEW + 2
    assert preview.endswith("…")


def test_the_quote_refuses_an_id_that_is_not_digits():
    with pytest.raises(CotillaError, match="a message id is digits"):
        text.reply_quote(ROW | {"id": '1" onclick="x'})


def test_the_quoted_property_names_the_message_its_sender_and_time():
    assert text.quoted_property(ROW) == [{"messageId": 1796151040310, "sender": ADA, "time": 1796032800000}]


def test_a_quote_reads_back_as_a_quote():
    sent = text.reply_quote(ROW) + "<p>yes</p>"
    assert text.text_of(sent) == "> Ada <Example>: is List<String> ok?\nyes"


def test_send_reply_to_is_a_dry_run_with_the_quote(team):
    r = ops.op_send("team", "yes", reply_to="1796151040310")
    assert r["dryRun"] is True
    assert r["replyTo"] == {"id": "1796151040310", "from": "Ada <Example>", "text": "is List<String> ok?"}
    assert r["html"].startswith('<blockquote itemscope itemtype="http://schema.skype.com/Reply"')
    assert r["html"].endswith("<p>yes</p>")
    assert team.calls == []


def test_send_reply_to_sends_the_quote_and_the_quoted_property(team):
    preview = ops.op_send("team", "yes", reply_to="1796151040310")
    ops.op_send("team", "yes", True, reply_to="1796151040310", confirm=preview["confirm"])
    [(_, conv, content, subject, props)] = team.calls
    assert (conv, subject, content) == (GROUP, None, preview["html"])
    assert props == {"qtdMsgs": [{"messageId": 1796151040310, "sender": ADA, "time": 1796032800000}]}


def test_the_confirm_token_binds_the_quoted_message(team):
    preview = ops.op_send("team", "yes", reply_to="1796151040310")
    with pytest.raises(CotillaError, match="changed since the preview"):
        ops.op_send("team", "yes", True, confirm=preview["confirm"])
    assert team.calls == []


@pytest.mark.usefixtures("team")
def test_a_channel_takes_a_thread_not_a_quote():
    with pytest.raises(CotillaError, match="reply under the post with thread"):
        ops.op_send("general", "yes", reply_to="1796151040313")


@pytest.mark.parametrize("mid", ["1796151040311", "1796151040312"])
@pytest.mark.usefixtures("team")
def test_a_deleted_message_or_an_event_cannot_be_quoted(mid):
    with pytest.raises(CotillaError, match="cannot be quoted"):
        ops.op_send("team", "yes", reply_to=mid)


@pytest.mark.usefixtures("team")
def test_a_missing_message_cannot_be_quoted():
    with pytest.raises(CotillaError, match="no message 99"):
        ops.op_send("team", "yes", reply_to="99")


@pytest.mark.usefixtures("team")
def test_cli_send_shows_what_it_replies_to(capsys):
    cli.main(["send", "--chat", "team", "--text", "yes", "--reply-to", "1796151040310"])
    out = capsys.readouterr().out
    assert "in reply to Ada <Example> #1796151040310: is List<String> ok?" in out


def test_teams_send_adds_the_properties(teams, http):
    url = f"{teams.sk['chat']}/v1/users/ME/conversations/19%3Ateam%40thread.v2/messages"
    http.post(url, json={})
    quoted = [{"messageId": 1, "sender": ADA, "time": 1}]
    teams.send(GROUP, "<p>yes</p>", props={"qtdMsgs": quoted})
    assert json.loads(http.calls[0].request.body)["properties"] == {"importance": "", "qtdMsgs": quoted}
