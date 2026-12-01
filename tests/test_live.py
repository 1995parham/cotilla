"""Regressions from the first run against a live account, each on an anonymised copy of the shape the
real data had: invented names and ids, the real structure."""

import asyncio
import base64
import html
import json
import os
import random
import re
import stat
import threading
import time
from collections.abc import Iterator
from datetime import UTC, datetime, timedelta

import pytest
import test_calls
from conftest import CHAT, ME, RecordingTeams
from mcp import Client
from mcp.types import CallToolResult, TextContent

from cotilla import cli, config, ops, server, text
from cotilla.errors import CotillaError
from cotilla.text import utc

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


# Workflows alerts: catchup shows them as history does

ALERT_HTML = (
    '<p><strong>🔗 <a href="https://alertmanager.example/#/alerts">View in Alertmanager</a></strong></p>\r\n'
    "<ul>\r\n<li>🔥 Pod api-7f9c has restarted 3 times</li>\r\n<li>🔥 Pod web-1a2b has restarted 5 times</li>\r\n</ul>"
)
ALERT_TEXT = "🔗 View in Alertmanager\n• 🔥 Pod api-7f9c has restarted 3 times\n• 🔥 Pod web-1a2b has restarted 5 times"


def workflows_card(*texts: str) -> str:
    """The URIObject a Workflows alert arrives as, its Adaptive Card in base64."""
    card = {
        "type": "AdaptiveCard",
        "version": "1.4",
        "body": [{"type": "TextBlock", "text": t, "wrap": True} for t in texts],
    }
    b64 = base64.b64encode(json.dumps(card).encode()).decode()
    return (
        '<URIObject type="SWIFT.1" url_thumbnail="https://example.com/thumb"><Title>Card</Title>'
        "<Description>Card - access it on https://go.skype.com/cards.unsupported.</Description>"
        f'<Swift b64="{b64}"/></URIObject>'
    )


ALERTS = [
    raw("1", workflows_card("Firing: KubePodCrashLooping", ALERT_HTML), "RichText/Media_Card"),
    raw("2", ALERT_HTML, "Text"),
    raw("3", html.escape(ALERT_HTML), "RichText/Html"),
]


@pytest.mark.parametrize("message", ALERTS, ids=["card", "text-typed", "escaped-twice"])
def test_an_alert_in_html_reads_as_text(message):
    shown = text.simplify_msg(message, ME)["text"]
    assert "<" not in shown
    assert shown.endswith(ALERT_TEXT)


def test_catchup_shows_an_alert_as_history_does(monkeypatch, capsys):
    now = datetime.now(UTC)
    msgs = [m | {"originalarrivaltime": utc(now - timedelta(minutes=10 - i))} for i, m in enumerate(ALERTS)]
    mark = int((now - timedelta(hours=1)).timestamp() * 1000)
    conv = {
        "id": GROUP,
        "threadProperties": {"topic": "alerts-prod"},
        "properties": {"consumptionhorizon": f"{mark};{mark};x"},
        "lastMessage": msgs[-1],
    }
    use(monkeypatch, conversations=[conv], messages={GROUP: msgs})
    history = [m["text"] for m in ops.op_history(GROUP)["messages"]]
    (chat,) = ops.op_catchup()["chats"]
    assert [m["text"] for m in chat["messages"]] == history
    assert all("<" not in t for t in history)
    cli.main(["catchup"])
    out = capsys.readouterr().out
    assert "<p>" not in out
    assert out.count("  • 🔥 Pod api-7f9c has restarted 3 times") == 3


def test_plain_text_that_only_mentions_a_tag_is_kept():
    assert text.text_of("use <p> for a paragraph", "Text") == "use <p> for a paragraph"


# chats: the preview of a control event

INITIATOR = "8:orgid:00000000-0000-4000-8000-000000000012"
ADD_MEMBER = (
    f"<addmember><eventtime>1796099481371</eventtime><initiator>{INITIATOR}</initiator>"
    f"<target>{ADA}</target><detailedtargetinfo><id>{ADA}</id><friendlyname>Ada Example</friendlyname>"
    "</detailedtargetinfo></addmember>"
)


def event(mtype: str, content: str) -> dict:
    """A control event as the last message of a conversation: from the thread, with no sender name."""
    return {
        "id": "1796099481371",
        "from": f"{CHAT}/v1/users/ME/contacts/{GROUP}",
        "originalarrivaltime": "2026-11-30T10:00:00.000Z",
        "messagetype": mtype,
        "contenttype": "text",
        "content": content,
    }


@pytest.mark.parametrize(
    ("mtype", "content", "shown"),
    [
        ("ThreadActivity/AddMember", ADD_MEMBER, "[members added]"),
        ("ThreadActivity/DeleteMember", "<deletemember><eventtime>1</eventtime></deletemember>", "[members removed]"),
        ("ThreadActivity/TopicUpdate", "<topicupdate><value>Ops</value></topicupdate>", "[topic changed]"),
        ("ThreadActivity/HistoryDisclosedUpdate", "<historydisclosedupdate/>", "[chat history shared]"),
        ("ThreadActivity/TabUpdated", "<tabupdated/>", "[tab updated]"),
        ("AddMember", ADD_MEMBER, "[members added]"),
        ("Control/Typing", "", "[typing]"),
    ],
)
def test_a_control_event_gets_a_short_preview(mtype, content, shown):
    conv = {"id": GROUP, "threadProperties": {"topic": "ops"}, "lastMessage": event(mtype, content)}
    row = text.summarise(conv, ME)
    assert row["lastText"] == shown
    assert row["lastFrom"] is None


def test_chats_prints_an_event_without_xml_or_an_empty_sender(monkeypatch, capsys):
    conv = {
        "id": GROUP,
        "threadProperties": {"topic": "ops"},
        "lastMessage": event("ThreadActivity/AddMember", ADD_MEMBER),
    }
    use(monkeypatch, conversations=[conv])
    cli.main(["chats"])
    out = capsys.readouterr().out
    assert "<addmember>" not in out
    assert out.splitlines()[-1] == "    [members added]"


def test_an_event_in_history_is_an_event():
    row = text.simplify_msg(event("ThreadActivity/AddMember", ADD_MEMBER), ME)
    assert (row["kind"], row["text"]) == ("event", "[members added]")


def test_a_call_preview_is_the_call():
    conv = {"id": GROUP, "lastMessage": event("Event/Call", '<partlist type="started"/>')}
    assert text.summarise(conv, ME)["lastText"] == "[call started]"


# mentions: the activity feed also lists reactions, which are not mentions

ONE = "19:00000000-0000-4000-8000-000000000011_00000000-0000-4000-8000-000000000099@unq.gbl.spaces"
FEED = f"{CHAT}/v1/users/ME/conversations/48%3Anotifications/messages"


def activity(mid: str, kind: str, chat: str, who: str, topic: str | None = None) -> dict:
    """An activity feed item as the live feed returned it, its activity as JSON in a string."""
    body = {
        "activityType": kind,
        "activitySubtype": "person" if kind == "mention" else "",
        "activityTimestamp": f"2026-11-30T09:{int(mid):02d}:00.000Z",
        "sourceThreadId": chat,
        "sourceMessageId": int(f"17960994813{mid:>02}"),
        "sourceUserImDisplayName": who,
        "messagePreview": f"preview {mid}",
        **({"sourceThreadTopic": topic} if topic else {}),
    }
    return {
        "id": mid,
        "messagetype": "Text",
        "content": "",
        "imdisplayname": "Activity",
        "from": f"{CHAT}/v1/users/ME/contacts/28:00000000-0000-4000-8000-000000000003",
        "originalarrivaltime": f"2026-11-30T09:{int(mid):02d}:01.000Z",
        "properties": {"activity": json.dumps(body)},
    }


FEED_ITEMS = [
    activity("4", "reactionInChat", ONE, "Ada Example"),
    activity("3", "mention", GROUP, "Bo Example", topic="ops"),
    activity("2", "replyToReply", GROUP, "Bo Example", topic="ops"),
    activity("1", "reactionInChat", GROUP, "Cy Example", topic="ops"),
]


@pytest.fixture
def feed(teams, http, monkeypatch):
    monkeypatch.setattr(config, "EXPERIMENTAL", True)
    monkeypatch.setattr(ops, "Teams", lambda: teams)
    http.get(FEED, json={"messages": FEED_ITEMS, "_metadata": {}})


@pytest.mark.usefixtures("feed")
def test_mentions_from_the_feed_are_only_mentions_by_default():
    r = ops.op_mentions(days=36500)
    assert [(m["kind"], m["activity"], m["from"]) for m in r["mentions"]] == [("mention", "mention", "Bo Example")]


@pytest.mark.usefixtures("feed")
def test_mentions_take_the_kinds_to_return():
    rows = ops.op_mentions(days=36500, kinds=("reaction", "reply"))["mentions"]
    assert [(m["kind"], m["activity"]) for m in rows] == [
        ("reaction", "reactionInChat"),
        ("reply", "replyToReply"),
        ("reaction", "reactionInChat"),
    ]


@pytest.mark.usefixtures("feed")
def test_cli_mentions_all_labels_each_kind(capsys):
    cli.main(["mentions", "--days", "36500", "--all"])
    kinds = [line.split()[2] for line in capsys.readouterr().out.splitlines() if line.startswith("[")]
    assert kinds == ["reaction", "mention", "reply", "reaction"]


def test_cli_mentions_passes_the_kinds(monkeypatch):
    seen = []
    monkeypatch.setattr(
        cli, "op_mentions", lambda *a: seen.append(a) or {"mentions": [], "truncated": False, "skipped": []}
    )
    cli.main(["mentions"])
    cli.main(["mentions", "--kind", "reply", "--kind", "mention"])
    cli.main(["mentions", "--all"])
    assert [a[3] for a in seen] == [("mention",), ("reply", "mention"), ("mention", "reply", "reaction")]


@pytest.mark.parametrize("kinds", [(), ("like",)])
def test_mentions_refuse_an_unknown_kind(kinds):
    with pytest.raises(CotillaError, match="kinds must be some of mention, reply, reaction"):
        ops.op_mentions(kinds=kinds)


def test_the_scan_is_unchanged_and_lists_mentions(monkeypatch):
    tagged = raw("5", "<p>Me look</p>", properties={"mentions": json.dumps([{"mri": ME, "displayName": "Me"}])})
    conv = {
        "id": GROUP,
        "threadProperties": {"topic": "ops"},
        "lastMessage": tagged | {"originalarrivaltime": utc(datetime.now(UTC))},
    }
    use(monkeypatch, conversations=[conv], messages={GROUP: [tagged | {"originalarrivaltime": utc(datetime.now(UTC))}]})
    r = ops.op_mentions()
    assert r["source"] == "scan"
    assert [(m["kind"], m["chat"], m["id"]) for m in r["mentions"]] == [("mention", "ops", "5")]
    assert ops.op_mentions(kinds=("reaction",))["mentions"] == []


# one-on-ones where the user wrote last: named from the data read, never by the raw id

MY_OID = "00000000-0000-4000-8000-000000000099"
MINE = f"8:orgid:{MY_OID}"
BO = "8:orgid:00000000-0000-4000-8000-000000000013"
OTHER = "19:00000000-0000-4000-8000-000000000013_00000000-0000-4000-8000-000000000099@unq.gbl.spaces"


def recent(m: dict, minutes: int) -> dict:
    return m | {"originalarrivaltime": utc(datetime.now(UTC) - timedelta(minutes=minutes))}


def as_me(fake: RecordingTeams) -> RecordingTeams:
    fake.sk["me"] = MINE
    return fake


def one_on_one(cid: str, last: dict) -> dict:
    return {"id": cid, "threadProperties": {}, "lastMessage": last}


def test_search_names_a_one_on_one_after_a_message_in_it(monkeypatch):
    monkeypatch.setattr(ops, "NAME_LOOKUPS", 0)  # the listing reads no chat to learn a name
    msgs = [recent(raw("1", "deploy done?", sender=ADA), 30), recent(raw("2", "deploy is done", sender=MINE), 20)]
    as_me(use(monkeypatch, conversations=[one_on_one(ONE, msgs[-1])], messages={ONE: msgs}))
    assert ops.list_chats(ops.Teams())[0]["title"] == "1:1 with 00000000"
    assert {h["chat"] for h in ops.op_search("deploy")["hits"]} == {"Ada Example"}


def test_search_names_a_one_on_one_after_a_message_in_another_chat(monkeypatch):
    bo = recent(raw("1", "standup", sender=BO), 50) | {"imdisplayname": "Bo Example"}
    group = {"id": GROUP, "threadProperties": {"topic": "ops"}, "lastMessage": recent(raw("2", "ok", sender=MINE), 40)}
    mine = recent(raw("3", "standup notes", sender=MINE), 10)
    convs = [one_on_one(OTHER, mine), group]
    as_me(use(monkeypatch, conversations=convs, messages={OTHER: [mine], GROUP: [bo, group["lastMessage"]]}))
    hits = ops.op_search("standup")["hits"]
    assert sorted(h["chat"] for h in hits) == ["Bo Example", "ops"]


def test_search_names_an_unknown_one_on_one_by_the_start_of_the_id(monkeypatch):
    mine = recent(raw("1", "ping", sender=MINE), 10)
    as_me(use(monkeypatch, conversations=[one_on_one(OTHER, mine)], messages={OTHER: [mine]}))
    (hit,) = ops.op_search("ping")["hits"]
    assert hit["chat"] == "1:1 with 00000000"
    assert hit["chatId"] == OTHER


def test_search_keeps_the_topic_of_a_one_on_one(monkeypatch):
    msgs = [recent(raw("1", "ping", sender=ADA), 10)]
    conv = one_on_one(ONE, msgs[0]) | {"threadProperties": {"topic": "Ada and me"}}
    as_me(use(monkeypatch, conversations=[conv], messages={ONE: msgs}))
    assert ops.op_search("ping")["hits"][0]["chat"] == "Ada and me"


def test_mentions_from_the_feed_name_a_one_on_one_after_who_acted(teams, http, monkeypatch, capsys):
    monkeypatch.setattr(config, "EXPERIMENTAL", True)
    monkeypatch.setattr(ops, "Teams", lambda: teams)
    teams.sk["me"] = MINE
    items = [activity("2", "reactionInChat", ONE, "Ada Example"), activity("1", "mention", OTHER, "")]
    http.get(FEED, json={"messages": items, "_metadata": {}})
    rows = ops.op_mentions(days=36500, kinds=ops.ACTIVITIES)["mentions"]
    assert [(r["chat"], r["chatId"]) for r in rows] == [("Ada Example", ONE), ("1:1 with 00000000", OTHER)]
    cli.main(["mentions", "--days", "36500", "--all"])
    heads = [line for line in capsys.readouterr().out.splitlines() if line.startswith("[")]
    assert [line.split("  in ")[1].split("  #")[0] for line in heads] == ["Ada Example", "1:1 with 00000000"]


def test_mentions_scan_names_a_one_on_one_after_the_sender(monkeypatch):
    tagged = raw("1", "<p>Me look</p>", properties={"mentions": json.dumps([{"mri": MINE, "displayName": "Me"}])})
    tagged = recent(tagged, 30)
    mine = recent(raw("2", "looking", sender=MINE), 10)
    as_me(use(monkeypatch, conversations=[one_on_one(ONE, mine)], messages={ONE: [tagged, mine]}))
    assert [(m["chat"], m["chatId"]) for m in ops.op_mentions()["mentions"]] == [("Ada Example", ONE)]


# tables: one row a line, the cells apart

ONCALL_TABLE = (
    "<p>Who to call:</p>\r\n<table>\r\n<thead>\r\n<tr>\r\n<th>Department</th>\r\n<th>Primary Oncall</th>\r\n"
    "<th>Contact info</th>\r\n</tr>\r\n</thead>\r\n<tbody>\r\n<tr>\r\n<td><p>SRE</p></td>\r\n"
    '<td>Ada Example</td>\r\n<td><a href="tel:+10000000000">+1 000 000 0000</a><br>ada@acme.example</td>\r\n'
    "</tr>\r\n<tr><td>Data</td><td>Bo &amp; Cy</td><td></td></tr>\r\n</tbody>\r\n</table>\r\n<p>Thanks</p>"
)


def test_a_table_keeps_one_row_a_line_and_its_cells_apart():
    assert text.text_of(ONCALL_TABLE) == (
        "Who to call:\n"
        "Department | Primary Oncall | Contact info\n"
        "SRE | Ada Example | +1 000 000 0000 ada@acme.example\n"
        "Data | Bo & Cy |\n"
        "Thanks"
    )


def test_history_shows_a_table_by_rows(monkeypatch):
    use(monkeypatch, messages={GROUP: [raw("1", ONCALL_TABLE)]})
    shown = ops.op_history(GROUP)["messages"][0]["text"]
    assert "Department | Primary Oncall | Contact info" in shown
    assert "DepartmentPrimary" not in shown


# order: by arrival time, whatever order the chat service lists them in

QUOTE = (
    '<blockquote itemscope="" itemtype="http://schema.skype.com/Reply" itemid="1796047464084">'
    '<strong itemprop="mri" itemid="' + ADA + '">Ada Example</strong><span itemprop="time" itemid="1796047464084">'
    '</span><p itemprop="preview">is the deploy done?</p></blockquote><p>yes, done</p>'
)


def out_of_order() -> list[dict]:
    """Two messages a minute apart as the live listing had them: the newer one, a quoted reply, first."""
    asked = raw("1", "<p>is the deploy done?</p>") | {"id": "1796047464084"}
    asked["originalarrivaltime"] = "2026-11-30T15:04:24.084Z"
    answered = raw("2", QUOTE, sender=ME) | {"id": "1796047503036"}
    answered["originalarrivaltime"] = "2026-11-30T15:05:03.036Z"
    return [answered, asked]  # RecordingTeams lists the last of these first


def test_history_is_oldest_first_by_arrival_time(monkeypatch, capsys):
    use(monkeypatch, messages={GROUP: out_of_order()})
    assert [m["id"] for m in ops.op_history(GROUP, compact=True)["messages"]] == ["1796047464084", "1796047503036"]
    cli.main(["history", "--chat", GROUP, "--compact"])
    out = capsys.readouterr().out
    assert out.index("#1796047464084") < out.index("#1796047503036")


def test_get_and_catchup_are_oldest_first_by_arrival_time(monkeypatch):
    msgs = out_of_order()
    msgs.append(raw("3", "<p>thanks</p>") | {"id": "1796047600000", "originalarrivaltime": "2026-11-30T15:06:40.000Z"})
    use(monkeypatch, messages={GROUP: msgs})
    got = ops.op_get(GROUP, "1796047600000", context=2)
    assert [m["id"] for m in got["before"]] == ["1796047464084", "1796047503036"]
    got = ops.op_get(GROUP, "1796047464084", context=1)
    assert [m["id"] for m in got["after"]] == ["1796047503036"]


def test_catchup_is_oldest_first_by_arrival_time(monkeypatch):
    now = datetime.now(UTC)
    first = raw("1", "<p>one</p>") | {"id": "100", "originalarrivaltime": utc(now - timedelta(minutes=2))}
    second = raw("2", "<p>two</p>") | {"id": "101", "originalarrivaltime": utc(now - timedelta(minutes=1))}
    mark = int((now - timedelta(hours=1)).timestamp() * 1000)
    conv = {
        "id": GROUP,
        "threadProperties": {"topic": "ops"},
        "properties": {"consumptionhorizon": f"{mark};{mark};x"},
        "lastMessage": second,
    }
    use(monkeypatch, conversations=[conv], messages={GROUP: [second, first]})
    (chat,) = ops.op_catchup()["chats"]
    assert [m["id"] for m in chat["messages"]] == ["100", "101"]


def test_chronological_breaks_ties_by_id_and_puts_an_unknown_time_first():
    rows = [
        {"id": "10", "created": "2026-11-30T15:00:00Z"},
        {"id": "9", "created": "2026-11-30T15:00:00Z"},
        {"id": "x", "created": "not a time"},
        {"id": "y", "created": None},
    ]
    assert [m["id"] for m in text.chronological(rows)] == ["x", "y", "9", "10"]


# media: a URIObject is a short label in previews and in message text, never XML

REMIND = "8:orgid:00000000-0000-4000-8000-000000000014"
REMIND_CARD = (
    '<URIObject type="SWIFT.1" url_thumbnail="https://example.com/thumb/remind"><Title>Reminder</Title>'
    "<Description>Card - access it on https://go.skype.com/cards.unsupported.</Description></URIObject>"
)
PICTURE = (
    '<URIObject type="Picture.1" uri="https://example.com/objects/0-x" url_thumbnail="https://example.com/t">'
    'To view this shared photo, go to: <a href="https://example.com/p">https://example.com/p</a>'
    '<OriginalName v="photo.png"></OriginalName></URIObject>'
)
FILE = (
    '<URIObject type="File.1" uri="https://example.com/objects/0-y"><Title>Title: plan.pdf</Title>'
    '<OriginalName v="plan.pdf"></OriginalName></URIObject>'
)
VIDEO = '<URIObject type="Video.2/CallRecording" uri="https://example.com/objects/0-z"></URIObject>'


@pytest.mark.parametrize("mtype", ["RichText/Html", "Text", "RichText"])
@pytest.mark.parametrize(
    ("content", "kind", "shown"),
    [
        (REMIND_CARD, "card", "[card]"),
        (PICTURE, "image", "[image]"),
        (FILE, "file", "[file: plan.pdf]"),
        (VIDEO, "video", "[video]"),
        ('<URIObject type="Thing.1"></URIObject>', "media", "[media]"),
    ],
)
def test_a_uri_object_is_a_short_label_whatever_its_type(mtype, content, kind, shown):
    msg = raw("1", content, mtype, sender=REMIND) | {"imdisplayname": "Remind"}
    row = text.simplify_msg(msg, ME)
    assert (row["kind"], row["text"]) == (kind, shown)
    conv = {"id": GROUP, "threadProperties": {"topic": "ops"}, "lastMessage": msg}
    assert text.summarise(conv, ME)["lastText"] == shown


@pytest.mark.parametrize(
    ("mtype", "content", "shown"),
    [
        ("RichText/Media_Card", REMIND_CARD, "[card]"),
        ("RichText/UriObject", PICTURE, "[image]"),
        ("RichText/Media_GenericFile", FILE, "[file: plan.pdf]"),
        ("RichText/Media_GenericFile", "<URIObject></URIObject>", "[file]"),
    ],
)
def test_a_media_preview_is_a_short_label(mtype, content, shown):
    conv = {"id": GROUP, "threadProperties": {"topic": "ops"}, "lastMessage": raw("1", content, mtype)}
    assert text.summarise(conv, ME)["lastText"] == shown


def test_waiting_shows_a_bot_card_as_a_label(monkeypatch, capsys):
    last = recent(raw("1", REMIND_CARD, "RichText/Media_Card", sender=REMIND), 5) | {"imdisplayname": "Remind"}
    use(monkeypatch, conversations=[{"id": GROUP, "threadProperties": {"topic": "ops"}, "lastMessage": last}])
    (row,) = ops.op_waiting()
    assert (row["lastFrom"], row["lastText"]) == ("Remind", "[card]")
    cli.main(["waiting"])
    out = capsys.readouterr().out
    assert "<URIObject" not in out
    assert "    Remind: [card]" in out


# chats: a Workflows alert card previews as its text, shortened

WORKFLOWS = "28:00000000-0000-4000-8000-000000000015"
ALERT_CARD = workflows_card("Firing: KubePodCrashLooping", ALERT_HTML)
SWIFT = ALERT_CARD[ALERT_CARD.index("<Swift") : ALERT_CARD.index("</URIObject>")]  # the card without its URIObject
LONG_ALERT = ALERT_HTML.replace("</ul>", "".join(f"<li>🔥 Pod job-{i} has restarted {i} times</li>" for i in range(20)))


@pytest.mark.parametrize(
    ("mtype", "content"),
    [
        ("RichText/Media_Card", ALERT_CARD),
        (
            "RichText/Html",
            '<attachment id="a1"></attachment>' + ALERT_CARD,
        ),
        (
            "RichText/Html",
            "<p>&nbsp;</p><div>" + SWIFT + "</div>",
        ),
    ],
    ids=["media-card", "html-attachment", "html-swift"],
)
def test_chats_previews_a_workflows_card_as_its_text(monkeypatch, capsys, mtype, content):
    last = raw("1", content, mtype, sender=WORKFLOWS) | {"imdisplayname": "Workflows"}
    use(monkeypatch, conversations=[{"id": GROUP, "threadProperties": {"topic": "alerts-prod"}, "lastMessage": last}])
    (row,) = ops.op_chats()
    assert row["lastText"] == " ".join(["Firing: KubePodCrashLooping", *ALERT_TEXT.splitlines()])
    assert row["lastText"] in " ".join(text.simplify_msg(last, ME)["text"].split())
    cli.main(["chats"])
    assert "    Workflows: Firing: KubePodCrashLooping 🔗 View in Alertmanager" in capsys.readouterr().out


def test_a_long_card_preview_is_shortened():
    last = raw("1", workflows_card("Firing", LONG_ALERT), "RichText/Media_Card", sender=WORKFLOWS)
    shown = text.summarise({"id": GROUP, "lastMessage": last}, ME)["lastText"]
    assert len(shown) == text.SNIPPET + 1
    assert shown.startswith("Firing 🔗 View in Alertmanager • 🔥 Pod api-7f9c")
    assert shown.endswith("…")
    assert "\n" not in shown


# a channel that is not among the recent chats is still found by its name

ONCALLS = "19:0123456789abcdef0123456789abcd01@thread.tacv2"
ONCALLS_2 = "19:0123456789abcdef0123456789abcd02@thread.tacv2"
TEAM_CHANNELS = {
    ONCALLS: {"team": "19:team-sre", "tenant": "t", "teamName": "SRE Public", "channel": "Example oncalls"},
    ONCALLS_2: {"team": "19:team-data", "tenant": "t", "teamName": "Data", "channel": "Example oncalls"},
    "19:0123456789abcdef0123456789abcd03@thread.tacv2": {
        "team": "19:team-sre",
        "tenant": "t",
        "teamName": "SRE Public",
        "channel": "General",
    },
}


def with_channels(monkeypatch, channels: dict = TEAM_CHANNELS) -> RecordingTeams:
    group = {"id": GROUP, "threadProperties": {"topic": "ops"}, "lastMessage": raw("1", "hi")}
    fake = RecordingTeams(
        conversations=[group], messages={ONCALLS: [raw("2", "<p>handover</p>")]}, channels=dict(channels)
    )
    monkeypatch.setattr(ops, "Teams", lambda: fake)
    return fake


def test_history_finds_a_channel_by_team_and_name(monkeypatch, capsys):
    with_channels(monkeypatch)
    assert ops.op_history("SRE Public / Example oncalls")["id"] == ONCALLS
    assert ops.op_history("sre public / example")["id"] == ONCALLS
    cli.main(["history", "--chat", "SRE Public / Example oncalls"])
    assert "handover" in capsys.readouterr().out


def test_a_channel_name_that_two_teams_have_is_ambiguous(monkeypatch):
    with_channels(monkeypatch)
    with pytest.raises(CotillaError, match="'Example oncalls' is ambiguous") as e:
        ops.op_history("Example oncalls")
    assert ONCALLS in str(e.value)
    assert ONCALLS_2 in str(e.value)


def test_a_channel_name_of_one_team_is_found_alone(monkeypatch):
    with_channels(monkeypatch, {k: v for k, v in TEAM_CHANNELS.items() if k != ONCALLS_2})
    assert ops.op_history("Example oncalls")["id"] == ONCALLS


def test_send_by_channel_name_takes_only_the_whole_name(monkeypatch):
    fake = with_channels(monkeypatch)
    r = ops.op_send("SRE Public / Example oncalls", "handover done")
    assert (r["to"], r["title"], r["kind"]) == (ONCALLS, "SRE Public / Example oncalls", "channel")
    with pytest.raises(CotillaError, match="a write takes an id, an alias or the whole title"):
        ops.op_send("SRE Public / Example", "handover done")
    with pytest.raises(CotillaError, match="ambiguous"):
        ops.op_send("Example oncalls", "handover done")
    assert fake.calls == []


def test_a_recent_chat_wins_over_a_channel(monkeypatch):
    with_channels(
        monkeypatch,
        TEAM_CHANNELS | {"19:x@thread.tacv2": {"teamName": "T", "channel": "ops"} | {"team": "", "tenant": ""}},
    )
    assert ops.find_chat(ops.Teams(), "ops")["id"] == GROUP


def test_no_chat_and_no_channel_still_fails(monkeypatch):
    fake = with_channels(monkeypatch)

    def refuse() -> dict:
        raise CotillaError("csa -> HTTP 500")

    monkeypatch.setattr(fake, "channels", refuse)
    with pytest.raises(CotillaError, match="no chat matches 'Example oncalls'"):
        ops.op_history("Example oncalls")


# the name cache: a one-on-one where the user wrote last is named after the other person once any
# message of theirs was read, in any command

JANE = "8:orgid:00000000-0000-4000-8000-000000000016"
JANE_CHAT = "19:00000000-0000-4000-8000-000000000016_00000000-0000-4000-8000-000000000099@unq.gbl.spaces"
JANE_2 = "8:orgid:00000000-0000-4000-8000-000000000017"
JANE_2_CHAT = "19:00000000-0000-4000-8000-000000000017_00000000-0000-4000-8000-000000000099@unq.gbl.spaces"


def jane_chat(monkeypatch, minutes: int = 5, unread: bool = False) -> RecordingTeams:
    """A one-on-one with Jane where the user wrote last: her message, then the user's answer."""
    hers = recent(raw("1", "<p>can you review the runbook?</p>", sender=JANE), minutes + 1)
    hers |= {"imdisplayname": "Jane Doe", "id": "1796047464084"}
    mine = recent(raw("2", "<p>on it</p>", sender=MINE), minutes) | {"id": "1796047503036"}
    conv = one_on_one(JANE_CHAT, mine)
    if unread:  # her message is new: the read mark is before it, and it is the last one
        mark = int((datetime.now(UTC) - timedelta(hours=1)).timestamp() * 1000)
        conv = one_on_one(JANE_CHAT, hers) | {"properties": {"consumptionhorizon": f"{mark};{mark};x"}}
        return as_me(use(monkeypatch, conversations=[conv], messages={JANE_CHAT: [hers]}))
    return as_me(use(monkeypatch, conversations=[conv], messages={JANE_CHAT: [hers, mine]}))


def test_a_one_on_one_is_named_after_the_person_once_history_read_them(monkeypatch, capsys):
    monkeypatch.setattr(ops, "NAME_LOOKUPS", 0)  # the listing reads no chat to learn a name
    jane_chat(monkeypatch)
    assert ops.op_chats()[0]["title"] == "1:1 with 00000000"
    with pytest.raises(CotillaError, match="no chat matches 'Jane Doe'"):
        ops.resolve(ops.Teams(), "Jane Doe")
    ops.op_history(JANE_CHAT)
    assert config.load_names() == {JANE: "Jane Doe"}
    assert [x["title"] for x in ops.op_chats(query="jane")] == ["Jane Doe"]
    cli.main(["chats", "--query", "Jane", "--json"])
    assert json.loads(capsys.readouterr().out)[0]["title"] == "Jane Doe"
    cli.main(["chats", "--query", "Jane"])
    assert "Jane Doe  [oneOnOne]" in capsys.readouterr().out
    assert ops.op_history("Jane Doe")["id"] == JANE_CHAT
    r = ops.op_send("Jane Doe", "done")
    assert (r["to"], r["title"]) == (JANE_CHAT, "Jane Doe")
    r = ops.op_react("Jane Doe", "1796047464084")
    assert (r["chat"], r["title"], r["from"]) == (JANE_CHAT, "Jane Doe", "Jane Doe")


def test_the_react_dry_run_names_the_one_on_one_after_the_message_it_fetched(monkeypatch, capsys):
    jane_chat(monkeypatch)
    r = ops.op_react(JANE_CHAT, "1796047464084")
    assert (r["title"], r["from"]) == ("Jane Doe", "Jane Doe")
    cli.main(["react", "--chat", JANE_CHAT, "--message", "1796047464084"])
    out = capsys.readouterr().out
    assert f"by Jane Doe in Jane Doe ({JANE_CHAT})" in out
    assert "1:1 with" not in out


def test_a_write_by_a_name_two_people_share_is_refused(monkeypatch):
    fake = jane_chat(monkeypatch)
    fake._conversations.append(one_on_one(JANE_2_CHAT, recent(raw("3", "<p>hi</p>", sender=MINE), 30)))
    config.remember_names({JANE: "Jane Doe", JANE_2: "Jane Doe"})
    with pytest.raises(CotillaError, match="'Jane Doe' is ambiguous") as e:
        ops.op_send("Jane Doe", "done")
    assert JANE_CHAT in str(e.value)
    assert JANE_2_CHAT in str(e.value)
    config.remember_names({JANE_2: "Bo Roe"})
    with pytest.raises(CotillaError, match="a write takes an id, an alias or the whole title"):
        ops.op_send("Jane", "done")
    assert ops.op_history("Jane")["id"] == JANE_CHAT  # a read takes a part of the name
    assert fake.calls == []


@pytest.mark.parametrize(
    "read",
    [
        lambda: ops.op_get(JANE_CHAT, "1796047464084"),
        lambda: ops.op_get(JANE_CHAT, "1796047503036", context=1),
        lambda: ops.op_search("runbook"),
        ops.op_mentions,
    ],
    ids=["get", "get-context", "search", "mentions-scan"],
)
def test_every_read_of_a_message_fills_the_cache(monkeypatch, read):
    jane_chat(monkeypatch)
    read()
    assert config.load_names() == {JANE: "Jane Doe"}
    assert ops.op_chats()[0]["title"] == "Jane Doe"


def test_catchup_and_the_chat_list_fill_the_cache(monkeypatch):
    jane_chat(monkeypatch, unread=True)
    ops.op_waiting()  # the last message of each chat in the list
    assert config.load_names() == {JANE: "Jane Doe"}
    config.names_path().unlink()
    ops.op_catchup()
    assert config.load_names() == {JANE: "Jane Doe"}


def test_mentions_from_the_feed_fill_the_cache(teams, http, monkeypatch):
    monkeypatch.setattr(config, "EXPERIMENTAL", True)
    monkeypatch.setattr(ops, "Teams", lambda: teams)
    teams.sk["me"] = MINE
    http.get(FEED, json={"messages": [activity("1", "mention", JANE_CHAT, "Jane Doe")], "_metadata": {}})
    ops.op_mentions(days=36500)
    assert config.load_names() == {JANE: "Jane Doe"}


@pytest.mark.usefixtures("experimental")
def test_get_by_id_fills_the_cache(monkeypatch):
    fake = jane_chat(monkeypatch)
    ops.op_get(JANE_CHAT, "1796047464084")
    assert fake.fetched == [(JANE_CHAT, "1796047464084")]
    assert config.load_names() == {JANE: "Jane Doe"}


posix = pytest.mark.skipif(os.name != "posix", reason="file modes are POSIX")


@posix
def test_the_cache_is_private_and_kept_per_profile(monkeypatch):
    config.remember_names({JANE: "Jane Doe"})
    default = config.names_path()
    assert stat.S_IMODE(default.stat().st_mode) == 0o600
    assert default.parent == config.STATE
    monkeypatch.setattr(config, "PROFILE", "work")
    assert config.names_path().name == "names-work.json"
    assert config.load_names() == {}
    config.remember_names({JANE_2: "Janet Roe"})
    assert json.loads(config.names_path().read_text()) == {JANE_2: "Janet Roe"}
    assert json.loads(default.read_text()) == {JANE: "Jane Doe"}


@pytest.mark.parametrize("body", ["{not json", "[1, 2]", '{"8:orgid:x": 3, "": "y"}', "\udcff"])
def test_a_corrupt_cache_is_read_as_empty_and_written_again(body):
    config.STATE.mkdir(parents=True, exist_ok=True)
    config.names_path().write_text(body, errors="surrogateescape")
    assert config.load_names() == {}
    config.remember_names({JANE: "Jane Doe"})
    assert config.load_names() == {JANE: "Jane Doe"}


def test_the_cache_is_written_only_when_it_changes_and_never_fails_a_read(monkeypatch):
    writes = []
    real = config.write_private
    monkeypatch.setattr(config, "write_private", lambda *a: writes.append(a) or real(*a))
    config.remember_names({JANE: "Jane Doe"})
    config.remember_names({JANE: "Jane Doe", "": "nobody"})
    config.remember_names({})
    assert len(writes) == 1
    config.remember_names({JANE: "Jane Q. Doe"})
    assert config.load_names() == {JANE: "Jane Q. Doe"}

    def refuse(*_a):
        raise OSError("read-only file system")

    monkeypatch.setattr(config, "write_private", refuse)
    config.remember_names({JANE_2: "Janet Roe"})
    assert config.load_names() == {JANE: "Jane Q. Doe"}


# chats: the filters come before the limit

SYSTEM_CONVS = [
    {"id": "48:notifications", "lastMessage": recent(raw("1", "x"), 0)},
    {"id": "48:calllogs", "lastMessage": recent(raw("1", "x"), 1)},
]


def many_chats(monkeypatch, n: int = 40) -> RecordingTeams:
    """`n` recent group chats, two system conversations among the newest, and a one-on-one with Ada
    older than all of them."""
    groups = [
        {
            "id": f"19:{i:032x}@thread.v2",
            "threadProperties": {"topic": f"group {i}"},
            "lastMessage": recent(raw("1", "hi"), 10 + i),
        }
        for i in range(n)
    ]
    ada = recent(raw("2", "<p>see you</p>", sender=JANE), 10 + n) | {"imdisplayname": "Ada Example"}
    return as_me(use(monkeypatch, conversations=[*SYSTEM_CONVS, *groups, one_on_one(JANE_CHAT, ada)]))


def test_chats_limit_counts_only_chats_not_system_conversations(monkeypatch, capsys):
    many_chats(monkeypatch)
    assert [x["title"] for x in ops.op_chats(limit=5)] == [f"group {i}" for i in range(5)]
    cli.main(["chats", "--limit", "5"])
    assert capsys.readouterr().out.count("[group]") == 5


def test_chats_filters_before_the_limit(monkeypatch, capsys):
    many_chats(monkeypatch)
    found = ops.op_chats(kind_="oneOnOne", query="ada", limit=3)
    assert [(x["id"], x["title"]) for x in found] == [(JANE_CHAT, "Ada Example")]
    cli.main(["chats", "--kind", "oneOnOne", "--query", "ada", "--limit", "3"])
    assert "Ada Example  [oneOnOne]" in capsys.readouterr().out
    assert len(ops.op_chats(kind_="group", limit=3)) == 3
    assert [x["title"] for x in ops.op_chats(query="group 3", limit=2)] == ["group 3", "group 30"]


def test_the_mcp_chats_tool_filters_before_the_limit(monkeypatch):
    many_chats(monkeypatch)

    async def go() -> CallToolResult:
        async with Client(server.build_server()) as client:
            return await client.call_tool("chats", {"kind": "oneOnOne", "query": "ada", "limit": 3})

    result = asyncio.run(go())
    assert "Ada Example" in "\n".join(c.text for c in result.content if isinstance(c, TextContent))


def test_unread_filters_before_the_limit(monkeypatch):
    fake = many_chats(monkeypatch)
    mark = int((datetime.now(UTC) - timedelta(days=1)).timestamp() * 1000)
    fake._conversations[-1] |= {"properties": {"consumptionhorizon": f"{mark};{mark};x"}}
    for conv in fake._conversations[:-1]:
        conv["properties"] = {"consumptionhorizon": f"{2**42};{2**42};x"}
    assert [x["id"] for x in ops.op_chats(unread=True, limit=1)] == [JANE_CHAT]


def test_waiting_looks_past_system_conversations(monkeypatch):
    many_chats(monkeypatch, n=3)
    assert [x["title"] for x in ops.op_waiting()] == ["Ada Example", "group 2", "group 1", "group 0"]


# mentions next to each other keep a space between them


def mention(i: int, word: str) -> str:
    return f'<span itemscope="" itemtype="http://schema.skype.com/Mention" itemid="{i}">{word}</span>'


TWO_MENTIONS = (
    f"<p>Your issue should be fixed {mention(0, 'Ada')}&nbsp;{mention(1, 'Lovelace')}"
    f"{mention(2, 'Bo')}&nbsp;{mention(3, 'Roe')} and {mention(4, 'Cy')}.</p>"
)


def test_adjacent_mentions_are_kept_apart():
    assert text.text_of(TWO_MENTIONS) == "Your issue should be fixed Ada Lovelace Bo Roe and Cy."


def test_mentions_already_apart_get_no_second_space(monkeypatch):
    spaced = f"<p>hi {mention(0, 'Ada')} {mention(1, 'Bo')}, {mention(2, 'Cy')}</p>"
    assert text.text_of(spaced) == "hi Ada Bo, Cy"
    use(monkeypatch, messages={GROUP: [raw("1", TWO_MENTIONS)]})
    shown = ops.op_history(GROUP)["messages"][0]["text"]
    assert "LovelaceBo" not in shown
    assert "  " not in shown


# speed: the chats are read concurrently, with the same answer as one at a time

CALL_IDS = [f"00000000-0000-4000-8000-0000000001{i:02d}" for i in range(100)]


class SlowTeams(RecordingTeams):
    """Reads that each take a little while, in a shuffled order of completion; one chat fails."""

    def __init__(self, *args, delay: float = 0.0, broken: str | None = None, **kw) -> None:
        super().__init__(*args, **kw)
        self.delay, self.broken = delay, broken
        self.rng = random.Random(7)

    def pages(self, conv: str, since: str | None) -> Iterator[dict]:
        threading.Event().wait(self.delay or self.rng.uniform(0, 0.004))
        if conv == self.broken:
            raise CotillaError("chatsvc GET … -> HTTP 403 not a member")
        yield from super().pages(conv, since)


def busy_chats(delay: float = 0.0, n: int = 24) -> SlowTeams:
    """`n` recent unread chats, each with a mention of the user about a disk, and a call that ended."""
    now = datetime.now(UTC)
    mark = int((now - timedelta(hours=2)).timestamp() * 1000)
    convs, messages = [], {}
    for i in range(n):
        cid = f"19:{i:032x}@thread.v2"
        tagged = raw("1", f"<p>Me disk {i} is full</p>", properties={"mentions": json.dumps([{"mri": ME}])})
        tagged |= {"id": f"{i}1", "originalarrivaltime": utc(now - timedelta(minutes=50 + i))}
        tagged |= {"imdisplayname": f"Person {i}", "from": f"{CHAT}/v1/users/ME/contacts/8:orgid:p{i}"}
        call_start = test_calls.started(CALL_IDS[i], now - timedelta(minutes=40 + i), conv=cid)
        call_end = test_calls.ended(
            CALL_IDS[i], now - timedelta(minutes=40 + i), 300, [(f"8:orgid:p{i}", f"Person {i}")], conv=cid
        )
        start_msg = raw("2", call_start, "Event/Call") | {
            "id": f"{i}2",
            "originalarrivaltime": utc(now - timedelta(minutes=40 + i)),
        }
        end_msg = raw("3", call_end, "Event/Call") | {
            "id": f"{i}3",
            "originalarrivaltime": utc(now - timedelta(minutes=35 + i)),
        }
        msgs = [tagged, start_msg, end_msg]
        messages[cid] = msgs
        convs.append(
            {
                "id": cid,
                "threadProperties": {"topic": f"team {i}"},
                "properties": {"consumptionhorizon": f"{mark};{mark};x"},
                "lastMessage": end_msg,
            }
        )
    return SlowTeams(conversations=convs, messages=messages, delay=delay, broken=convs[5]["id"])


READS = {
    "search": lambda: ops.op_search("disk", chats=30, limit=10),
    "search-full": lambda: ops.op_search("full", chats=30, limit=100),
    "mentions": lambda: ops.op_mentions(chats=30, limit=100),
    "catchup": lambda: ops.op_catchup(per_chat=2),
    "calls": lambda: ops.op_calls(chats=30, ended=True),
}


@pytest.mark.parametrize("name", READS)
def test_reading_concurrently_answers_as_reading_one_at_a_time(monkeypatch, name):
    fake = busy_chats()
    monkeypatch.setattr(ops, "Teams", lambda: fake)
    monkeypatch.setattr(config, "WORKERS", 1)
    one = READS[name]()
    names = config.load_names()
    config.names_path().unlink(missing_ok=True)
    monkeypatch.setattr(config, "WORKERS", 8)
    assert READS[name]() == one
    assert config.load_names() == names
    assert one["skipped"] == [
        {"chatId": f"19:{5:032x}@thread.v2", "chat": "team 5", "error": "chatsvc GET … -> HTTP 403 not a member"}
    ]


def test_reading_concurrently_is_faster(monkeypatch):
    fake = busy_chats(delay=0.05, n=16)
    monkeypatch.setattr(ops, "Teams", lambda: fake)
    took = {}
    for workers in (1, 8):
        monkeypatch.setattr(config, "WORKERS", workers)
        begun = time.perf_counter()
        ops.op_search("disk", chats=30, limit=100)
        took[workers] = time.perf_counter() - begun
    assert took[8] < took[1] / 2


def test_one_worker_reads_in_this_thread(monkeypatch):
    monkeypatch.setattr(config, "WORKERS", 1)
    threads = []
    got = list(ops.each_chat([1, 2, 3], lambda i: threads.append(threading.current_thread()) or i * 2))
    assert got == [(1, 2), (2, 4), (3, 6)]
    assert set(threads) == {threading.current_thread()}


def test_each_chat_keeps_the_order_skips_and_isolates_failures(monkeypatch):
    monkeypatch.setattr(config, "WORKERS", 3)

    def read(i: int) -> int:
        threading.Event().wait(0.001 * (10 - i))
        if i == 4:
            raise CotillaError("no")
        return i

    got = list(ops.each_chat(range(10), read, skip=lambda i: i == 7))
    assert [i for i, _ in got] == list(range(10))
    assert [str(r) for i, r in got if isinstance(r, CotillaError)] == ["no", "not read"]
    assert [r for _, r in got if not isinstance(r, CotillaError)] == [0, 1, 2, 3, 5, 6, 8, 9]


@pytest.mark.parametrize(
    ("value", "workers"), [(None, 8), ("", 8), ("1", 1), (" 16 ", 16), ("0", 1), ("-3", 1), ("many", 8)]
)
def test_workers_come_from_the_environment(value, workers):
    assert config.workers_from(value) == workers


# a throttled answer holds every reader of the session


def test_a_429_under_concurrency_holds_the_pool_and_is_retried(teams, http, sleeps, monkeypatch):
    monkeypatch.setattr(ops, "Teams", lambda: teams)
    monkeypatch.setattr(config, "WORKERS", 4)
    convs = [
        {
            "id": f"19:{i:032x}@thread.v2",
            "threadProperties": {"topic": f"team {i}"},
            "lastMessage": recent(raw("1", "x"), i),
        }
        for i in range(6)
    ]
    http.get(f"{CHAT}/v1/users/ME/conversations", json={"conversations": convs, "_metadata": {}})
    throttled = {"n": 0}
    lock = threading.Lock()

    def answer(request):
        with lock:
            if f"19%3A{2:032x}%40" in request.url and throttled["n"] == 0:
                throttled["n"] = 1
                return 429, {"Retry-After": "7"}, "slow down"
        i = int(request.url.split("%3A")[1][:32], 16)
        return 200, {}, json.dumps({"messages": [recent(raw("1", f"<p>disk {i}</p>"), i)], "_metadata": {}})

    http.add_callback(
        "GET", re.compile(rf"{re.escape(CHAT)}/v1/users/ME/conversations/19.*/messages.*"), callback=answer
    )
    found = ops.op_search("disk", limit=100)
    assert sorted(h["chat"] for h in found["hits"]) == [f"team {i}" for i in range(6)]
    assert found["skipped"] == []
    assert throttled["n"] == 1
    assert 7.0 in sleeps  # the throttled reader waits what Retry-After asks


def test_a_hold_makes_every_thread_of_the_session_wait(teams, http, sleeps):
    http.get(f"{CHAT}/v1/users/ME/conversations", json={"conversations": [], "_metadata": {}})
    teams.hold(5.0)
    done = []
    worker = threading.Thread(target=lambda: done.append(teams.conversations(10)))
    worker.start()
    worker.join()
    assert done == [[]]
    assert len(sleeps) == 1
    assert 4.0 < sleeps[0] <= 5.0


# a one-on-one nobody has named yet: the listing reads a page of it to learn the other person's name

REMINDER_BOT = "28:00000000-0000-4000-8000-000000000018"
BOT_CHAT = "19:00000000-0000-4000-8000-000000000018_00000000-0000-4000-8000-000000000099@unq.gbl.spaces"
SILENT_CHAT = "19:00000000-0000-4000-8000-000000000019_00000000-0000-4000-8000-000000000099@unq.gbl.spaces"


class CountingTeams(RecordingTeams):
    """Records which chats were read, and fails to read the one named `broken`."""

    def __init__(self, *args, broken: str | None = None, **kw) -> None:
        super().__init__(*args, **kw)
        self.broken, self.read = broken, []
        self.lock = threading.Lock()

    def pages(self, conv: str, since: str | None) -> Iterator[dict]:
        with self.lock:
            self.read.append(conv)
        if conv == self.broken:
            raise CotillaError("chatsvc GET … -> HTTP 403 not a member")
        yield from super().pages(conv, since)


def unnamed_chats(monkeypatch, broken: str | None = None) -> CountingTeams:
    """One-on-ones where the user wrote last: with Jane, with a reminder bot, and with someone silent."""
    jane = recent(raw("1", "<p>can you review?</p>", sender=JANE), 30) | {"imdisplayname": "Jane Doe"}
    bot = recent(raw("2", REMIND_CARD, "RichText/Media_Card", sender=REMINDER_BOT), 31) | {"imdisplayname": "Remind"}
    mine = [recent(raw(str(i), "<p>ok</p>", sender=MINE), 10 + i) for i in range(3, 6)]
    convs = [one_on_one(JANE_CHAT, mine[0]), one_on_one(BOT_CHAT, mine[1]), one_on_one(SILENT_CHAT, mine[2])]
    messages = {JANE_CHAT: [jane, mine[0]], BOT_CHAT: [bot, mine[1]], SILENT_CHAT: [mine[2]]}
    fake = CountingTeams(conversations=convs, messages=messages, broken=broken)
    as_me(fake)
    monkeypatch.setattr(ops, "Teams", lambda: fake)
    return fake


def test_the_listing_reads_an_unnamed_one_on_one_to_learn_the_name(monkeypatch, capsys):
    fake = unnamed_chats(monkeypatch)
    titles = {x["id"]: x["title"] for x in ops.op_chats()}
    assert titles == {JANE_CHAT: "Jane Doe", BOT_CHAT: "Remind", SILENT_CHAT: "1:1 with 00000000"}
    assert sorted(fake.read) == sorted([JANE_CHAT, BOT_CHAT, SILENT_CHAT])
    assert config.load_names() == {JANE: "Jane Doe", REMINDER_BOT: "Remind"}
    cli.main(["chats", "--query", "Remind"])
    assert "Remind  [oneOnOne]" in capsys.readouterr().out
    assert ops.resolve(ops.Teams(), "Jane Doe") == JANE_CHAT


def test_a_named_or_silent_one_on_one_is_not_read_again(monkeypatch):
    fake = unnamed_chats(monkeypatch)
    ops.op_chats()
    fake.read.clear()
    ops.op_chats()
    assert fake.read == []  # Jane and the bot are in the cache; the silent chat had no new message


def test_a_silent_one_on_one_is_read_again_after_a_new_message(monkeypatch):
    fake = unnamed_chats(monkeypatch)
    ops.op_chats()
    fake.read.clear()
    silent = next(c for c in fake._conversations if c["id"] == SILENT_CHAT)
    silent["lastMessage"] = recent(raw("9", "<p>still there?</p>", sender=MINE), 1)
    ops.op_chats()
    assert fake.read == [SILENT_CHAT]


def test_the_misses_are_forgotten_past_their_limit(monkeypatch):
    """A long-running server keeps at most NAMELESS_MAX misses, then starts the set again."""
    monkeypatch.setattr(ops, "NAMELESS_MAX", 2)
    ops._NAMELESS.update({("19:a", "1"), ("19:b", "2")})
    unnamed_chats(monkeypatch)
    ops.op_chats()
    assert set(ops._NAMELESS) == {(SILENT_CHAT, "5")}


def test_the_listing_reads_at_most_a_few_chats_and_never_fails(monkeypatch):
    monkeypatch.setattr(ops, "NAME_LOOKUPS", 2)
    fake = unnamed_chats(monkeypatch, broken=JANE_CHAT)
    titles = {x["id"]: x["title"] for x in ops.op_chats()}
    assert titles[JANE_CHAT] == "1:1 with 00000000"
    assert titles[BOT_CHAT] == "Remind"
    assert len(fake.read) == 2
    fake.broken = None  # a chat that failed is read again by the next listing
    assert {x["id"]: x["title"] for x in ops.op_chats()}[JANE_CHAT] == "Jane Doe"


def test_a_lookup_that_breaks_otherwise_still_lists(monkeypatch):
    fake = unnamed_chats(monkeypatch)

    def boom(*_args: object) -> Iterator[dict]:
        raise RuntimeError("connection reset")

    monkeypatch.setattr(fake, "pages", boom)
    assert {x["title"] for x in ops.op_chats()} == {"1:1 with 00000000"}


# times: every time cotilla outputs is UTC, to the millisecond, with a Z

STAMP = re.compile(r"\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d\.\d{3}Z")


def seven_digits(at: datetime) -> str:
    """A time as the chat service writes `originalarrivaltime`: seven digits of fraction."""
    return at.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%S.") + f"{at.microsecond:06d}0Z"


@pytest.mark.parametrize(
    ("raw_time", "shown"),
    [
        ("2026-12-01T07:15:24.3330000Z", "2026-12-01T07:15:24.333Z"),
        ("2026-12-01T07:01:12.000Z", "2026-12-01T07:01:12.000Z"),
        ("2026-12-01T07:01:12Z", "2026-12-01T07:01:12.000Z"),
        ("2026-12-01T08:01:12.5+01:00", "2026-12-01T07:01:12.500Z"),
        (None, None),
        ("not a time", "not a time"),
    ],
)
def test_a_time_is_written_one_way(raw_time, shown):
    assert text.stamp(raw_time) == shown


def test_history_chats_and_calls_write_every_time_one_way(monkeypatch, capsys):
    now = datetime.now(UTC).replace(microsecond=333000)
    call_start = raw("2", test_calls.started(CALL_IDS[0], None, conv=GROUP), "Event/Call")
    call_start |= {"originalarrivaltime": seven_digits(now - timedelta(minutes=9))}
    call_end = test_calls.ended(CALL_IDS[0], None, 60, [(ADA, "Ada Example")], conv=GROUP)
    msgs = [
        raw("1", "<p>first</p>") | {"originalarrivaltime": seven_digits(now - timedelta(minutes=10))},
        call_start,
        raw("3", call_end, "Event/Call") | {"originalarrivaltime": seven_digits(now - timedelta(minutes=8))},
        raw("4", "<p>last</p>") | {"originalarrivaltime": seven_digits(now)},
    ]
    conv = {"id": GROUP, "threadProperties": {"topic": "ops"}, "lastMessage": msgs[-1]}
    use(monkeypatch, conversations=[conv], messages={GROUP: msgs})
    cli.main(["history", "--chat", GROUP, "--json"])
    created = [m["created"] for m in json.loads(capsys.readouterr().out)["messages"]]
    assert all(STAMP.fullmatch(c) for c in created)
    assert created == sorted(created)
    assert created[-1] == utc(now)
    cli.main(["chats", "--json"])
    assert json.loads(capsys.readouterr().out)[0]["last"] == utc(now)
    (call,) = ops.op_calls(ended=True)["ended"]
    assert STAMP.fullmatch(call["startedAt"])
    assert call["endedAt"] == utc(now - timedelta(minutes=8))
    assert all(STAMP.fullmatch(m["created"]) for m in ops.op_search("t")["hits"])


def test_since_and_catchup_still_cut_at_the_right_message(monkeypatch):
    now = datetime.now(UTC).replace(microsecond=333000)
    old = raw("1", "<p>old</p>") | {"originalarrivaltime": seven_digits(now - timedelta(days=2))}
    new = raw("2", "<p>new</p>") | {"originalarrivaltime": seven_digits(now - timedelta(minutes=1))}
    mark = int((now - timedelta(minutes=2)).timestamp() * 1000)
    conv = {
        "id": GROUP,
        "threadProperties": {"topic": "ops"},
        "properties": {"consumptionhorizon": f"{mark};{mark};x"},
        "lastMessage": new,
    }
    use(monkeypatch, conversations=[conv], messages={GROUP: [old, new]})
    assert [m["id"] for m in ops.op_history(GROUP, since=utc(now - timedelta(days=1)))["messages"]] == ["2"]
    (chat,) = ops.op_catchup()["chats"]
    assert [m["id"] for m in chat["messages"]] == ["2"]


# one conversation listed twice is one match, never an ambiguity with itself

WARNINGS = "19:0123456789abcdef0123456789abcd04@thread.tacv2"


def warnings_channel(at: int = 5) -> dict:
    return {
        "id": WARNINGS,
        "threadProperties": {"topic": "platform-warnings", "groupId": "g"},
        "lastMessage": recent(raw("1", "<p>disk at 91%</p>"), at),
    }


def test_the_chat_list_never_holds_one_conversation_twice(monkeypatch):
    # the listing pages backwards while a chat moves to the top, so the service can give it twice
    group = {"id": GROUP, "threadProperties": {"topic": "ops"}, "lastMessage": recent(raw("2", "hi"), 3)}
    fake = use(monkeypatch, conversations=[warnings_channel(1), group, warnings_channel(9)])
    fake._messages = {WARNINGS: [raw("3", "<p>disk at 91%</p>")]}
    chats = ops.list_chats(ops.Teams())
    assert [x["id"] for x in chats] == [WARNINGS, GROUP]
    assert [x["id"] for x in ops.list_chats(ops.Teams(), 1)] == [WARNINGS]
    assert ops.op_history("platform-warnings")["id"] == WARNINGS
    assert ops.op_send("platform-warnings", "looking")["to"] == WARNINGS


def test_a_channel_in_the_chat_list_and_the_channels_is_one_match(monkeypatch):
    fake = with_channels(
        monkeypatch,
        {WARNINGS: {"team": "19:team-sre", "tenant": "t", "teamName": "SRE", "channel": "platform-warnings"}},
    )
    fake._conversations.append(warnings_channel())
    assert ops.op_history("platform-warnings")["id"] == WARNINGS
    assert ops.find_chat(ops.Teams(), "SRE / platform-warnings", write=True)["id"] == WARNINGS


def test_match_title_counts_rows_of_one_id_once():
    row = {"id": WARNINGS, "title": "platform-warnings", "kind": "channel"}
    assert ops.match_title("platform-warnings", [row, dict(row)], write=True) == row
    assert ops.match_title("platform", [row, dict(row)], write=False) == row
    other = row | {"id": GROUP}
    with pytest.raises(CotillaError, match="ambiguous"):
        ops.match_title("platform-warnings", [row, dict(row), other], write=False)
