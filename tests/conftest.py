"""Fixtures every test gets: no test may touch the real account, the real home folder or the network."""

import pytest

from cotilla import config

ENV = ("COTILLA_TOKEN", "COTILLA_ALIASES", "COTILLA_GROUPS", "COTILLA_TENANT")


@pytest.fixture(autouse=True)
def isolate(tmp_path, monkeypatch):
    """Point every cotilla path at a temporary home.

    config computes its paths at import time, so the environment alone is not enough: the module
    attributes are patched too, and the other modules read them at call time. The environment is set
    for what a test runs in a subprocess.
    """
    home = tmp_path / "home"
    conf = home / ".config"
    state = home / ".local" / "state"
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("XDG_CONFIG_HOME", str(conf))
    monkeypatch.setenv("XDG_STATE_HOME", str(state))
    for name in ENV:
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setattr(config, "CONFIG", conf / "cotilla")
    monkeypatch.setattr(config, "STATE", state / "cotilla")
    monkeypatch.setattr(config, "TOKEN", conf / "cotilla" / "token.json")
    monkeypatch.setattr(config, "ALIASES", conf / "cotilla" / "aliases.json")
    monkeypatch.setattr(config, "GROUPS", conf / "cotilla" / "groups.json")
    monkeypatch.setattr(config, "SKYPE", state / "cotilla" / "skype.json")
    monkeypatch.setattr(config, "TENANT", "organizations")
    return home
