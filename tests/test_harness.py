"""The test harness itself: every test runs in a temporary home."""

import os
from pathlib import Path

import pytest
import requests

from cotilla import config
from cotilla.client import Teams
from cotilla.errors import CotillaError

PATHS = ("CONFIG", "STATE", "TOKEN", "ALIASES", "GROUPS", "SKYPE")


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
    with pytest.raises((CotillaError, requests.ConnectionError)):
        Teams()
    assert all(isinstance(c.response, requests.ConnectionError) for c in http.calls)
