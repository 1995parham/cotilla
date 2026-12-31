"""The real Keychain calls, on a temporary keychain; the login keychain is never touched."""

import subprocess
import sys
import threading

import pytest

if sys.platform != "darwin":
    pytest.skip("the Keychain is macOS only", allow_module_level=True)

from msal_extensions.osx import Keychain, KeychainError

from cotilla import keychain

SECURITY = "/usr/bin/security"
SAVE = """
import pathlib, sys
from cotilla import keychain
keychain.replace("s", "a", sys.argv[2], pathlib.Path(sys.argv[1]))
"""


@pytest.fixture(autouse=True)
def no_windows():
    """A Keychain call that would ask the user fails instead."""
    keychain._SECURITY.SecKeychainSetUserInteractionAllowed(0)
    yield
    keychain._SECURITY.SecKeychainSetUserInteractionAllowed(1)


@pytest.fixture
def store(tmp_path):
    path = tmp_path / "test.keychain-db"
    for command in (["create-keychain", "-p", "test"], ["set-keychain-settings"], ["unlock-keychain", "-p", "test"]):
        subprocess.run([SECURITY, *command, str(path)], check=True, capture_output=True)
    yield path
    subprocess.run([SECURITY, "delete-keychain", str(path)], check=True, capture_output=True)


def read(store):
    with Keychain(str(store)) as k:
        return k.get_generic_password("s", "a")


def save_elsewhere(store, text):
    subprocess.run([sys.executable, "-c", SAVE, str(store), text], check=True)


def test_replace_adds_then_updates(store):
    keychain.replace("s", "a", "one", store)
    assert read(store) == "one"
    keychain.replace("s", "a", "دو", store)
    assert read(store) == "دو"


def test_reads_and_saves_survive_a_save_by_another_process(store):
    keychain.replace("s", "a", "one", store)
    keychain.replace("s", "a", "two", store)  # the replacement took the reference that must be released
    for text in ("three", "four"):
        save_elsewhere(store, text)
        assert read(store) == text
    keychain.replace("s", "a", "five", store)
    assert read(store) == "five"


def test_a_failed_call_reports_its_status():
    # not with a missing keychain: macOS answers that with a window that offers to make a new one
    with pytest.raises(KeychainError) as failed:
        keychain._check(-25293)
    assert failed.value.exit_status == -25293


def test_a_save_waits_for_the_other_writer(tmp_path, monkeypatch):
    saved: list[tuple[str, ...]] = []
    monkeypatch.setattr(keychain, "replace", lambda *args: saved.append(args))
    item = keychain.Item(tmp_path / "item.signal", "s", "a")
    with keychain._one_writer(tmp_path / "item.lock"):
        other = threading.Thread(target=item.save, args=("text",))
        other.start()
        other.join(0.2)
        assert saved == []
    other.join(5)
    assert saved == [("s", "a", "text")]
