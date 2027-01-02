# cotilla

<p align="center"><img src="https://raw.githubusercontent.com/1995parham/cotilla/main/.github/banner.svg" alt="cotilla: the neighbour who knows everyone's business. Your Microsoft Teams, from a terminal or an AI agent." width="100%"></p>

[![ci](https://img.shields.io/github/actions/workflow/status/1995parham/cotilla/ci.yml?branch=main&style=flat-square&logo=githubactions&logoColor=white&label=ci)](https://github.com/1995parham/cotilla/actions/workflows/ci.yml)
[![zizmor](https://img.shields.io/github/actions/workflow/status/1995parham/cotilla/zizmor.yml?branch=main&style=flat-square&logo=githubactions&logoColor=white&label=zizmor)](https://github.com/1995parham/cotilla/actions/workflows/zizmor.yml)
[![PyPI](https://img.shields.io/pypi/v/cotilla?style=flat-square&logo=pypi&logoColor=white&color=E07A5F)](https://pypi.org/project/cotilla/)
[![Python](https://img.shields.io/python/required-version-toml?tomlFilePath=https%3A%2F%2Fraw.githubusercontent.com%2F1995parham%2Fcotilla%2Fmain%2Fpyproject.toml&style=flat-square&logo=python&logoColor=white)](https://github.com/1995parham/cotilla/blob/main/pyproject.toml)
[![MCP server](https://img.shields.io/badge/MCP-server-7B61E8?style=flat-square&logo=modelcontextprotocol&logoColor=white)](https://github.com/1995parham/cotilla/blob/main/docs/mcp.md)
[![License: MIT](https://img.shields.io/badge/license-MIT-F2CC8F?style=flat-square)](https://github.com/1995parham/cotilla/blob/main/LICENSE)

<!-- mcp-name: io.github.1995parham/cotilla -->

A *cotilla* (Spanish) is the neighbour who knows everyone's business. This one knows yours in Microsoft Teams: who waits for an answer, which alerts fired, and whether a call is going on now. Use it from a terminal, or give it to an AI agent over [MCP](https://modelcontextprotocol.io).

- 📬 **See what needs you.** What is new, who mentioned you, who still waits for an answer, and your meetings of the day.
- 🔎 **Read and search everything.** Chats, channels, threads, screenshots, and the text inside Workflows alert cards.
- ✍️ **Answer as yourself.** Markdown, images, files, real @mentions, quoted replies, reactions, and even a call.
- ✋ **Nothing is sent by accident.** Every write is a dry run until you confirm it.
- 🧹 **Keep Teams tidy.** Sidebar sections, channel notifications, read marks, and the channels you want to leave.

> [!WARNING]
> cotilla is not made, endorsed or supported by Microsoft. It uses the private endpoints of the Teams client and signs in as that client, which can change without notice and may be against your organisation's rules. Use it on your own account only, and read the [Disclaimer](#disclaimer) first.

## What it looks like

<p align="center">
<picture>
  <source media="(prefers-color-scheme: light)" srcset="https://raw.githubusercontent.com/1995parham/cotilla/main/.github/demo-light.svg">
  <img alt="An agent lists who waits for an answer, shows a dry run of the reply to Ada, and sends it after the user says yes." src="https://raw.githubusercontent.com/1995parham/cotilla/main/.github/demo-dark.svg" width="100%">
</picture>
</p>

The picture is an example with made-up names.

## Quick start

You need Python 3.13 or later, and [uv](https://docs.astral.sh/uv/) or pipx.

**1. Install it.**

```bash
uv tool install cotilla   # or: pipx install cotilla
```

**2. Sign in once.** It shows a code to type at microsoft.com/devicelogin. Every later command uses this login until `cotilla logout`.

```bash
cotilla login
```

**3. Look around.**

```bash
cotilla catchup                                   # what is new in each unread chat
cotilla waiting --days 3                          # who wrote last and may wait for you
cotilla calendar                                  # your Teams meetings today
cotilla history --chat "Platform Alerts" --since 2026-11-01
cotilla search --query "invoice" --days 30
cotilla send --chat "Team" --text "**hello**"     # dry run; add --yes to send
```

**4. Give it to your agent.** This is the command for Claude Code; [the MCP page](https://github.com/1995parham/cotilla/blob/main/docs/mcp.md#connect-a-client) has Claude Desktop, Cursor and VS Code.

```bash
claude mcp add cotilla -- cotilla mcp
claude mcp add cotilla-readonly -e COTILLA_READONLY=1 -- cotilla mcp   # an agent that only reads
```

`uvx cotilla` runs it once without installing it, and `uv tool upgrade cotilla` gets the newest release.

## The tools

The MCP server offers 31 tools. Each one is also a command of the same name, with `-` in place of `_`.

| | Tools | What they change |
| --- | --- | --- |
| 📬 **What needs you** | `catchup`, `mentions`, `waiting`, `calls`, `calendar` | nothing |
| 📖 **Read** | `chats`, `history`, `replies`, `get`, `image`, `search`, `listen`, `members`, `sections`, `channels`, `groups`, `whoami` | nothing |
| ✍️ **Write as you** | `send`, `broadcast`, `react`, `edit`, `delete`, `open_chat`, `picture`, `rename`, `show_channel`, `leave`, `call` | what other people see, so each is a dry run until approved |
| 🧹 **Your own settings** | `read`, `section`, `notify` | your read marks, sidebar and notifications only |

Only you can run `export`, which saves a whole conversation, and `index`, which keeps the chats you name on your disk so that `search --local` finds old messages at once. `call` needs one more package: `uv tool install 'cotilla[call]'`.

## Learn more

| Page | What is in it |
| --- | --- |
| [Using cotilla](https://github.com/1995parham/cotilla/blob/main/docs/usage.md) | every command in detail: finding the right chat, search, triage, sending, broadcasts, calls |
| [The MCP server](https://github.com/1995parham/cotilla/blob/main/docs/mcp.md) | clients, prompts and resources |
| [Safety model](https://github.com/1995parham/cotilla/blob/main/docs/safety.md) | what an agent can and cannot do as you |
| [Configuration](https://github.com/1995parham/cotilla/blob/main/docs/configuration.md) | settings, several accounts, and the macOS Keychain |
| [How it is built](https://github.com/1995parham/cotilla/blob/main/docs/development.md) | the modules, the tests, CI and releases |

## Safety model

An agent that reads other people's messages can be told by one of them to write somewhere. So every write is previewed first and goes out only as it was previewed, a write needs the exact name of its chat, and the server asks you itself when your MCP client can show a question. `COTILLA_READONLY=1` takes every write away from an agent.

None of this makes an agent's judgement safe: read each preview before you accept it. [The safety page](https://github.com/1995parham/cotilla/blob/main/docs/safety.md) has the details and the limits.

## How it reaches Teams

<details>
<summary><b>Why cotilla does not use Microsoft Graph for chats</b></summary>

Microsoft Graph refuses the token of the Teams desktop client, and many tenants let only that client through device-code login. So cotilla speaks what the Teams client itself speaks: the chat service for conversations, the chat aggregator (CSA) for sections and the teams list, and the notification settings service (NSS) for channels, and the media store (AMS) for inline images and group pictures. A file in a chat is the exception: Teams keeps it in the sender's OneDrive, so `send --file` puts it there through Microsoft Graph, which takes the Teams client's token for OneDrive. No route of these places a call, so `call` drives Teams web in a browser instead (see [Calling](https://github.com/1995parham/cotilla/blob/main/docs/usage.md#calling)).

</details>

## Disclaimer

cotilla is an independent project. It is not affiliated with, endorsed by or supported by Microsoft. Microsoft and Microsoft Teams are trademarks of the Microsoft group of companies, and cotilla uses the names only to say what it works with.

cotilla does not use a published API. It calls the private endpoints of the Teams client (the chat service, the chat aggregator, the notification settings service, the calendar of the middle tier and the media store), which Microsoft can change or close at any time without notice, and then a command stops working until cotilla catches up. The routes under [Experimental routes](https://github.com/1995parham/cotilla/blob/main/docs/usage.md#experimental-routes) have not even been checked against a live account.

cotilla presents itself as the Teams client, plainly and on purpose:

- It signs in with the public client id of the Microsoft Teams desktop app (`1fec8e78-bce4-4aaf-ab1b-5451cc387264`), because Microsoft Graph refuses that client's token and many tenants let only that client through. Your organisation's administrators see these sign-ins as Microsoft Teams in their sign-in logs, and a Conditional Access policy can block them.
- It sends the User-Agent of the Teams desktop app to the media store, which refuses requests without a Teams platform id in that header.

Using cotilla may breach your employer's acceptable-use or security policies, or Microsoft's terms of use. Use it only on your own account, with your organisation's consent where its rules ask for it, and never to read or act on an account that is not yours. You alone are responsible for what you send with it and for how you use it.

cotilla comes with no warranty of any kind, as the [MIT License](https://github.com/1995parham/cotilla/blob/main/LICENSE) says. A bug, a change on Microsoft's side or an agent's mistake can send a message you did not mean, mark a chat read or lose your login.

## Development

```bash
just sync     # install the package and the dev group from uv.lock
just check    # what CI runs: ruff, the format check, ty, and the tests with coverage
just fix      # mend what ruff can mend, then format
just test -k broadcast   # the tests alone; arguments go to pytest
just hooks    # install the pre-commit hooks (once per clone)
just release-check v0.1.0   # check a tag before it is pushed
```

Bug reports and pull requests are welcome: [CONTRIBUTING.md](https://github.com/1995parham/cotilla/blob/main/CONTRIBUTING.md) says how, everyone follows the [code of conduct](https://github.com/1995parham/cotilla/blob/main/CODE_OF_CONDUCT.md), and a security problem goes through [SECURITY.md](https://github.com/1995parham/cotilla/blob/main/SECURITY.md). Changes are listed in [CHANGELOG.md](https://github.com/1995parham/cotilla/blob/main/CHANGELOG.md).

## License

[MIT](https://github.com/1995parham/cotilla/blob/main/LICENSE)
