"""Calls: the Event/Call messages a call leaves in its chat, and the calls going on now.

The fixtures follow what a live account showed: a call leaves a callStarted message when it begins
and a callEnded message with the same <callId> when it ends; the start lists no participants, and
its meetingDetails times can be the placeholder 01/01/0001 00:00:00. Names and ids are invented.
"""

from datetime import UTC, datetime

from cotilla import text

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
