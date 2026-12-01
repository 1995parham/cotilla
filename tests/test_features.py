"""The features for the daily triage: one message by id or link, catch-up, mentions, read marks,
edit and delete, and thread replies. Routes nobody has checked live run only with COTILLA_EXPERIMENTAL."""

import pytest
from conftest import CHAT, ME, RecordingTeams

from cotilla import ops
from cotilla.errors import CotillaError

PROD = "19:alerts-prod@thread.v2"
MSGS = f"{CHAT}/v1/users/ME/conversations/19%3Aalerts-prod%40thread.v2/messages"
ADA = "8:orgid:ada"


def raw(mid: str, text: str = "hi", sender: str = ADA, at: str = "2026-11-22T10:00:00.000Z", **extra) -> dict:
    """A chat service message, from Ada unless `sender` says otherwise."""
    return {
        "id": mid,
        "from": f"{CHAT}/v1/users/ME/contacts/{sender}",
        "imdisplayname": "Me" if sender == ME else "Ada Example",
        "originalarrivaltime": at,
        "messagetype": "RichText/Html",
        "content": text,
        **extra,
    }


def use(monkeypatch, conversations: list[dict] | None = None, messages: dict | None = None) -> RecordingTeams:
    fake = RecordingTeams(conversations=conversations, messages=messages)
    monkeypatch.setattr(ops, "Teams", lambda: fake)
    return fake


# one message by id


@pytest.mark.usefixtures("experimental")
def test_teams_message_gets_one_message_by_id(teams, http):
    http.get(f"{MSGS}/5", json=raw("5", "disk full"))
    assert teams.message(PROD, "5")["content"] == "disk full"


@pytest.mark.usefixtures("experimental")
def test_teams_message_refuses_an_answer_for_another_message(teams, http):
    http.get(f"{MSGS}/5", json={})
    with pytest.raises(CotillaError, match="no message 5"):
        teams.message(PROD, "5")


@pytest.mark.usefixtures("experimental")
def test_find_message_uses_the_direct_route(monkeypatch):
    fake = use(monkeypatch, messages={PROD: [raw("4"), raw("5", "disk full")]})
    assert ops.find_message(ops.Teams(), PROD, "5")["text"] == "disk full"
    assert fake.fetched == [(PROD, "5")]
    assert fake.read_messages == 0


@pytest.mark.usefixtures("experimental")
def test_find_message_falls_back_to_the_scan_on_404(teams, http):
    http.get(f"{MSGS}/5", status=404)
    http.get(MSGS, json={"messages": [raw("6"), raw("5", "disk full")]})
    assert ops.find_message(teams, PROD, "5")["text"] == "disk full"


def test_find_message_scans_without_the_flag(monkeypatch):
    fake = use(monkeypatch, messages={PROD: [raw("5", "disk full"), raw("6")]})
    assert ops.find_message(ops.Teams(), PROD, "5")["text"] == "disk full"
    assert fake.fetched == []


def test_find_message_names_how_far_it_looked(monkeypatch):
    use(monkeypatch, messages={PROD: [raw("6")]})
    with pytest.raises(CotillaError, match="no message 5 among the last 500"):
        ops.find_message(ops.Teams(), PROD, "5")


@pytest.mark.usefixtures("experimental")
def test_react_fetches_its_message_by_id(monkeypatch):
    fake = use(monkeypatch, messages={PROD: [raw("5", "disk full")]})
    r = ops.op_react(PROD, "5")
    assert r["text"] == "disk full"
    assert fake.fetched == [(PROD, "5")]
