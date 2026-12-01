"""The release check: a tag is released only when it, the package, server.json and the changelog agree."""

import importlib.util
import json
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
SCRIPT = ROOT / ".github" / "scripts" / "release.py"

if not SCRIPT.is_file():
    pytest.skip("the release script is not shipped in the sdist", allow_module_level=True)

spec = importlib.util.spec_from_file_location("release", SCRIPT)
assert spec
assert spec.loader
release = importlib.util.module_from_spec(spec)
spec.loader.exec_module(release)

CHANGELOG = """# Changelog

## [Unreleased]

### Fixed

- Something after the release.

## [0.2.0] - 2027-01-10

### Added

- A new tool.

## [0.1.0] - 2026-12-20

### Added

- The first release.

[Unreleased]: https://github.com/1995parham/cotilla/compare/v0.2.0...HEAD
[0.2.0]: https://github.com/1995parham/cotilla/compare/v0.1.0...v0.2.0
"""


def project(root: Path, version="0.2.0", server="0.2.0", package="0.2.0", changelog=CHANGELOG) -> Path:
    (root / "pyproject.toml").write_text(f'[project]\nname = "cotilla"\nversion = "{version}"\n')
    entry = {"version": server, "packages": [{"identifier": "cotilla", "version": package}]}
    (root / "server.json").write_text(json.dumps(entry))
    (root / "CHANGELOG.md").write_text(changelog)
    return root


def test_a_tag_that_agrees_has_no_problems(tmp_path):
    assert release.problems("v0.2.0", project(tmp_path)) == []


def test_the_tag_must_match_the_package_version(tmp_path):
    root = project(tmp_path, version="0.2.1", server="0.2.1", package="0.2.1")
    assert release.problems("v0.2.0", root) == [
        "pyproject.toml says 0.2.1, the tag says 0.2.0",
        "server.json version says 0.2.1, the tag says 0.2.0",
        "server.json package cotilla says 0.2.1, the tag says 0.2.0",
    ]


@pytest.mark.parametrize(
    ("server", "package", "where"),
    [("0.1.0", "0.2.0", "server.json version"), ("0.2.0", "0.1.0", "server.json package cotilla")],
)
def test_both_versions_in_server_json_must_match(tmp_path, server, package, where):
    root = project(tmp_path, server=server, package=package)
    assert release.problems("v0.2.0", root) == [f"{where} says 0.1.0, the tag says 0.2.0"]


def test_the_changelog_must_have_a_section_for_the_version(tmp_path):
    root = project(tmp_path, version="0.3.0", server="0.3.0", package="0.3.0")
    assert release.problems("v0.3.0", root) == ["CHANGELOG.md has no section for 0.3.0"]


def test_an_empty_changelog_section_is_not_enough(tmp_path):
    root = project(tmp_path, changelog="# Changelog\n\n## [0.2.0] - 2027-01-10\n\n## [0.1.0]\n\n- First.\n")
    assert release.problems("v0.2.0", root) == ["CHANGELOG.md has no section for 0.2.0"]


@pytest.mark.parametrize("tag", ["0.2.0", "v0.2", "release-0.2.0", "v0.2.0-dirty", "v0.2.0\n"])
def test_a_tag_that_is_not_a_version_is_refused(tmp_path, tag):
    (problem,) = release.problems(tag, project(tmp_path))
    assert problem.startswith(f"the tag {tag} is not v and a version")


def test_a_pre_release_tag_is_a_version(tmp_path):
    root = project(tmp_path, version="0.3.0rc1", server="0.3.0rc1", package="0.3.0rc1")
    (root / "CHANGELOG.md").write_text("## [0.3.0rc1] - 2027-02-01\n\n- A candidate.\n")
    assert release.problems("v0.3.0rc1", root) == []


def test_the_notes_are_the_body_of_the_section(tmp_path):
    root = project(tmp_path)
    assert release.changelog("0.2.0", root) == "### Added\n\n- A new tool."
    assert release.changelog("0.1.0", root) == "### Added\n\n- The first release."
    assert release.changelog("0.0.1", root) is None


def test_the_version_is_matched_exactly(tmp_path):
    root = project(tmp_path, changelog="## [0.2.0.1]\n\n- Not this one.\n\n## [0.2.0]\n\n- This one.\n")
    assert release.changelog("0.2.0", root) == "- This one."


def test_main_writes_the_notes(tmp_path, capsys):
    root = project(tmp_path)
    notes = tmp_path / "notes.md"
    release.main(["v0.2.0", "--notes", str(notes)], root)
    assert notes.read_text() == "### Added\n\n- A new tool.\n"
    assert "agree on 0.2.0" in capsys.readouterr().out


def test_main_exits_with_every_problem(tmp_path):
    root = project(tmp_path, server="0.1.0")
    notes = tmp_path / "notes.md"
    with pytest.raises(SystemExit) as exit_:
        release.main(["v0.3.0", "--notes", str(notes)], root)
    assert str(exit_.value).splitlines() == [
        "pyproject.toml says 0.2.0, the tag says 0.3.0",
        "server.json version says 0.1.0, the tag says 0.3.0",
        "server.json package cotilla says 0.2.0, the tag says 0.3.0",
        "CHANGELOG.md has no section for 0.3.0",
    ]
    assert not notes.exists()


def test_the_repository_agrees_with_itself():
    """Whatever the next tag is, the package and server.json already carry one version."""
    assert len(set(release.versions().values())) == 1
