"""How chats are named and how a reference finds one: a write must never reach a chat nobody named."""

from cotilla import ops, text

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


def test_one_to_one_with_nobody_known_is_unknown():
    assert text.summarise(conv(ONE_TO_ONE, last_from=ME, name="Me"), ME)["title"] == "1:1 (unknown)"


def test_one_to_one_never_named_after_a_third_sender():
    # a malformed one-on-one whose last sender is not its other member keeps no name
    other = "8:orgid:00000000-0000-4000-8000-000000000003"
    assert text.summarise(conv(ONE_TO_ONE, last_from=other, name="Eve"), ME)["title"] == "1:1 (unknown)"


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
