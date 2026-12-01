"""The files a stranger meets first: code owners, issue and pull request templates, release notes."""

from pathlib import Path

import pytest
import yaml

GITHUB = Path(__file__).resolve().parent.parent / ".github"

if not GITHUB.is_dir():
    pytest.skip("the .github folder is not shipped in the sdist", allow_module_level=True)


def load(name: str) -> dict:
    return yaml.safe_load((GITHUB / name).read_text())


def test_the_maintainer_owns_everything():
    rules = [line.split() for line in (GITHUB / "CODEOWNERS").read_text().splitlines() if line and line[0] != "#"]
    assert rules == [["*", "@1995parham"]]
