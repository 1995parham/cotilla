"""The test harness itself: every test runs in a temporary home."""

import os
from pathlib import Path

from cotilla import config

PATHS = ("CONFIG", "STATE", "TOKEN", "ALIASES", "GROUPS", "SKYPE")


def test_paths_live_in_the_temporary_home(isolate):
    for name in PATHS:
        assert getattr(config, name).is_relative_to(isolate), name
    assert Path(os.environ["HOME"]) == isolate
    assert config.TENANT == "organizations"
    assert "COTILLA_TOKEN" not in os.environ
