"""The pure helpers: message text, alert cards, chat summaries and section moves."""

import base64
import json

from cotilla import text

ME = "8:orgid:me"


def card(*texts):
    body = {"type": "AdaptiveCard", "body": [{"type": "TextBlock", "text": t} for t in texts]}
    return f'<URIObject><Swift b64="{base64.b64encode(json.dumps(body).encode()).decode()}"/></URIObject>'


def test_text_of_html():
    assert text.text_of("<p>hi&nbsp;there</p><ul><li>one</li><li>two</li></ul>") == "hi there\n• one\n• two"


def test_text_of_plain():
    assert text.text_of("  plain  ", "Text") == "plain"


def test_card_texts():
    assert text.card_texts(card("🔴 Golchin offers low", "now 0.2")) == ["🔴 Golchin offers low", "now 0.2"]


def test_card_texts_without_card():
    assert text.card_texts("<p>hello</p>") == []
    assert text.card_texts('<Swift b64="not base64!"/>') == []


def test_simplify_msg_uses_card_text():
    m = {"id": "1", "imdisplayname": "Workflows", "messagetype": "RichText/Html", "content": card("alert")}
    s = text.simplify_msg(m, ME)
    assert s["text"] == "alert"
    assert s["card"] is True
    assert s["mine"] is False


def test_kind():
    assert text.kind({"id": "19:a@thread.tacv2"}) == "channel"
    assert text.kind({"id": "19:a_b@unq.gbl.spaces"}) == "oneOnOne"
    assert text.kind({"id": "19:a@thread.v2"}) == "group"
    assert text.kind({"id": "48:notes"}) == "system"
    assert text.kind({"id": "19:a@thread.v2", "threadProperties": {"meetingInfo": "{}"}}) == "meeting"


def conv(cid, last_from, ts, mine=False, read_ms=0):
    return {
        "id": cid,
        "threadProperties": {"topic": cid},
        "properties": {"consumptionhorizon": f"0;{read_ms};0"},
        "lastMessage": {
            "id": "9",
            "imdisplayname": last_from,
            "from": ME if mine else "8:orgid:other",
            "originalarrivaltime": ts,
            "content": "x",
            "messagetype": "Text",
        },
    }


def test_summarise_unread():
    s = text.summarise(conv("19:g@thread.v2", "Ali", "2026-11-22T10:00:00Z"), ME)
    assert s["unread"] is True
    assert s["kind"] == "group"
    assert s["lastFrom"] == "Ali"


def test_summarise_own_message_is_read():
    assert text.summarise(conv("19:g@thread.v2", "Me", "2026-11-22T10:00:00Z", mine=True), ME)["unread"] is False


def test_waiting_from():
    chats = [
        text.summarise(conv("19:a@thread.v2", "Ali", "2026-11-22T09:00:00Z"), ME),
        text.summarise(conv("19:b@thread.v2", "Me", "2026-11-22T10:00:00Z", mine=True), ME),
        text.summarise(conv("19:c@thread.tacv2", "Bot", "2026-11-22T11:00:00Z"), ME),
        text.summarise(conv("19:d@thread.v2", "Sara", "2026-11-20T09:00:00Z"), ME),
    ]
    got = [x["id"] for x in text.waiting_from(chats, "Me", "2026-11-21")]
    assert got == ["19:a@thread.v2"]


def test_move_actions_moves_out_of_other_sections():
    acts = text.move_actions("chat", "target", ["fav", "target"])
    assert acts == [{"action": "RemoveItem", "folderId": "fav", "itemId": "chat"}]


def test_move_actions_adds_when_missing():
    assert text.move_actions("chat", "t", []) == [{"action": "AddItem", "folderId": "t", "itemId": "chat"}]


def test_reorder_is_a_permutation():
    order = ["x~QuickViews", "x~Favorites", "a", "b", "x~RecentChats"]
    new = text.reorder(order, ["b", "x~Favorites"])
    assert new == ["x~QuickViews", "b", "x~Favorites", "a", "x~RecentChats"]
    assert sorted(new) == sorted(order)


def test_body_html_renders_markdown_tables():
    out = text.body_html("| a | b |\n| - | - |\n| 1 | 2 |")
    assert "<table>" in out


def test_thread_id():
    assert text.thread_id("19:x", None) == "19:x"
    assert text.thread_id("19:x", "123") == "19:x;messageid=123"
