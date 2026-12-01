"""The test harness itself: every test runs in a temporary home."""

import os
from pathlib import Path

import pytest
import requests

from cotilla import config, ops
from cotilla.client import Teams
from cotilla.errors import CotillaError

PATHS = ("CONFIG", "STATE", "TOKEN", "ALIASES", "GROUPS", "SKYPE", "LEGACY_SKYPE")


def test_paths_live_in_the_temporary_home(isolate):
    for name in PATHS:
        assert getattr(config, name).is_relative_to(isolate), name
    assert Path(os.environ["HOME"]) == isolate
    assert config.TENANT == "organizations"
    assert "COTILLA_TOKEN" not in os.environ


def test_network_guard():
    with pytest.raises(requests.ConnectionError):
        requests.get("https://teams.microsoft.com/", timeout=1)


def test_teams_without_a_login_never_reaches_the_network(http):
    # MSAL's authority discovery is the first request; the guard refuses it like any other
    with pytest.raises(CotillaError, match="ConnectionError"):
        Teams()
    assert all(isinstance(c.response, requests.ConnectionError) for c in http.calls)


def test_teams_fixture_uses_the_cached_token(teams, http):
    assert teams.region == "emea"
    assert teams.s.headers["Authentication"] == "skypetoken=skype-token"
    assert len(http.calls) == 0


def test_recording_teams_records_writes(recording):
    recording._conversations = [{"id": "19:alerts-prod@thread.v2", "threadProperties": {"topic": "alerts-prod"}}]
    assert ops.op_send("alerts-prod", "hi")["dryRun"] is True
    assert recording.calls == []
    assert ops.op_send("alerts-prod", "hi", yes=True)["to"] == "19:alerts-prod@thread.v2"
    assert recording.calls == [("send", "19:alerts-prod@thread.v2", "<p>hi</p>", None)]
