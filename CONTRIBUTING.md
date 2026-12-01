# Contributing to cotilla

Thank you for helping. Bug reports, fixes, tests and documentation are all welcome. Everyone who takes part follows the [code of conduct](CODE_OF_CONDUCT.md), and a security problem goes through [SECURITY.md](SECURITY.md), never a public issue.

## Before you start

Open an issue before a large change or a new command, so we can agree on its shape first; a small fix can go straight to a pull request. cotilla talks to the private endpoints of the Teams client, so a new route needs a word on how you checked it. A route nobody has run against a live account goes behind `COTILLA_EXPERIMENTAL=1` (see the README's "Experimental routes"), and leaves it once someone has checked it on a chat of their own.

## Set up

You need [uv](https://docs.astral.sh/uv/) and [just](https://just.systems/). Then:

```bash
git clone https://github.com/1995parham/cotilla
cd cotilla
just sync     # the package and the dev tools, from uv.lock
just hooks    # the pre-commit hooks: ruff, the lock, large files, private keys, gitleaks
just check    # what CI runs: ruff, the format check, ty, and the tests with coverage
```

`just` lists every recipe, and each is a short `uv run` line, so the same commands work without `just`. `just fix` mends what ruff can mend and formats the code.

## Tests

Every fix and every feature comes with a test, and `just check` passes before you push. The suite fails below the coverage floor in `pyproject.toml`.

- **No network.** Every test runs in a temporary home folder, and any HTTP request a test did not register with `responses` fails. Fake the service instead: `tests/conftest.py` has a `teams` fixture (a real session on a cached token) and `RecordingTeams` (a fake that records every write).
- **No real data.** Use invented names (Acme, alerts-prod) and the invented ids `00000000-0000-4000-8000-0000000000NN`. A gitleaks rule in `.gitleaks.toml` fails on any other UUID, in CI and in the pre-commit hook, because a real user, tenant or chat id is a UUID. A fixture taken from a real answer is anonymised before it is committed.
- **Never call Teams from a test**, and never run a test against your own token cache.

## Never commit

Your token cache (`token.json`, `token-*.json`, `*.token.json`), the skype token (`skype.json`, `skype-*.json`), your aliases (`aliases.json`) or your groups (`groups.json`). `.gitignore` blocks these names, and gitleaks blocks most secrets, but neither is a reason to keep them in the clone. Keep them where `COTILLA_TOKEN`, `COTILLA_ALIASES` and `COTILLA_GROUPS` point.

## Commits and pull requests

Write [Conventional Commits](https://www.conventionalcommits.org/): `feat:`, `fix:`, `docs:`, `test:`, `refactor:`, `build:`, `ci:` or `chore:`, then what the change does. Keep each commit to one logical change that leaves the tree green. A pull request says what it changes and why, and how you tested it; the template asks for each.

Add a line to the "Unreleased" section of [CHANGELOG.md](CHANGELOG.md) for a change a user would notice.

## Releasing

A maintainer releases from `main`, once CI is green on it:

1. Set the new version in `pyproject.toml` and both `version` fields of `server.json`, and run `uv lock`.
2. In CHANGELOG.md, rename "Unreleased" to `## [X.Y.Z] - YYYY-MM-DD`, start an empty "Unreleased" above it, and update the links at the end.
3. Run `just release-check vX.Y.Z`, which fails unless the tag, `pyproject.toml`, `server.json` and the changelog agree, then commit and push.
4. Tag the commit and push the tag: `git tag -a vX.Y.Z -m vX.Y.Z && git push origin vX.Y.Z`. A tag such as `v0.2.0rc1` makes a pre-release.

After the first release is on PyPI, point the README at it: install with `uv tool install cotilla` (or `uvx cotilla`), and add the PyPI version badge (`https://img.shields.io/pypi/v/cotilla`), which says "not found" until then.

The tag starts `.github/workflows/release.yml`. Its `build` job runs the same check, builds the sdist and the wheel, and runs the wheel. The `pypi` job publishes them through PyPI's trusted publishing, with attestations and no stored token, in the `pypi` environment. Then the `github-release` job makes the GitHub release, with the changelog section as its notes and the distributions attached, and the `mcp-registry` job publishes `server.json` to the MCP Registry, logged in with the workflow's GitHub OIDC token. The registry checks that the package on PyPI carries the `mcp-name` marker of the README, so it runs only after PyPI. `mcp-publisher` is pinned to a release and the SHA-256 of its archive; to upgrade it, change `MCP_PUBLISHER_VERSION` and `MCP_PUBLISHER_SHA256` together, from that release's checksums file.

Once, before the first release, the owner sets up both sides of trusted publishing: the GitHub environment `pypi` (with required reviewers if a release should wait for an approval), and on PyPI a pending trusted publisher for the project `cotilla` with owner `1995parham`, repository `cotilla`, workflow `release.yml` and environment `pypi`. A first trial can go to TestPyPI through a second environment, `testpypi`, and a trusted publisher there.

## Style

ruff formats the code and checks a wide rule set, and ty checks the types with warnings as errors; `pyproject.toml` lists both. Docstrings and comments say why, not what. Markdown is one paragraph per line, never wrapped, and every code fence names its language.
