"""The package metadata: the entry point, the one version source and `python -m cotilla`."""

import json
import subprocess
import sys
import tomllib
from importlib.metadata import version
from pathlib import Path

import pytest

import cotilla

ROOT = Path(__file__).resolve().parent.parent
PYPROJECT = tomllib.loads((ROOT / "pyproject.toml").read_text())


def test_entry_point_declared():
    assert PYPROJECT["project"]["scripts"] == {"cotilla": "cotilla.cli:main"}


def test_version_has_one_source():
    assert cotilla.__version__ == version("cotilla") == PYPROJECT["project"]["version"]


def test_python_m_cotilla():
    out = subprocess.run([sys.executable, "-m", "cotilla", "--version"], capture_output=True, text=True, check=True)
    assert out.stdout.strip() == f"cotilla {cotilla.__version__}"


def test_python_floor_is_312():
    assert PYPROJECT["project"]["requires-python"] == ">=3.12"
    assert PYPROJECT["tool"]["ruff"]["target-version"] == "py312"
    assert PYPROJECT["tool"]["ty"]["environment"]["python-version"] == "3.12"


def test_sdist_ships_the_tests():
    assert "tests/**" in PYPROJECT["tool"]["uv"]["build-backend"]["source-include"]


def test_classifiers_list_every_supported_python():
    classifiers = PYPROJECT["project"]["classifiers"]
    pythons = {c.rsplit(" :: ", 1)[1] for c in classifiers if c.startswith("Programming Language :: Python :: 3.")}
    assert pythons == {"3.12", "3.13", "3.14"}
    assert not [c for c in classifiers if c.startswith("License ::")], "PEP 639: the license field says it"


def test_project_urls():
    assert set(PYPROJECT["project"]["urls"]) == {"Homepage", "Repository", "Issues", "Changelog"}


def test_server_json_versions_match():
    path = ROOT / "server.json"
    if not path.exists():
        pytest.skip("server.json comes with the MCP Registry entry")
    server = json.loads(path.read_text())
    assert server["version"] == cotilla.__version__
    assert [p["version"] for p in server["packages"]] == [cotilla.__version__]


def test_pytest_is_strict():
    options = PYPROJECT["tool"]["pytest"]["ini_options"]
    assert options["strict"] is True
    assert options["filterwarnings"] == ["error"]


def test_coverage_measures_branches_and_has_a_floor():
    coverage = PYPROJECT["tool"]["coverage"]
    assert coverage["run"] == {"source": ["cotilla"], "branch": True}
    assert coverage["report"]["fail_under"] >= 60
