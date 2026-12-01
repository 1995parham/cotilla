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


FORMS = ["ISSUE_TEMPLATE/bug.yml", "ISSUE_TEMPLATE/feature.yml"]
ELEMENTS = {"markdown", "input", "textarea", "dropdown", "checkboxes"}


@pytest.mark.parametrize("name", FORMS)
def test_issue_forms_have_the_shape_github_reads(name):
    form = load(name)
    assert {"name", "description", "body"} <= set(form)
    assert {element["type"] for element in form["body"]} <= ELEMENTS
    ids = [element["id"] for element in form["body"] if "id" in element]
    assert len(ids) == len(set(ids))
    assert all(element["attributes"].get("label") for element in form["body"] if element["type"] != "markdown")


def test_the_bug_form_asks_for_the_version_the_system_and_the_tenant_mode():
    body = {element.get("id"): element for element in load("ISSUE_TEMPLATE/bug.yml")["body"]}
    assert "cotilla --version" in body["version"]["attributes"]["description"]
    for required in ("version", "os", "python", "tenant", "what", "redacted"):
        assert body[required].get("validations", {}).get("required") or any(
            option.get("required") for option in body[required]["attributes"].get("options", [])
        ), required


def test_the_forms_ask_for_redaction_and_show_only_invented_ids():
    for name in FORMS:
        text = (GITHUB / name).read_text()
        assert "invented" in text
        assert "00000000-0000-4000-8000-000000000001" in text


def test_blank_issues_are_off_and_security_goes_private():
    config = load("ISSUE_TEMPLATE/config.yml")
    assert config["blank_issues_enabled"] is False
    assert any(link["url"].endswith("/security/advisories/new") for link in config["contact_links"])


def test_the_pull_request_template_asks_for_tests_and_invented_ids():
    text = (GITHUB / "pull_request_template.md").read_text()
    for item in ("just check", "invented", "COTILLA_EXPERIMENTAL", "CHANGELOG.md", "Conventional Commits"):
        assert item in text, item


def test_release_notes_group_by_label_and_keep_the_rest():
    categories = load("release.yml")["changelog"]["categories"]
    assert all(category["title"] and category["labels"] for category in categories)
    assert categories[-1]["labels"] == ["*"], "the catch-all comes last, or it swallows the others"
    labels = [label for category in categories for label in category["labels"]]
    assert {"bug", "enhancement", "dependencies"} <= set(labels)
    assert len(labels) == len(set(labels))
