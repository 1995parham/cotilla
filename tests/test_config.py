"""The private writer that keeps the token caches and the aliases."""

import os
import stat

import pytest

from cotilla import config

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
