"""The gitleaks rule that keeps real Teams ids out of the repository: any UUID fails unless it is allow-listed."""

import re
import tomllib
import uuid
from pathlib import Path

import pytest

from cotilla.auth import CLIENT_ID

ROOT = Path(__file__).resolve().parent.parent
CONFIG = ROOT / ".gitleaks.toml"

if not CONFIG.exists():
    pytest.skip(".gitleaks.toml is not shipped in the sdist", allow_module_level=True)

RULE = next(rule for rule in tomllib.loads(CONFIG.read_text())["rules"] if rule["id"] == "uuid")
PATTERN = re.compile(RULE["regex"])
ALLOWED = [re.compile(regex) for allowlist in RULE["allowlists"] for regex in allowlist["regexes"]]


def flagged(text: str) -> list[str]:
    """The UUIDs in text that the rule reports."""
    return [m.group() for m in PATTERN.finditer(text) if not any(a.search(m.group()) for a in ALLOWED)]


def test_extends_the_default_rules():
    assert tomllib.loads(CONFIG.read_text())["extend"]["useDefault"] is True


def test_a_real_looking_uuid_fails():
    real = str(uuid.uuid4())
    assert flagged(f'me = "{real}"') == [real]


def test_an_upper_case_uuid_fails():
    real = str(uuid.uuid4()).upper()
    assert flagged(real) == [real]


@pytest.mark.parametrize("example", ["00000000-0000-4000-8000-000000000001", "00000000-0000-4000-8000-000000000042"])
def test_the_invented_examples_pass(example):
    assert flagged(f"8:orgid:{example}") == []


def test_the_public_teams_client_id_passes():
    assert flagged(CLIENT_ID) == []


def test_only_the_example_prefix_is_allowed():
    near = "00000000-0000-4000-8000-" + "000000001234"  # joined at run time, so this file does not trip the scan
    assert flagged(near) == [near]


def test_no_tracked_text_carries_a_real_uuid():
    files = [ROOT / "README.md", *(ROOT / "src").rglob("*.py"), *(ROOT / "tests").rglob("*.py")]
    files += (ROOT / "tests" / "fixtures").glob("*.json")
    found = {str(path.relative_to(ROOT)): hits for path in files if (hits := flagged(path.read_text()))}
    assert found == {}
