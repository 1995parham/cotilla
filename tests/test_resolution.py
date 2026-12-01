"""How chats are named and how a reference finds one: a write must never reach a chat nobody named."""

import json
import re

import pytest

from cotilla import config, ops, text
from cotilla.errors import CotillaError

ME_OID = "00000000-0000-4000-8000-000000000001"
ADA_OID = "00000000-0000-4000-8000-000000000002"
ME = f"8:orgid:{ME_OID}"
ADA = f"8:orgid:{ADA_OID}"
CONTACTS = "https://emea.ng.msg.teams.microsoft.com/v1/users/ME/contacts/"


def conv(cid: str, topic: str | None = None, last_from: str | None = None, name: str = "", ts: str = "") -> dict:
    """A conversation as chatsvc lists it; `last_from` is the MRI of whoever wrote the last message."""
    last = {}
    if last_from:
        last = {
            "id": "9",
            "from": CONTACTS + last_from,
            "imdisplayname": name,
            "originalarrivaltime": ts or "2026-11-22T10:00:00Z",
            "content": "x",
            "messagetype": "Text",
        }
    return {"id": cid, "threadProperties": {"topic": topic} if topic else {}, "lastMessage": last}


ONE_TO_ONE = f"19:{ME_OID}_{ADA_OID}@unq.gbl.spaces"


def test_one_to_one_named_after_other_member_even_when_mine_last():
    # the user wrote last in the one-on-one; Ada's name is known from another chat
    convs = [conv(ONE_TO_ONE, last_from=ME, name="Me"), conv("19:g@thread.v2", "alerts-prod", ADA, "Ada Lovelace")]
    names = text.member_names(convs, ME)
    assert text.summarise(convs[0], ME, names)["title"] == "Ada Lovelace"


def test_one_to_one_with_nobody_known_names_the_start_of_the_other_id():
    assert text.summarise(conv(ONE_TO_ONE, last_from=ME, name="Me"), ME)["title"] == "1:1 with 00000000"


def test_one_to_one_with_a_malformed_id_is_unknown():
    assert text.summarise(conv("19:x@unq.gbl.spaces", last_from=ME, name="Me"), ME)["title"] == "1:1 (unknown)"


def test_one_to_one_never_named_after_a_third_sender():
    # a malformed one-on-one whose last sender is not its other member keeps no name
    other = "8:orgid:00000000-0000-4000-8000-000000000003"
    assert text.summarise(conv(ONE_TO_ONE, last_from=other, name="Eve"), ME)["title"] == "1:1 with 00000000"


def test_untitled_group_named_after_members_not_last_sender():
    """The regression: Ada wrote last in an untitled group, so it was titled 'Ada Lovelace'."""
    group = conv("19:g@thread.v2", last_from=ADA, name="Ada Lovelace")
    assert text.summarise(group, ME)["title"] == "untitled group"


def test_untitled_group_does_not_take_a_send_meant_for_a_person(recording):
    recording._conversations = [
        conv("19:g@thread.v2", last_from=ADA, name="Ada Lovelace", ts="2026-11-22T11:00:00Z"),
        conv(ONE_TO_ONE, last_from=ME, name="Me"),
    ]
    recording.sk["me"] = ME
    titles = {x["id"]: x["title"] for x in ops.list_chats(recording)}
    assert titles == {"19:g@thread.v2": "untitled group", ONE_TO_ONE: "Ada Lovelace"}
    assert ops.resolve(recording, "Ada Lovelace") == ONE_TO_ONE


def test_a_topic_wins():
    assert text.summarise(conv("19:g@thread.v2", "alerts-prod", ADA, "Ada"), ME)["title"] == "alerts-prod"


def test_last_mine():
    assert text.summarise(conv("19:g@thread.v2", "a", ME, "Me"), ME)["lastMine"] is True
    assert text.summarise(conv("19:g@thread.v2", "a", ADA, "Ada"), ME)["lastMine"] is False
    assert text.summarise(conv("19:g@thread.v2", "a"), ME)["lastMine"] is False


def test_waiting_uses_last_mine_not_name():
    """Teams may write the user's own name as "Example, Me"; the sender id still says it is theirs."""
    chats = [
        text.summarise(conv("19:a@thread.v2", "a", ME, "Example, Me", "2026-11-22T09:00:00Z"), ME),
        text.summarise(conv("19:b@thread.v2", "b", ADA, "Ada Lovelace", "2026-11-22T10:00:00Z"), ME),
        text.summarise(conv("19:c@thread.v2", "c", "8:orgid:bot", "Workflows", "2026-11-22T11:00:00Z"), ME),
    ]
    assert [x["id"] for x in text.waiting_from(chats, "2026-11-21", ("Workflows",))] == ["19:b@thread.v2"]


CHATS = [
    conv("19:prod@thread.v2", "alerts-prod"),
    conv("19:stage@thread.v2", "alerts-stage"),
    conv("19:sarah@thread.v2", "Sarah Lopez"),
    conv("19:alerts@thread.v2", "Alerts"),
]


@pytest.fixture
def chats(recording):
    recording._conversations = CHATS
    return recording


def test_alias_maps_to_id(chats):
    config.ALIASES.parent.mkdir(parents=True, exist_ok=True)
    config.ALIASES.write_text(json.dumps({"prod": "19:prod@thread.v2"}))
    assert ops.resolve(chats, "prod", write=True) == "19:prod@thread.v2"


def test_id_prefix_skips_listing(recording):
    def no_listing(_limit):
        raise AssertionError("listed the chats")

    recording.conversations = no_listing
    assert ops.find_chat(recording, "19:x@thread.v2", write=True) == {
        "id": "19:x@thread.v2",
        "title": None,
        "kind": "group",
    }


@pytest.mark.parametrize("write", [False, True])
def test_exact_title_wins_over_substrings(chats, write):
    assert ops.resolve(chats, "alerts", write=write) == "19:alerts@thread.v2"


def test_ambiguous_lists_candidates(chats):
    with pytest.raises(CotillaError, match="is ambiguous") as e:
        ops.resolve(chats, "alerts-")
    assert "19:prod@thread.v2  alerts-prod  [group]" in str(e.value)
    assert "19:stage@thread.v2  alerts-stage  [group]" in str(e.value)


def test_no_match(chats):
    with pytest.raises(CotillaError, match=re.escape("no chat matches 'nobody'")):
        ops.resolve(chats, "nobody", write=True)


def test_a_read_takes_a_single_partial_match(chats):
    assert ops.resolve(chats, "Sara") == "19:sarah@thread.v2"


def test_write_refuses_single_partial_match(chats):
    with pytest.raises(CotillaError, match="no chat is titled 'Sara'") as e:
        ops.resolve(chats, "Sara", write=True)
    assert "19:sarah@thread.v2  Sarah Lopez" in str(e.value)


def test_write_takes_the_whole_title_in_any_case(chats):
    assert ops.resolve(chats, "sarah lopez", write=True) == "19:sarah@thread.v2"
