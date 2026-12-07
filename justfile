# The developer commands. `just` lists them.

[private]
default:
    @just --list

# Install the package, the call extra and the dev group from the lock.
sync:
    uv sync --locked --extra call

# Format the code.
fmt:
    uv run ruff format .

# Mend what ruff can mend, then format.
fix:
    uv run ruff check --fix .
    uv run ruff format .

# Lint, check the formatting and check the types.
lint:
    uv run ruff check .
    uv run ruff format --check .
    uv run ty check .

# Run the tests; extra arguments go to pytest (`just test tests/test_cli.py -x`).
test *args:
    uv run pytest {{ args }}

# Run the whole suite with branch coverage and its floor.
cov:
    uv run pytest --cov

# Everything CI checks: lint, formatting, types and the tests with coverage.
check: lint cov

# Build the sdist and the wheel into dist/.
build:
    uv build

# Check that a tag can be released: it, pyproject.toml, server.json and CHANGELOG.md agree (`just release-check v0.1.0`).
release-check tag:
    uv run --no-project python .github/scripts/release.py {{ quote(tag) }}

# Serve the MCP tools over stdio from this checkout.
mcp:
    uv run cotilla mcp

# Install the pre-commit hooks of .pre-commit-config.yaml into this clone (once per clone).
hooks:
    uvx pre-commit install
