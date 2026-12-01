"""The MCP Registry entry, server.json: valid, in step with the package and with the settings.

`fixtures/server.schema.json` is the registry's 2025-12-11 schema with its `example` and
`examples` keys removed: they do not take part in validation, and one of them is a UUID that
the gitleaks rule refuses. A newer schema means a new copy and a new `$schema` in server.json.
"""

import json
import re
import tomllib
from pathlib import Path

from jsonschema import Draft7Validator

import cotilla

ROOT = Path(__file__).resolve().parent.parent
SERVER = json.loads((ROOT / "server.json").read_text())
SCHEMA = json.loads((Path(__file__).parent / "fixtures" / "server.schema.json").read_text())
PYPROJECT = tomllib.loads((ROOT / "pyproject.toml").read_text())
SCHEMA_URL = "https://static.modelcontextprotocol.io/schemas/2025-12-11/server.schema.json"


def test_server_json_is_valid():
    validator = Draft7Validator(SCHEMA, format_checker=Draft7Validator.FORMAT_CHECKER)
    errors = [f"{'/'.join(map(str, e.absolute_path))}: {e.message}" for e in validator.iter_errors(SERVER)]
    assert errors == []


def test_server_json_names_the_schema_it_is_checked_against():
    assert SERVER["$schema"] == SCHEMA_URL


def test_server_json_versions_match():
    assert SERVER["version"] == cotilla.__version__
    assert [p["version"] for p in SERVER["packages"]] == [cotilla.__version__]


def test_server_json_runs_the_pypi_package_with_uvx():
    (package,) = SERVER["packages"]
    assert package["registryType"] == "pypi"
    assert package["registryBaseUrl"] == "https://pypi.org"
    assert package["identifier"] == PYPROJECT["project"]["name"]
    assert package["runtimeHint"] == "uvx"
    assert package["transport"] == {"type": "stdio"}
    assert package["packageArguments"] == [{"type": "positional", "value": "mcp"}]


def test_server_json_lists_every_setting_the_code_reads():
    read = set()
    for path in (ROOT / "src" / "cotilla").rglob("*.py"):
        read |= set(re.findall(r"COTILLA_[A-Z_]+", path.read_text()))
    (package,) = SERVER["packages"]
    assert {v["name"] for v in package["environmentVariables"]} == read


def test_server_json_marks_no_setting_required():
    (package,) = SERVER["packages"]
    assert not [v["name"] for v in package["environmentVariables"] if v.get("isRequired")]


def test_server_json_repository_is_the_project():
    assert SERVER["repository"]["url"] == PYPROJECT["project"]["urls"]["Repository"]


def test_readme_has_mcp_name():
    """The registry proves the PyPI package is ours by this marker in its description, the README."""
    readme = (ROOT / PYPROJECT["project"]["readme"]).read_text()
    assert re.findall(r"<!-- mcp-name: (\S+) -->", readme) == [SERVER["name"]]
