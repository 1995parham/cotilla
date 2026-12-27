"""Message fidelity: what history and search return is complete, encodable and correctly windowed."""

import asyncio
import base64
import json
from datetime import UTC, datetime, timedelta, timezone

import pytest
from conftest import ME, RecordingTeams
from mcp import Client
from mcp.types import TextContent

from cotilla import cli, ops, server, text
from cotilla.errors import CotillaError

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


def test_emoji_alt_text_kept():
    span = '<span class="animated-emoji"><img itemtype="http://schema.skype.com/Emoji" alt="😎" src="x"></span>'
    assert text.text_of(f"<p>cool {span}</p>") == "cool 😎"
    assert text.text_of('<emoji id="like" alt="👍" title="Like"></emoji>') == "👍"


def test_ams_image_placeholder():
    img = '<img src="https://eu-api.asm.skype.com/v1/objects/0-weu-d1-x/views/imgo" itemtype="http://schema.skype.com/AMSImage">'
    assert text.text_of(f"<p>look</p><p>{img}</p>") == "look\n[image]"


def test_other_pictures_give_their_alt_text():
    assert text.text_of('<p><img src="https://example.com/a.gif" alt="a cat"> and <img src="b"></p>') == "a cat and"


def test_reply_becomes_a_quote():
    quote = (
        '<blockquote itemscope="" itemtype="http://schema.skype.com/Reply" itemid="1">'
        '<strong itemprop="mri" itemid="8:orgid:other">Ada</strong><span itemprop="time" itemid="1"></span>'
        '<p itemprop="preview">is node-1 &lt;ok&gt;?</p></blockquote>'
    )
    assert text.text_of(f"{quote}<p>yes, fixed</p>") == "> Ada: is node-1 <ok>?\nyes, fixed"


def test_reply_without_a_preview_quotes_its_whole_text():
    quote = '<blockquote itemtype="http://schema.skype.com/Reply"><p>one</p><p>two</p></blockquote>'
    assert text.text_of(f"{quote}<p>yes</p>") == "> one\n> two\nyes"


def card(*texts: str) -> str:
    body = {"type": "AdaptiveCard", "body": [{"type": "TextBlock", "text": t} for t in texts]}
    return f'<URIObject><Swift b64="{base64.b64encode(json.dumps(body).encode()).decode()}"/></URIObject>'


AMS = "https://eu-api.asm.skype.com/v1/objects/0-weu-d1-x/views/imgo"
PICTURE = f'<p><img src="{AMS}" itemtype="http://schema.skype.com/AMSImage"></p>'
FILE = (
    '<URIObject type="File.1" uri="https://example.com/f"><Title>Title: report.pdf</Title>'
    '<Description> Description: report.pdf</Description><OriginalName v="report.pdf"></OriginalName></URIObject>'
)
RECORDING = (
    '<URIObject type="Video.2/CallRecording.1" uri="https://example.com/r"><Title>Weekly sync</Title></URIObject>'
)
CALL = (
    '<ended/><partlist type="ended" alt=""><part identity="8:orgid:other"><duration>1500.4</duration></part>'
    '<part identity="8:orgid:me"><duration>1499</duration></part></partlist>'
)


def test_card_and_text_both_kept():
    s = text.simplify_msg(message(f"<p>see below</p>{card('disk full', 'node-1')}"), ME)
    assert s["text"] == "see below\ndisk full\nnode-1"
    assert s["kind"] == "card"
    assert s["card"] is True


@pytest.mark.parametrize(
    ("mtype", "content", "props", "kind", "shown"),
    [
        ("RichText/Html", "<p>hello</p>", {}, "text", "hello"),
        ("Text", "hello", {}, "text", "hello"),
        ("RichText/Html", PICTURE, {}, "image", "[image]"),
        ("RichText/Html", f"<p>look</p>{PICTURE}", {}, "text", "look\n[image]"),
        ("RichText/Html", "", {"files": json.dumps([{"fileName": "a.csv"}])}, "file", "[file: a.csv]"),
        ("RichText/Media_GenericFile", FILE, {}, "file", "[file: report.pdf]"),
        ("RichText/Media_CallRecording", RECORDING, {}, "recording", "[recording: Weekly sync]"),
        ("RichText/Media_Card", card("deploy done"), {}, "card", "deploy done"),
        ("RichText/Media_Card", "<URIObject/>", {}, "card", "[card]"),
        ("RichText/Media_Video", "<URIObject/>", {}, "media:Media_Video", "[media:Media_Video]"),
        ("RichText/UriObject", "<URIObject/>", {}, "media:UriObject", "[media:UriObject]"),
        ("Event/Call", CALL, {}, "call", "[call ended, 25 min]"),
        ("Event/Call", '<partlist type="started" alt=""></partlist>', {}, "call", "[call started]"),
    ],
)
def test_kind_for_media_types(mtype, content, props, kind, shown):
    s = text.simplify_msg(message(content, mtype, properties=props), ME)
    assert (s["kind"], s["text"]) == (kind, shown)


def test_images_lists_the_ams_urls():
    s = text.simplify_msg(message(f"{PICTURE}<p><img src='x' alt='a'></p>{PICTURE.replace('imgo', 'imgt')}"), ME)
    assert s["images"] == [AMS, AMS.replace("imgo", "imgt")]


def test_a_file_without_a_name_uses_its_title():
    s = text.simplify_msg(
        message("<URIObject><Title>Title: notes.txt</Title></URIObject>", "RichText/Media_GenericFile"), ME
    )
    assert s["text"] == "[file: notes.txt]"


DELETED = message("", properties={"deletetime": "1764496800000"}, id="2")
ROSTER = message("<addmember/>", "ThreadActivity/AddMember", id="3")


@pytest.fixture
def chat(monkeypatch) -> RecordingTeams:
    fake = RecordingTeams(messages={CHAT: [message("<p>hi</p>"), DELETED, ROSTER, message(CALL, "Event/Call", id="4")]})
    monkeypatch.setattr(ops, "Teams", lambda: fake)
    return fake


@pytest.mark.usefixtures("chat")
def test_history_keeps_calls_and_leaves_out_deleted_and_roster_events():
    assert [(m["id"], m["kind"]) for m in ops.op_history(CHAT)["messages"]] == [("1", "text"), ("4", "call")]


@pytest.mark.usefixtures("chat")
def test_history_keeps_deleted_messages_on_request():
    msgs = ops.op_history(CHAT, include_deleted=True)["messages"]
    assert [(m["id"], m["deleted"], m["text"]) for m in msgs][1] == ("2", True, "[deleted]")
    assert len(msgs) == 3


def test_cli_history_passes_deleted(monkeypatch):
    seen = []
    monkeypatch.setattr(cli, "op_history", lambda *a: seen.append(a) or {"messages": []})
    cli.main(["history", "--chat", "x", "--deleted"])
    assert seen == [("x", None, 50, None, True, False, None)]


def test_markdown_escapes_angle_words():
    out = text.body_html("Use List<String> and Map<K,V> here")
    assert out == "<p>Use List&lt;String&gt; and Map&lt;K,V&gt; here</p>"


def test_markdown_drops_no_raw_html():
    out = text.body_html('hi <img src="https://tracker.example/p.gif"> <b>x</b>')
    assert "<img" not in out
    assert "<b>" not in out
    assert "&lt;img" in out


def test_markdown_keeps_code_spans_and_fences():
    out = text.body_html("call `f<T>()` then\n\n```java\nList<String> xs;\n```\n\n~~~\na < b\n~~~")
    assert "<code>f&lt;T&gt;()</code>" in out
    assert "List&lt;String&gt; xs;" in out
    assert "a &lt; b" in out
    assert "&amp;lt;" not in out


@pytest.mark.parametrize("md", ["so:\n\n    List<String> x", "a `List<String>\nx` b", "- a\n\n        List<String> x"])
def test_markdown_escapes_code_once(md):
    out = text.body_html(md)
    assert "List&lt;String&gt;" in out
    assert "&amp;" not in out


def test_markdown_takes_no_html_block_or_script_link():
    out = text.body_html("<div>\n<script>x</script>\n</div>\n\n<javascript:alert(1)>")
    assert "<div" not in out
    assert "<script" not in out
    assert "&lt;javascript:alert(1)&gt;" in out


def test_markdown_keeps_autolinks():
    assert '<a href="https://example.com">https://example.com</a>' in text.body_html("see <https://example.com>")


def test_markdown_still_renders_markdown():
    out = text.body_html("**bold** > not a tag")
    assert out == "<p><strong>bold</strong> &gt; not a tag</p>"


def test_raw_html_goes_out_as_it_is():
    assert text.body_html("<b>x</b>", raw_html=True) == "<b>x</b>"


@pytest.mark.parametrize("command", ["send", "broadcast"])
def test_html_help_says_unsanitised(command, capsys):
    with pytest.raises(SystemExit):
        cli.main([command, "--help"])
    assert "unsanitised" in capsys.readouterr().out


def row(cid: str, last: str) -> dict:
    return {"id": cid, "kind": "group", "last": last, "lastMine": False, "lastFrom": "Ada"}


def test_waiting_from_compares_instants_not_strings():
    """01:30Z is after 02:18+01:00 (01:18Z), though it sorts before it as text."""
    chats = [row("19:a@thread.v2", "2026-12-01T01:30:00.000Z"), row("19:b@thread.v2", "2026-12-01T01:10:00.000Z")]
    assert [x["id"] for x in text.waiting_from(chats, "2026-12-01T02:18:00+01:00")] == ["19:a@thread.v2"]


def test_waiting_from_sorts_by_instant():
    chats = [row("19:a@thread.v2", "2026-12-01T09:00:00+01:00"), row("19:b@thread.v2", "2026-12-01T08:30:00.000Z")]
    assert [x["id"] for x in text.waiting_from(chats, "2026-11-30")] == ["19:a@thread.v2", "19:b@thread.v2"]


def test_utc_writes_the_chat_service_form():
    when = datetime(2026, 12, 1, 2, 18, 5, 123456, tzinfo=timezone(timedelta(hours=1)))
    assert text.utc(when) == "2026-12-01T01:18:05.123Z"


def test_ago_is_utc():
    since = ops.ago(1)
    assert since.endswith("Z")
    assert abs(datetime.fromisoformat(since) - (datetime.now(UTC) - timedelta(days=1))) < timedelta(seconds=5)


@pytest.mark.usefixtures("chat")
@pytest.mark.parametrize("since", ["yesterday", "2026-13-01", "1/12/2026"])
def test_history_rejects_bad_since(since):
    with pytest.raises(CotillaError, match="not an ISO date or time"):
        ops.op_history(CHAT, since=since)


def test_history_since_is_sent_in_utc(monkeypatch):
    seen = []

    class Spy(RecordingTeams):
        def messages(self, conv, limit, since):
            seen.append(since)
            return []

    monkeypatch.setattr(ops, "Teams", Spy)
    ops.op_history(CHAT, since="2026-11-30T11:03:00+01:00")
    assert seen == ["2026-11-30T10:03:00.000Z"]


def numbered(n: int, mtype: str = "RichText/Html") -> dict:
    return message(f"<p>m{n}</p>", mtype, id=str(n), originalarrivaltime=f"2026-11-30T10:{n:02d}:00.000Z")


def test_history_limit_counts_chatty_only_and_sets_more(monkeypatch):
    msgs = [numbered(n, "RichText/Html" if n % 3 == 0 else "ThreadActivity/AddMember") for n in range(30)]
    fake = RecordingTeams(messages={CHAT: msgs})
    monkeypatch.setattr(ops, "Teams", lambda: fake)
    got = ops.op_history(CHAT, limit=4)
    assert [m["id"] for m in got["messages"]] == ["18", "21", "24", "27"]
    assert got["more"] is True
    whole = ops.op_history(CHAT, limit=10)
    assert len(whole["messages"]) == 10
    assert whole["more"] is False


def test_history_stops_reading_a_long_run_of_events(monkeypatch):
    msgs = [numbered(0)] + [numbered(n, "ThreadActivity/TopicUpdate") for n in range(1, 59)]
    fake = RecordingTeams(messages={CHAT: msgs * 30})
    monkeypatch.setattr(ops, "HISTORY_FLOOR", 50)
    monkeypatch.setattr(ops, "Teams", lambda: fake)
    got = ops.op_history(CHAT, limit=3)
    assert got["more"] is True
    assert got["messages"] == []
    assert fake.read_messages == 51


def test_cli_history_says_when_more_remain(monkeypatch, capsys):
    monkeypatch.setattr(cli, "op_history", lambda *_a: {"messages": [], "more": True})
    cli.main(["history", "--chat", "x"])
    assert capsys.readouterr().err == "older messages remain: raise --limit or set --since\n"


def conversation(cid: str, topic: str, last: dict | None) -> dict:
    return {"id": cid, "threadProperties": {"topic": topic}, **({"lastMessage": last} if last else {})}


class CountingTeams(RecordingTeams):
    listed = 0

    def conversations(self, limit: int) -> list[dict]:
        self.listed += 1
        return super().conversations(limit)


def test_op_read_reports_skipped(monkeypatch):
    fake = CountingTeams(
        conversations=[
            conversation("19:a@thread.v2", "alerts-prod", message("<p>x</p>", id="7")),
            conversation("19:e@thread.v2", "empty", None),
        ]
    )
    monkeypatch.setattr(ops, "Teams", lambda: fake)
    got = ops.op_read(["alerts-prod", "19:old@thread.v2", "empty"])
    assert got["read"] == ["19:a@thread.v2"]
    assert got["upTo"] == {"19:a@thread.v2": "7"}
    assert got["skipped"] == [
        {"ref": "19:old@thread.v2", "chatId": "19:old@thread.v2", "reason": "not among the 500 most recent chats"},
        {"ref": "empty", "chatId": "19:e@thread.v2", "reason": "no message to mark read"},
    ]
    assert [c[:3] for c in fake.calls] == [("set_property", "19:a@thread.v2", "consumptionhorizon")]
    assert fake.listed == 1
