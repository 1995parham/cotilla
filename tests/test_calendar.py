"""The calendar: the Teams middle tier's calendarEvents route, the events cotilla makes of it, the command.

The event fields follow what a live account showed: times as ISO with an offset, the user's answer in
myResponseType, a Teams link in skypeTeamsMeetingUrl, and eventType Occurrence or Exception for one
occurrence of a series. Names and ids are invented.
"""

import json
from datetime import UTC, datetime

import pytest
from responses import matchers
from test_mcp import call
from test_mcp import text as text_of

from cotilla import cli, client, ops
from cotilla.errors import CotillaError

CALENDAR = "https://teams.microsoft.com/api/mt/emea/beta/me/calendarEvents"
JOIN = "https://teams.microsoft.com/l/meetup-join/19%3ameeting_x%40thread.v2/0"


def event(subject: str, start: str, end: str, **over: object) -> dict:
    """A calendarEvents item as the middle tier gives it."""
    return {
        "subject": subject,
        "startTime": start,
        "endTime": end,
        "organizerName": "Ada Example",
        "organizerAddress": "ada@acme.example",
        "myResponseType": "Accepted",
        "showAs": "Busy",
        "eventType": "Occurrence",
        "isOnlineMeeting": False,
        "objectId": "AAMk-1",
        **over,
    }


@pytest.fixture
def bearer(monkeypatch) -> list[str]:
    """The Bearer token of the calendar route, without MSAL: the scopes it was asked for."""
    asked: list[str] = []

    def token(scope):
        asked.append(scope)
        return {"access_token": "aad-spaces"}

    monkeypatch.setattr(client, "token", token)
    return asked


def test_the_route_sends_the_window_and_the_bearer_token(teams, http, bearer):
    window = matchers.query_param_matcher(
        {"StartDate": "2026-12-08T00:00:00.000Z", "EndDate": "2026-12-09T00:00:00.000Z"}
    )
    auth = matchers.header_matcher({"Authorization": "Bearer aad-spaces"})
    http.get(CALENDAR, json={"type": "x", "value": [event("Standup", "a", "b"), "noise"]}, match=[window, auth])
    got = teams.calendar("2026-12-08T00:00:00.000Z", "2026-12-09T00:00:00.000Z")
    assert [e["subject"] for e in got] == ["Standup"]
    assert bearer == [client.SKYPE_SCOPE]
    assert "Authentication" not in http.calls[0].request.headers  # the skype token stays on the chat session


@pytest.mark.usefixtures("bearer")
def test_an_empty_answer_is_no_events(teams, http):
    http.get(CALENDAR, body=b"")
    assert teams.calendar("a", "b") == []


@pytest.mark.usefixtures("bearer")
@pytest.mark.parametrize(
    ("kwargs", "shown"),
    [
        ({"status": 403, "body": "forbidden"}, "calendar GET -> HTTP 403 forbidden"),
        ({"body": "<html>"}, "calendar GET gave no JSON"),
    ],
)
def test_route_errors(teams, http, kwargs, shown):
    http.get(CALENDAR, **kwargs)
    with pytest.raises(CotillaError) as e:
        teams.calendar("a", "b")
    assert str(e.value) == shown


def test_an_event_becomes_a_row_with_utc_times():
    row = ops.calendar_row(
        event(
            "Baly review",
            "2026-12-08T10:30:00+00:00",
            "2026-12-08T12:00:00+00:00",
            isOnlineMeeting=True,
            skypeTeamsMeetingUrl=JOIN,
            location="Room 4",
            isCancelled=True,
        )
    )
    assert row == {
        "subject": "Baly review",
        "start": "2026-12-08T10:30:00.000Z",
        "end": "2026-12-08T12:00:00.000Z",
        "organizer": "Ada Example",
        "response": "Accepted",
        "showAs": "Busy",
        "cancelled": True,
        "recurring": True,
        "online": True,
        "joinUrl": JOIN,
        "location": "Room 4",
    }


def test_a_bare_event_keeps_its_gaps():
    row = ops.calendar_row({"organizerAddress": "bob@acme.example", "eventType": "SingleInstance", "location": ""})
    assert row["subject"] == ""
    assert row["start"] is None
    assert row["organizer"] == "bob@acme.example"
    assert row["recurring"] is False
    assert row["joinUrl"] is None
    assert row["location"] is None


class FakeCalendar:
    """A Teams session whose calendar is `events`; it records the windows asked for."""

    def __init__(self, events: list[dict]) -> None:
        self.events = events
        self.windows: list[tuple[str, str]] = []

    def calendar(self, start: str, end: str) -> list[dict]:
        self.windows.append((start, end))
        return self.events


@pytest.fixture
def utc_zone(monkeypatch):
    """Local time is UTC, so local midnights are fixed."""
    monkeypatch.setenv("TZ", "UTC")
    import time  # noqa: PLC0415 - only to apply TZ

    time.tzset()
    yield
    monkeypatch.undo()
    time.tzset()


@pytest.mark.usefixtures("utc_zone")
def test_the_operation_asks_for_whole_local_days_and_sorts_by_start(monkeypatch):
    fake = FakeCalendar(
        [
            event("Late", "2026-12-09T15:00:00+00:00", "2026-12-09T16:00:00+00:00"),
            event("Early", "2026-12-08T08:00:00+00:00", "2026-12-08T09:00:00+00:00"),
        ]
    )
    monkeypatch.setattr(ops, "Teams", lambda: fake)
    got = ops.op_calendar("2026-12-08", 2)
    assert fake.windows == [("2026-12-08T00:00:00.000Z", "2026-12-10T00:00:00.000Z")]
    assert (got["from"], got["to"]) == fake.windows[0]
    assert [e["subject"] for e in got["events"]] == ["Early", "Late"]


@pytest.mark.usefixtures("utc_zone")
def test_the_operation_defaults_to_today(monkeypatch):
    fake = FakeCalendar([])
    monkeypatch.setattr(ops, "Teams", lambda: fake)
    today = datetime.now(UTC).date().isoformat()
    assert ops.op_calendar()["from"] == f"{today}T00:00:00.000Z"


@pytest.mark.parametrize(
    ("day", "days", "shown"),
    [
        ("2026-12-08", 0, "days must be at least 1"),
        ("tomorrow", 1, "day must be a date such as 2026-12-08, not 'tomorrow'"),
    ],
)
def test_the_operation_refuses_a_bad_window(day, days, shown):
    with pytest.raises(CotillaError) as e:
        ops.op_calendar(day, days)
    assert str(e.value) == shown


@pytest.mark.usefixtures("utc_zone")
def test_the_command_prints_each_meeting(monkeypatch, capsys):
    fake = FakeCalendar(
        [
            event("Baly review", "2026-12-08T10:30:00+00:00", "2026-12-08T12:00:00+00:00", skypeTeamsMeetingUrl=JOIN),
            event(
                "Old sync", "2026-12-08T13:00:00+00:00", "2026-12-08T13:30:00+00:00", isCancelled=True, showAs="Free"
            ),
        ]
    )
    monkeypatch.setattr(ops, "Teams", lambda: fake)
    cli.run(cli.build_parser().parse_args(["calendar", "--day", "2026-12-08"]))
    assert capsys.readouterr().out.splitlines() == [
        "2026-12-08 10:30 to 2026-12-08 12:00  Baly review  [Accepted, Busy]  by Ada Example",
        f"    {JOIN}",
        "2026-12-08 13:00 to 2026-12-08 13:30  Old sync  [cancelled, Accepted, Free]  by Ada Example",
    ]


@pytest.mark.usefixtures("utc_zone")
def test_the_command_says_when_there_is_nothing(monkeypatch, capsys):
    monkeypatch.setattr(ops, "Teams", lambda: FakeCalendar([]))
    cli.run(cli.build_parser().parse_args(["calendar", "--json"]))
    assert json.loads(capsys.readouterr().out)["events"] == []
    cli.run(cli.build_parser().parse_args(["calendar"]))
    assert capsys.readouterr().out == "no events\n"


@pytest.mark.usefixtures("utc_zone")
def test_the_tool_returns_the_events(monkeypatch):
    monkeypatch.setattr(
        ops, "Teams", lambda: FakeCalendar([event("Standup", "2026-12-08T09:00:00+00:00", "2026-12-08T09:15:00+00:00")])
    )
    result = call("calendar", {"day": "2026-12-08"})
    assert not result.is_error, text_of(result)
    assert json.loads(text_of(result))["events"][0]["subject"] == "Standup"
