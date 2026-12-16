"""Calls: the Event/Call messages a call leaves in its chat, and the calls going on now.

The fixtures follow what a live account showed: a call leaves a callStarted message when it begins
and a callEnded message with the same <callId> when it ends; the start lists no participants, and
its meetingDetails times can be the placeholder 01/01/0001 00:00:00. Names and ids are invented.
"""

import json
from collections.abc import Iterator
from datetime import UTC, datetime, timedelta

import pytest
from conftest import RecordingTeams
from test_mcp import call
from test_mcp import text as text_of

from cotilla import cli, config, ops, text
from cotilla.errors import CotillaError

ME = "8:orgid:me"
PLACEHOLDER = "01/01/0001 00:00:00"
CALL_1 = "00000000-0000-4000-8000-000000000001"


def call_time(at: datetime | None) -> str:
    """A time as a call message writes it (UTC), or the placeholder for None."""
    return at.astimezone(UTC).strftime("%m/%d/%Y %H:%M:%S") if at else PLACEHOLDER


def details(organizer: str = "ada@acme.example", meeting_type: str = "Adhoc") -> str:
    return (
        f"<meetingDetails><organizerUpn>{organizer}</organizerUpn><meetingType>{meeting_type}</meetingType>"
        f"<startTime>{PLACEHOLDER}</startTime><endTime>{PLACEHOLDER}</endTime>"
        "<hasEphemeralTranscript>False</hasEphemeralTranscript><isRecapEnabled>False</isRecapEnabled>"
        "</meetingDetails>"
    )


def started(call_id: str, at: datetime | None, conv: str = "19:team@thread.v2", **kw: str) -> str:
    """The body of a callStarted message."""
    return (
        f'<partlist alt=""></partlist>{details(**kw)}<callEventType>callStarted</callEventType>'
        f"<conversationStartTime>{call_time(at)}</conversationStartTime>"
        f"<conversationUrl>https://emea.ng.msg.teams.microsoft.com/v1/conversations/{conv}</conversationUrl>"
        f"<callId>{call_id}</callId>"
    )


def ended(
    call_id: str, at: datetime | None, seconds: float, parts: list[tuple[str, str]], conv: str = "19:team@thread.v2"
) -> str:
    """The body of a callEnded message, with its participants as (MRI, display name)."""
    listed = "".join(
        f'<part identity="{mri}"><name>{mri}</name><displayName>{name}</displayName>'
        f"<duration>{seconds}</duration></part>"
        for mri, name in parts
    )
    return (
        f'<ended/><partlist type="ended" alt="">{listed}</partlist>{details()}'
        f"<callEventType>callEnded</callEventType><duration>{seconds}</duration>"
        f"<endTime>{call_time(datetime.now(UTC))}</endTime><conversationType>GroupChat</conversationType>"
        f"<conversationStartTime>{call_time(at)}</conversationStartTime>"
        f"<conversationUrl>https://emea.ng.msg.teams.microsoft.com/v1/conversations/{conv}</conversationUrl>"
        f"<callId>{call_id}</callId>"
    )


AT = datetime(2026, 10, 27, 13, 21, 56, tzinfo=UTC)
PARTS = [("8:orgid:ada", "Ada Example"), (ME, "Me"), ("8:orgid:bob", "Bob Example")]


def test_a_call_start_says_who_organised_it_and_when():
    assert text.call_info(started(CALL_1, AT)) == {
        "callId": CALL_1,
        "ended": False,
        "startedAt": "2026-10-27T13:21:56.000Z",
        "organizer": "ada@acme.example",
        "meetingType": "Adhoc",
        "seconds": None,
        "participants": [],
    }


def test_a_call_end_gives_its_duration_and_participants():
    info = text.call_info(ended(CALL_1, AT, 1500.4, PARTS))
    assert info["ended"] is True
    assert info["seconds"] == 1500.4
    assert info["participants"] == ["Ada Example", "Me", "Bob Example"]
    assert info["startedAt"] == "2026-10-27T13:21:56.000Z"


def test_the_placeholder_time_is_no_time():
    assert text.call_info(started(CALL_1, None))["startedAt"] is None
    assert text.call_time(PLACEHOLDER) is None
    assert text.call_time("not a time") is None


def test_call_text_reads_the_event_type():
    assert text.call_text(started(CALL_1, AT)) == "[call started]"
    assert text.call_text(ended(CALL_1, AT, 1500, PARTS)) == "[call ended, 25 min]"


def test_an_event_type_wins_over_the_ended_marker():
    assert text.call_ended("<callEventType>callStarted</callEventType><ended/>") is False
    assert text.call_ended('<partlist type="ended"/>') is True


def test_call_names_are_the_participants_but_me():
    assert text.call_names(ended(CALL_1, AT, 60, PARTS), ME) == {
        "8:orgid:ada": "Ada Example",
        "8:orgid:bob": "Bob Example",
    }
    assert text.call_names(started(CALL_1, AT), ME) == {}


def test_a_call_message_reads_as_a_call():
    raw = {"id": "1", "messagetype": "Event/Call", "content": ended(CALL_1, AT, 90, PARTS), "properties": {}}
    row = text.simplify_msg(raw, ME)
    assert (row["kind"], row["text"]) == ("call", "[call ended, 2 min]")


TEAM = "19:team@thread.v2"
DESK = "19:desk@thread.v2"
GONE = "19:gone@thread.v2"
ADA_1ON1 = "19:ada_me@unq.gbl.spaces"
CALL_2 = "00000000-0000-4000-8000-000000000002"
CALL_3 = "00000000-0000-4000-8000-000000000003"


def ago(minutes: float) -> datetime:
    return datetime.now(UTC) - timedelta(minutes=minutes)


def conversation(cid: str, topic: str | None, minutes: float = 0) -> dict:
    last = {"originalarrivaltime": text.utc(ago(minutes)), "messagetype": "RichText/Html", "content": "x"}
    props = {"topic": topic} if topic else {}
    return {"id": cid, "threadProperties": props, "lastMessage": {**last, "imdisplayname": "Ada"}}


def call_message(mid: str, content: str, minutes: float, sender: str = "8:orgid:ada", name: str = "Ada") -> dict:
    """An Event/Call message as the chat service lists it, arrived `minutes` ago."""
    return {
        "id": mid,
        "originalarrivaltime": text.utc(ago(minutes)),
        "messagetype": "Event/Call",
        "content": content,
        "from": f"https://emea.ng.msg.teams.microsoft.com/v1/users/ME/contacts/{sender}",
        "imdisplayname": name,
        "properties": {},
    }


class CallTeams(RecordingTeams):
    """Fails to read the conversation GONE, as a chat the user left does."""

    def pages(self, conv: str, since: str | None) -> Iterator[dict]:
        if conv == GONE:
            raise CotillaError("chatsvc GET … -> HTTP 403 not a member")
        yield from super().pages(conv, since)


def use(monkeypatch, conversations: list[dict], messages: dict[str, list[dict]]) -> CallTeams:
    fake = CallTeams(conversations=conversations, messages=messages)
    monkeypatch.setattr(ops, "Teams", lambda: fake)
    return fake


def link(conv: str, mid: str) -> str:
    return text.message_link(conv, mid)


def test_an_ongoing_call_is_a_start_with_no_end(monkeypatch):
    # One clock read: a second ago() call can land in the next second and fail the compare.
    start = ago(30)
    use(monkeypatch, [conversation(TEAM, "Platform")], {TEAM: [call_message("10", started(CALL_1, start), 30)]})
    found = ops.op_calls()
    assert found == {
        "ongoing": [
            {
                "chatId": TEAM,
                "chat": "Platform",
                "kind": "group",
                "callId": CALL_1,
                "startedAt": text.call_time(call_time(start)),
                "minutes": 30,
                "organizer": "ada@acme.example",
                "meetingType": "Adhoc",
                "link": link(TEAM, "10"),
            }
        ],
        "ended": [],
        "skipped": [],
    }


def test_a_finished_call_is_not_ongoing_and_is_listed_with_ended(monkeypatch):
    start = ago(40)
    messages = [
        call_message("10", started(CALL_1, start), 40),
        call_message("11", ended(CALL_1, start, 1500, PARTS), 15),
    ]
    use(monkeypatch, [conversation(TEAM, "Platform")], {TEAM: messages})
    assert ops.op_calls()["ongoing"] == []
    (row,) = ops.op_calls(ended=True)["ended"]
    assert row == {
        "chatId": TEAM,
        "chat": "Platform",
        "kind": "group",
        "callId": CALL_1,
        "startedAt": text.call_time(call_time(start)),
        "endedAt": messages[1]["originalarrivaltime"],
        "minutes": 25,
        "participants": ["Ada Example", "Me", "Bob Example"],
        "organizer": "ada@acme.example",
        "meetingType": "Adhoc",
        "link": link(TEAM, "10"),
    }


def test_an_end_without_its_start_is_an_ended_call(monkeypatch):
    end = call_message("11", ended(CALL_1, None, 600, PARTS), 5)
    use(monkeypatch, [conversation(TEAM, "Platform")], {TEAM: [end]})
    found = ops.op_calls(ended=True)
    assert found["ongoing"] == []
    (row,) = found["ended"]
    assert row["minutes"] == 10
    assert row["link"] == link(TEAM, "11")
    end_at = text.instant(end["originalarrivaltime"])
    assert end_at is not None
    assert row["startedAt"] == text.utc(end_at - timedelta(seconds=600))


def test_two_calls_in_one_chat(monkeypatch):
    messages = [
        call_message("10", started(CALL_1, ago(90)), 90),
        call_message("11", ended(CALL_1, ago(90), 1800, PARTS), 60),
        call_message("12", started(CALL_2, ago(20), meeting_type="Scheduled"), 20, "8:orgid:bob", "Bob Example"),
    ]
    use(monkeypatch, [conversation(TEAM, "Platform")], {TEAM: messages})
    found = ops.op_calls(ended=True)
    assert [(c["callId"], c["minutes"], c["meetingType"]) for c in found["ongoing"]] == [(CALL_2, 20, "Scheduled")]
    assert [(c["callId"], c["minutes"]) for c in found["ended"]] == [(CALL_1, 30)]


def test_the_placeholder_start_time_falls_back_to_the_arrival_time(monkeypatch):
    start = call_message("10", started(CALL_1, None), 45)
    use(monkeypatch, [conversation(TEAM, "Platform")], {TEAM: [start]})
    (row,) = ops.op_calls()["ongoing"]
    assert row["startedAt"] == start["originalarrivaltime"]
    assert row["minutes"] == 45


def test_a_failing_chat_is_skipped_and_the_others_kept(monkeypatch):
    use(
        monkeypatch,
        [conversation(GONE, "Old team"), conversation(TEAM, "Platform", 1)],
        {TEAM: [call_message("10", started(CALL_1, ago(5)), 5)]},
    )
    found = ops.op_calls()
    assert [c["callId"] for c in found["ongoing"]] == [CALL_1]
    assert found["skipped"] == [{"chatId": GONE, "chat": "Old team", "error": "chatsvc GET … -> HTTP 403 not a member"}]


def test_calls_newest_first_across_chats_and_only_in_the_window(monkeypatch):
    fake = use(
        monkeypatch,
        [
            conversation(TEAM, "Platform", 50),
            conversation(DESK, "Desk", 10),
            conversation("19:quiet@thread.v2", "Quiet", 60 * 24),
        ],
        {
            TEAM: [call_message("10", started(CALL_1, ago(50)), 50)],
            DESK: [call_message("20", started(CALL_3, ago(10)), 10)],
            "19:quiet@thread.v2": [call_message("30", started(CALL_2, ago(60 * 24)), 60 * 24)],
        },
    )
    assert [c["chat"] for c in ops.op_calls()["ongoing"]] == ["Desk", "Platform"]
    assert fake.read_messages == 2
    assert [c["chat"] for c in ops.op_calls(hours=0.5)["ongoing"]] == ["Desk"]


def test_calls_remember_the_participants_and_name_a_one_on_one(monkeypatch):
    messages = [
        call_message("10", started(CALL_1, ago(40), ADA_1ON1), 40, name="Ada Example"),
        call_message("11", ended(CALL_1, ago(40), 600, PARTS, ADA_1ON1), 30, ME, "Me"),
        call_message("12", started(CALL_2, ago(5), ADA_1ON1), 5, ME, "Me"),
    ]
    use(monkeypatch, [conversation(ADA_1ON1, None)], {ADA_1ON1: messages})
    (row,) = ops.op_calls()["ongoing"]
    assert (row["chat"], row["kind"]) == ("Ada Example", "oneOnOne")
    assert config.load_names() == {"8:orgid:ada": "Ada Example", "8:orgid:bob": "Bob Example"}


def test_only_call_messages_with_a_call_id_count(monkeypatch):
    chatter = call_message("9", "<p>joining now</p>", 6) | {"messagetype": "RichText/Html"}
    messages = [chatter, call_message("10", '<partlist type="started" alt=""></partlist>', 5)]
    use(monkeypatch, [conversation(TEAM, "Platform")], {TEAM: messages})
    assert ops.op_calls(ended=True) == {"ongoing": [], "ended": [], "skipped": []}


@pytest.mark.parametrize(
    ("hours", "chats", "error"), [(0, 50, "hours must be more than 0"), (12, 0, "chats must be at least 1")]
)
def test_calls_refuses_an_empty_window(hours, chats, error):
    with pytest.raises(CotillaError, match=error):
        ops.op_calls(hours, chats)


def test_the_command_says_when_no_call_is_going_on(monkeypatch, capsys):
    use(monkeypatch, [conversation(TEAM, "Platform")], {TEAM: []})
    cli.main(["calls"])
    assert capsys.readouterr().out == "no ongoing calls\n"


def test_the_command_prints_ongoing_and_ended_calls(monkeypatch, capsys):
    messages = [
        call_message("10", started(CALL_1, ago(90)), 90),
        call_message("11", ended(CALL_1, ago(90), 1800, PARTS), 60),
        call_message("12", started(CALL_2, ago(20)), 20),
    ]
    use(monkeypatch, [conversation(GONE, "Old team"), conversation(TEAM, "Platform")], {TEAM: messages})
    cli.main(["calls", "--hours", "3", "--chats", "5", "--ended"])
    out, err = capsys.readouterr()
    shown = out.splitlines()
    assert shown[0].startswith("● since ")
    assert shown[0].endswith(", 20 min  Platform  [group]  by ada@acme.example (Adhoc)")
    assert shown[1] == f"    {link(TEAM, '12')}"
    assert shown[3] == "ended:"
    assert shown[4].endswith(", 30 min  Platform  [group]")
    assert shown[5] == "    Ada Example, Me, Bob Example"
    assert err == "skipped Old team: chatsvc GET … -> HTTP 403 not a member\n"


def test_the_command_prints_json(monkeypatch, capsys):
    use(monkeypatch, [conversation(TEAM, "Platform")], {TEAM: [call_message("10", started(CALL_1, ago(5)), 5)]})
    cli.main(["calls", "--json"])
    assert '"callId": "00000000-0000-4000-8000-000000000001"' in capsys.readouterr().out


def test_the_mcp_tool_returns_the_ongoing_calls_also_read_only(monkeypatch):
    use(monkeypatch, [conversation(TEAM, "Platform")], {TEAM: [call_message("10", started(CALL_1, ago(5)), 5)]})
    monkeypatch.setattr(config, "READONLY", True)
    result = call("calls", {"hours": 1})
    assert not result.is_error
    assert [c["callId"] for c in json.loads(text_of(result))["ongoing"]] == [CALL_1]
