"""Check that a release tag, the package version, server.json and the changelog agree.

The release workflow runs this before it builds anything, and `just release-check v0.1.0`
runs it before a tag is pushed:

    python .github/scripts/release.py v0.1.0
    python .github/scripts/release.py v0.1.0 --notes notes.md

The tag must be `v` and the version in `pyproject.toml`. Both versions in `server.json` (the
server's and its PyPI package's) must be that version too, and CHANGELOG.md must have a
`## [<version>]` section. `--notes` writes that section's body to a file, for the notes of
the GitHub release. Any disagreement exits with one line per problem.
"""

import argparse
import json
import re
import sys
import tomllib
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]


def versions(root: Path = ROOT) -> dict[str, str]:
    """Every version the release must agree on, keyed by where it is written."""
    found = {"pyproject.toml": tomllib.loads((root / "pyproject.toml").read_text())["project"]["version"]}
    server = json.loads((root / "server.json").read_text())
    found["server.json version"] = server["version"]
    for package in server.get("packages", []):
        found[f"server.json package {package['identifier']}"] = package["version"]
    return found


def changelog(version: str, root: Path = ROOT) -> str | None:
    """The body of the `## [<version>]` section of CHANGELOG.md, or None when there is none."""
    text = (root / "CHANGELOG.md").read_text()
    heading = re.compile(rf"^## \[{re.escape(version)}\][^\n]*\n", re.MULTILINE)
    start = heading.search(text)
    if start is None:
        return None
    end = re.compile(r"^(?:## |\[[^\]]+\]: )", re.MULTILINE).search(text, start.end())
    return text[start.end() : end.start() if end else len(text)].strip()


def problems(tag: str, root: Path = ROOT) -> list[str]:
    """What keeps `tag` from being released, empty when everything agrees."""
    if not re.fullmatch(r"v\d+\.\d+\.\d+(?:(?:a|b|rc)\d+)?", tag):
        return [f"the tag {tag} is not v and a version such as v0.1.0 or v0.2.0rc1"]
    version = tag.removeprefix("v")
    found = [
        f"{where} says {value}, the tag says {version}" for where, value in versions(root).items() if value != version
    ]
    if not changelog(version, root):
        found.append(f"CHANGELOG.md has no section for {version}")
    return found


def main(argv: list[str] | None = None, root: Path = ROOT) -> None:
    parser = argparse.ArgumentParser(description="Check that a release tag can be released.")
    parser.add_argument("tag", help="the release tag, such as v0.1.0")
    parser.add_argument("--notes", type=Path, help="write the changelog section of the version to this file")
    args = parser.parse_args(argv)
    found = problems(args.tag, root)
    if found:
        sys.exit("\n".join(found))
    version = args.tag.removeprefix("v")
    if args.notes:
        args.notes.write_text(f"{changelog(version, root)}\n")
    sys.stdout.write(f"{args.tag}: pyproject.toml, server.json and CHANGELOG.md agree on {version}\n")


if __name__ == "__main__":
    main()
