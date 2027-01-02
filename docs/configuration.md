# Configuration

Configuration comes from the environment only, and nothing personal lives in the code:

| Variable | What | Default |
| --- | --- | --- |
| `COTILLA_PROFILE` | a name for one account's login and caches, to run several side by side | none |
| `COTILLA_TOKEN` | the MSAL token cache: a refresh token for the whole account | `~/.config/cotilla/token.json`, or `token-<profile>.json` with a profile |
| `COTILLA_KEYCHAIN` | `1` keeps the MSAL token cache and the skype token in the macOS Keychain instead of in files (see [below](#the-macos-keychain)); the path in `COTILLA_TOKEN` then only names the login | off |
| `COTILLA_ALIASES` | short names for conversations | `~/.config/cotilla/aliases.json` |
| `COTILLA_GROUPS` | named lists of chats for `broadcast` | `~/.config/cotilla/groups.json` |
| `COTILLA_TENANT` | the tenant to sign in to | `organizations` |
| `COTILLA_READONLY` | `1` serves only the MCP tools that read | off |
| `COTILLA_UPLOAD_DIR` | the only folder the MCP server sends images, files and call audio from | none: no images or files over MCP, call audio from anywhere |
| `COTILLA_BROWSER` | the browser `call` drives: a Playwright channel such as `chrome`, `msedge` or `chromium` | `chrome` |
| `COTILLA_EXPERIMENTAL` | `1` turns on the [experimental routes](usage.md#experimental-routes) | off |
| `COTILLA_WORKERS` | how many chats `search`, `mentions`, `catchup`, `calls` and the naming of one-on-ones read at once; `1` reads them one at a time | `8` |

Without `COTILLA_KEYCHAIN`, the short-lived skype token is kept in `~/.local/state/cotilla/`, in a file of its own for each login: `skype-<profile>.json` with a profile, otherwise `skype-<hash>.json` named by a hash of the token cache's path. Two MCP servers signed in to different accounts, for example `COTILLA_PROFILE=work` and `COTILLA_PROFILE=home`, therefore never overwrite each other's token. Beside it, `names-<profile>.json` (or `names-<hash>.json`) is a small name cache: the display name of each person whose message cotilla has read, keyed by their account id (MRI), filled by `history`, `get`, `search`, `catchup`, `mentions`, `calls` (also from the participants a call lists), the last message of each chat in `chats` and `waiting`, and the message a `react` dry run fetches. cotilla uses it only to name one-on-ones, needs no extra request to fill it, starts it again when it cannot be read, and never fails a command because it cannot be written; `cotilla logout` removes it. The browser profile of `call` is there too, `browser-<profile>` (or `browser-<hash>`): it holds the Teams web sign-in, so keep it as private as the token cache; `cotilla call-login` signs it in again. Aliases and groups are shared by every profile unless `COTILLA_ALIASES` and `COTILLA_GROUPS` say otherwise. `cotilla logout` removes the current login's caches and the single `skype.json` that older versions kept.

The token cache, the skype token, the name cache and the aliases are written owner-only (0600, in a 0700 folder when cotilla creates it) and replaced atomically, so a crash or a parallel call never leaves a half-written file, and the threads of one MCP server take turns to refresh them. `cotilla login` keeps the current login until the new one has succeeded, so a code that expires or a sign-in that fails leaves you logged in as before. A skype token cache that cannot be read is fetched again, and a token cache that cannot be read asks for `cotilla login`. `.gitignore` blocks `token.json`, `token-*.json`, `*.token.json`, `aliases.json`, `groups.json`, `skype.json`, `skype-*.json` and `names-*.json`, so none of them can be committed by accident. Keep the token cache in a private store.

## The macOS Keychain

A token file is plain text: its mode keeps other users out, but a backup, a synced folder or any program that runs as you can read it. On macOS, `COTILLA_KEYCHAIN=1` keeps both tokens in your login keychain instead, encrypted at rest, as the service `cotilla` with the accounts `token-<profile>` and `skype-<profile>` (or `-<hash>` without a profile). It is refused on other systems.

Run `cotilla login` once after you turn it on. The new login goes to the Keychain, and the plain token file at `COTILLA_TOKEN`, if there is one, is deleted. Copies elsewhere (a backup, a Git history) still work until you revoke the account's sessions at Microsoft. `cotilla logout` with the same settings deletes both items, and fails when one could not be deleted; like every logout, it does not revoke the tokens at Microsoft.

The Keychain trusts the program that made the item, and for cotilla that program is the Python interpreter, not cotilla. Another script that the same interpreter runs can therefore read the tokens with no prompt, while another program makes macOS ask you. After Python is upgraded, macOS can ask again. The name cache and the browser profile of `call` stay files.
