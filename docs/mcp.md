# The MCP server

```bash
cotilla mcp
```

serves thirty-one tools over stdio: `whoami`, `chats`, `catchup`, `mentions`, `calls`, `calendar`, `waiting`, `history`, `replies`, `get`, `image`, `search`, `members`, `listen`, `sections`, `channels`, `groups`, `send`, `broadcast`, `react`, `edit`, `delete`, `open_chat`, `picture`, `rename`, `read`, `section`, `notify`, `show_channel`, `leave` and `call`. Its instructions tell the agent to start with `catchup` or `mentions`.

## The tools

Each tool does what the command of the same name does (`open_chat` is `open-chat`, `show_channel` is `show-channel`).

| Kind | Tools | What they change |
| --- | --- | --- |
| Read | `whoami`, `chats`, `catchup`, `mentions`, `calls`, `calendar`, `waiting`, `history`, `replies`, `get`, `image`, `search`, `members`, `listen`, `sections`, `channels`, `groups` | nothing; the only tools with `COTILLA_READONLY=1` |
| Write as you | `send`, `broadcast`, `react`, `edit`, `delete`, `open_chat`, `picture`, `rename`, `show_channel`, `leave`, `call` | what other people see (`call` rings their phone): each is a dry run until approved ([Safety model](safety.md)) |
| Your own settings | `read`, `section`, `notify` | your read marks, sidebar and notifications only |

A failed call returns its reason to the agent as a tool error: the candidates of an ambiguous chat title, "not logged in" or what MSAL refused, an HTTP status, or the host that did not answer. The command line prints the same reason as one `cotilla: …` line and exits non-zero, never a traceback.

## Prompts and resources

The server also offers prompts, which many clients show as commands: `triage` (what is new and the mentions, sorted by what needs you), `summarize` (a chat over a period), `waiting_on_me` and `reply` (a reply prepared for your approval; not with `COTILLA_READONLY`). Its resources are `teams://unread`, `teams://mentions`, `teams://waiting`, `teams://calendar` and `teams://chat/{chat}`.

`export` and `index` are not tools: they write to your disk, so only you run them. `search` with `local` reads the index.

## Connect a client

The server cannot show a device code, so [install](../README.md#quick-start) cotilla and sign in once in a terminal first, with `cotilla login` (and the same `COTILLA_PROFILE` or `COTILLA_TOKEN` the server will have). Every client below then starts the server with `cotilla mcp`.

Claude Code:

```bash
claude mcp add cotilla -- cotilla mcp
claude mcp add cotilla-readonly -e COTILLA_READONLY=1 -- cotilla mcp   # an agent that only reads
```

Claude Desktop (`claude_desktop_config.json`), Cursor (`.cursor/mcp.json`) and most other clients take an `mcpServers` map:

```json
{
  "mcpServers": {
    "cotilla": {
      "command": "cotilla",
      "args": ["mcp"],
      "env": { "COTILLA_PROFILE": "work", "COTILLA_READONLY": "1" }
    }
  }
}
```

VS Code (`.vscode/mcp.json`) calls the map `servers` and names the transport:

```json
{
  "servers": {
    "cotilla": {
      "type": "stdio",
      "command": "cotilla",
      "args": ["mcp"]
    }
  }
}
```

A client that does not find `cotilla` on its `PATH` (Claude Desktop starts with a short one) takes the full path that `which cotilla` prints as `command`. Leave out `env` to use the defaults; [Configuration](configuration.md) lists every setting. For the [MCP Registry](https://registry.modelcontextprotocol.io), `server.json` describes cotilla as `io.github.1995parham/cotilla`.
