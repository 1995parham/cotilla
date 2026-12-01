"""The CI hardening: every action pinned by commit, no checkout that keeps the token, a timeout on every job."""

import re
from pathlib import Path

import pytest

WORKFLOWS = Path(__file__).resolve().parent.parent / ".github" / "workflows"

if not WORKFLOWS.is_dir():
    pytest.skip("the workflows are not shipped in the sdist", allow_module_level=True)

FILES = sorted(WORKFLOWS.glob("*.yml"))
USES = re.compile(r"^\s*(?:- )?uses:\s*(\S+)(.*)$", re.MULTILINE)
PINNED = re.compile(r"^[\w.-]+/[\w./-]+@[0-9a-f]{40}$")


def test_there_are_workflows():
    assert {path.name for path in FILES} >= {"ci.yml", "zizmor.yml", "upgrade.yml", "release.yml"}


@pytest.mark.parametrize("path", FILES, ids=lambda path: path.name)
def test_every_action_is_pinned_by_commit_with_its_version(path):
    uses = USES.findall(path.read_text())
    assert uses
    for action, rest in uses:
        assert PINNED.match(action), action
        assert re.fullmatch(r"\s*# v?\d+(\.\d+)*", rest), action


@pytest.mark.parametrize("path", FILES, ids=lambda path: path.name)
def test_every_checkout_drops_the_token(path):
    text = path.read_text()
    assert text.count("uses: actions/checkout@") == text.count("persist-credentials: false")


@pytest.mark.parametrize("path", FILES, ids=lambda path: path.name)
def test_every_job_has_a_timeout(path):
    text = path.read_text()
    assert text.count("runs-on:") == text.count("timeout-minutes:")


@pytest.mark.parametrize("path", FILES, ids=lambda path: path.name)
def test_every_workflow_limits_its_token(path):
    assert re.search(r"^permissions:", path.read_text(), re.MULTILINE)
