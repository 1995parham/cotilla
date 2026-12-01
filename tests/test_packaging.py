"""The package metadata: the entry point, the one version source and `python -m cotilla`."""

import subprocess
import sys
import tomllib
from importlib.metadata import version
from pathlib import Path

import cotilla

ROOT = Path(__file__).resolve().parent.parent
PYPROJECT = tomllib.loads((ROOT / "pyproject.toml").read_text())


def test_entry_point_declared():
    assert PYPROJECT["project"]["scripts"] == {"cotilla": "cotilla:main"}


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
