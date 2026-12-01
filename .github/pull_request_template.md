## What and why

<!-- What this changes, and the problem it solves. Link the issue: "Fixes #123". -->

## How it was tested

<!-- The tests you added or changed. If you ran a route against a live account, say which and on what kind of chat; never paste real ids, names or message text. -->

## Checklist

- [ ] `just check` passes (ruff, the format check, ty, and the tests with coverage).
- [ ] Every fix and feature has a test, and no test touches the network or the real home folder.
- [ ] Examples, fixtures and docs use only invented names and ids (`00000000-0000-4000-8000-0000000000NN`).
- [ ] A new write is a dry run first and needs the user's approval over MCP (elicitation or the `confirm` token).
- [ ] A route nobody has checked against a live account is behind `COTILLA_EXPERIMENTAL`.
- [ ] The README and the docstrings say what changed, and the "Unreleased" section of `CHANGELOG.md` has a line for a change users notice.
- [ ] The commits follow Conventional Commits.
