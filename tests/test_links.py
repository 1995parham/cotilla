"""Teams message links: built for every message, and taken wherever a chat or a message is named."""

import pytest

from cotilla import ops, text
from cotilla.errors import CotillaError

CHAT = "19:alerts-prod@thread.v2"
CHANNEL = "19:general@thread.tacv2"


def test_a_chat_link_round_trips():
    link = text.message_link(CHAT, "1700000000000")
    assert link.startswith("https://teams.microsoft.com/l/message/19%3Aalerts-prod%40thread.v2/1700000000000?")
    assert text.parse_link(link) == (CHAT, "1700000000000", None)


def test_a_channel_post_is_its_own_parent():
    link = text.message_link(CHANNEL, "1700000000000")
    assert link.endswith("?parentMessageId=1700000000000")
    assert text.parse_link(link) == (CHANNEL, "1700000000000", None)


def test_a_channel_reply_names_its_post():
    link = text.message_link(CHANNEL, "1700000000500", parent="1700000000000")
    assert link.endswith("?parentMessageId=1700000000000")
    assert text.parse_link(link) == (CHANNEL, "1700000000500", "1700000000000")


def test_a_link_the_client_copied_parses():
    copied = (
        "https://teams.microsoft.com/l/message/19%3Ageneral%40thread.tacv2/1700000000500"
        "?tenantId=00000000-0000-4000-8000-000000000001&groupId=00000000-0000-4000-8000-000000000002"
        "&parentMessageId=1700000000000&teamName=Acme&channelName=General&createdTime=1700000000500"
    )
    assert text.parse_link(copied) == (CHANNEL, "1700000000500", "1700000000000")


@pytest.mark.parametrize(
    "bad",
    [
        "https://teams.microsoft.com/l/channel/19%3Ageneral%40thread.tacv2/General",
        "https://teams.microsoft.com/l/message/19%3Ageneral%40thread.tacv2",
        "https://teams.microsoft.com/l/message//1700000000000",
        "http://teams.microsoft.com/l/message/19%3Aa%40thread.v2/1",
        "https://teams.example/l/message/19%3Aa%40thread.v2/1",
        "not a link",
    ],
)
def test_a_malformed_link_is_refused(bad):
    with pytest.raises(CotillaError, match="not a Teams message link"):
        text.parse_link(bad)


def test_is_link():
    assert text.is_link(text.message_link(CHAT, "1"))
    assert not text.is_link(CHAT)


def test_a_history_row_carries_its_link():
    row = text.simplify_msg({"id": "5", "messagetype": "Text", "content": "hi"}, "8:orgid:me", CHAT)
    assert row["link"] == text.message_link(CHAT, "5")


def test_a_thread_row_links_under_its_post():
    row = text.simplify_msg({"id": "7", "messagetype": "Text", "content": "hi"}, None, f"{CHANNEL};messageid=5")
    assert text.parse_link(row["link"]) == (CHANNEL, "7", "5")


def test_a_reply_read_from_the_channel_names_its_post_from_its_conversation_link():
    raw = {
        "id": "7",
        "messagetype": "Text",
        "content": "hi",
        "conversationLink": f"https://emea.ng.msg.teams.microsoft.com/v1/users/ME/conversations/{CHANNEL};messageid=5",
    }
    assert text.parse_link(text.simplify_msg(raw, None)["link"]) == (CHANNEL, "7", "5")
    assert text.parse_link(text.simplify_msg(raw, None, CHANNEL)["link"]) == (CHANNEL, "7", "5")


def test_a_row_without_a_conversation_has_no_link():
    assert text.simplify_msg({"id": "7", "messagetype": "Text", "content": "hi"}, None)["link"] is None


def test_a_link_names_its_chat(recording):
    link = text.message_link(CHAT, "5")
    assert ops.find_chat(recording, link) == {"id": CHAT, "title": None, "kind": "group"}
    assert ops.resolve(recording, link, write=True) == CHAT
