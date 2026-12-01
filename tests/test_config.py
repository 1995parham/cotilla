"""The paths of one login, and the private writer that keeps the token caches and the aliases."""

import json
import os
import stat
import subprocess
import sys
from pathlib import Path

import pytest

from cotilla import config
from cotilla.errors import CotillaError

posix = pytest.mark.skipif(os.name != "posix", reason="file modes are POSIX")


@posix
def test_private_write_mode_0600_and_dir_0700(tmp_path):
    path = tmp_path / "fresh" / "secret.json"
    config.write_private(path, "{}")
    assert path.read_text() == "{}"
    assert stat.S_IMODE(path.stat().st_mode) == 0o600
    assert stat.S_IMODE(path.parent.stat().st_mode) == 0o700


@posix
def test_private_write_narrows_an_existing_file(tmp_path):
    path = tmp_path / "secret.json"
    path.write_text("old")
    path.chmod(0o644)
    config.write_private(path, "new")
    assert path.read_text() == "new"
    assert stat.S_IMODE(path.stat().st_mode) == 0o600


def test_private_write_is_atomic(tmp_path, monkeypatch):
    path = tmp_path / "secret.json"
    path.write_text("old")

    def crash(_src, _dst):
        raise OSError("disk full")

    monkeypatch.setattr(config.Path, "replace", crash)
    with pytest.raises(OSError, match="disk full"):
        config.write_private(path, "new")
    assert path.read_text() == "old"
    assert [p.name for p in tmp_path.iterdir()] == ["secret.json"]


def test_private_write_keeps_non_ascii(tmp_path):
    path = tmp_path / "aliases.json"
    config.write_private(path, '{"café": "19:x"}')
    assert path.read_text(encoding="utf-8") == '{"café": "19:x"}'


def test_each_token_cache_has_its_own_skype_cache(tmp_path):
    one = config.skype_path(tmp_path / "work.token.json")
    other = config.skype_path(tmp_path / "home.token.json")
    assert one != other
    assert one == config.skype_path(tmp_path / "work.token.json")
    assert one.parent == config.STATE
    assert one.name.startswith("skype-")


def test_a_profile_names_the_skype_cache(tmp_path):
    assert config.skype_path(tmp_path / "token.json", "work") == config.STATE / "skype-work.json"


def paths(**env: str) -> dict:
    """config's paths as a fresh interpreter computes them from `env` (and the temporary HOME)."""
    code = (
        "import json; from cotilla import config as c; "
        "print(json.dumps({k: str(getattr(c, k)) for k in ('TOKEN', 'SKYPE', 'PROFILE')}))"
    )
    out = subprocess.run(
        [sys.executable, "-c", code], env={**os.environ, **env}, capture_output=True, text=True, check=True
    )
    return json.loads(out.stdout)


def test_a_profile_names_the_token_and_the_skype_cache(isolate):
    got = paths(COTILLA_PROFILE="work")
    assert got["TOKEN"] == str(isolate / ".config" / "cotilla" / "token-work.json")
    assert got["SKYPE"] == str(isolate / ".local" / "state" / "cotilla" / "skype-work.json")


def test_a_profile_name_cannot_leave_the_state_folder(isolate):
    got = paths(COTILLA_PROFILE="../../etc/x y")
    assert got["PROFILE"] == "..-..-etc-x-y"
    assert Path(got["SKYPE"]).parent == isolate / ".local" / "state" / "cotilla"
    assert Path(got["TOKEN"]).parent == isolate / ".config" / "cotilla"


def test_two_token_paths_without_a_profile_get_two_skype_caches(tmp_path):
    one = paths(COTILLA_TOKEN=str(tmp_path / "work.token.json"))
    other = paths(COTILLA_TOKEN=str(tmp_path / "home.token.json"))
    assert one["SKYPE"] != other["SKYPE"]
    assert one["TOKEN"] == str(tmp_path / "work.token.json")


def test_an_explicit_token_wins_over_the_profile(tmp_path):
    got = paths(COTILLA_PROFILE="work", COTILLA_TOKEN=str(tmp_path / "t.json"))
    assert got["TOKEN"] == str(tmp_path / "t.json")
    assert got["SKYPE"].endswith("skype-work.json")


@pytest.mark.parametrize(("value", "on"), [("1", True), ("true", True), ("YES", True), ("0", False), ("", False)])
def test_the_experimental_variable(monkeypatch, value, on):
    monkeypatch.setenv("COTILLA_EXPERIMENTAL", value)
    code = "from cotilla import config; print(config.EXPERIMENTAL)"
    out = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, check=True).stdout
    assert out.strip() == str(on)


def test_an_experimental_feature_is_refused_without_the_flag():
    with pytest.raises(CotillaError, match="COTILLA_EXPERIMENTAL=1"):
        config.require_experimental("edit")


@pytest.mark.usefixtures("experimental")
def test_an_experimental_feature_runs_with_the_flag():
    config.require_experimental("edit")
