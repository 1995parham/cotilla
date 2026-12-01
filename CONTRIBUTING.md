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

## Style

ruff formats the code and checks a wide rule set, and ty checks the types with warnings as errors; `pyproject.toml` lists both. Docstrings and comments say why, not what. Markdown is one paragraph per line, never wrapped, and every code fence names its language.
