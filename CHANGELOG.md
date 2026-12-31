# Changelog

All notable changes to cotilla are written down here. The format follows [Keep a Changelog](https://keepachangelog.com/en/1.1.0/), and cotilla uses [Semantic Versioning](https://semver.org/spec/v2.0.0.html). The first release is 0.1.0.

## [Unreleased]

### Fixed

- With `COTILLA_KEYCHAIN=1`, a running MCP server no longer loses its login (status -67701, until a restart) after another cotilla process saves the same login. The cause is [a leak in msal-extensions](https://github.com/AzureAD/microsoft-authentication-extensions-for-python/issues/152), which cotilla now avoids.
- Two processes that save the same login at once wait for each other; macOS refused one of them.
- A Keychain error that is not a refusal no longer says that macOS refused the access.

## [0.2.0] - 2026-12-27

### Added

- `listen`, which waits for new messages in the chats you name and prints each once; `--after <message id>` starts from the message you sent, and the exit status is 3 when nobody answered in time. Also a read-only MCP tool.
- `members`, who is in a chat, by name. Also a read-only MCP tool.
- `export`, which saves a whole conversation as JSON Lines or Markdown.
- `index` and `search --local`, a search index of the chats you name, on your disk, so old messages are found at once. Nothing is stored until you run `index --chat`.
- MCP prompts (`triage`, `summarize`, `waiting_on_me`, `reply`) and resources (`teams://unread`, `teams://mentions`, `teams://waiting`, `teams://calendar`, `teams://chat/{chat}`).
- `rename`, which sets the name of a group or meeting chat; a dry run until `--yes`, and an MCP tool approved like every write.
- The server also asks you before a write when the MCP client speaks the protocol of 2026-07-28. It fell back to the `confirm` token there.

### Changed

- `edit` changes only the text: the quoted message, the inline images, the files and the subject stay, and the dry run names them (`keeps`). They were dropped without a word before.
- `broadcast` sends once to a chat that a group names twice, and says so.
- `leave` and `show-channel` go on when one chat fails and report each one, so you always see what was left or joined.

### Fixed

- The `confirm` token covers every byte of an image or a file, not only its size and its first megabyte.
- `<` in an indented code block or in a code span over two lines arrives as `<`, not as `&lt;`, and an `@[Name]` there stays code and notifies nobody.
- A damaged `aliases.json` or `groups.json` stops with an error that names the file, not with a traceback.

## [0.1.0] - 2026-12-25

### Added

- `COTILLA_KEYCHAIN=1`, which keeps the login (the MSAL token cache with the refresh token) and the skype token in the macOS Keychain instead of in files, through Microsoft's `msal-extensions`. `cotilla login` then removes the plain token file it replaces, and `cotilla logout` deletes the Keychain items and fails when one stays.
- The `cotilla` package on PyPI, with a `cotilla` command and `python -m cotilla`, for Python 3.13, 3.14 and 3.15.
- An MCP server (`cotilla mcp`) that serves the same operations as tools, and a `server.json` entry for the MCP Registry.
- `catchup`, the messages each unread chat got since its read mark, and `mentions`, who @mentioned you.
- `call`, which rings the other person of a one-on-one through Teams web in a browser (Playwright, the optional `call` extra) and plays a WAV file once they answer; `call-login` signs the browser in once. A dry run until `--yes`, and an MCP tool approved like every write.
- `leave`, which leaves a group or meeting chat, or the team of a channel with all its channels (Teams cannot leave one channel); a dry run until `--yes`, like every other write, and an MCP tool.
- `calendar`, your Teams meetings of today, or of `--days` days from `--day`, with their times, organizer, your answer and the Teams join link; a command and a read-only MCP tool.
- `calls`, the Teams calls going on now in the recently active chats (a call start with no end), with `--ended` for the calls that ended in the window, their duration and participants; a command and a read-only MCP tool.
- `get`, one message by its id or its Teams link with the messages around it, and `replies`, one channel thread.
- Real @mentions in `send`, `broadcast` and `edit`: `@[Full Name]` (a member cotilla knows by name) or `@[Label](<object id>)` notifies that person, and the dry run lists who a mention notifies.
- `send --reply-to` (MCP `reply_to`), a reply that quotes one message of a chat, as the Teams client's Reply does.
- `send --file` (MCP `files`), which attaches any file of at most 100 MB to a chat message as the Teams client does: uploaded to your OneDrive's `Microsoft Teams Chat Files` folder through Microsoft Graph, with a view link for your organisation. Over MCP the files must come from `COTILLA_UPLOAD_DIR`, as images do.
- `image`, the inline images of one message: saved as files by the command, and returned as images by the read-only MCP tool, so an agent can look at a screenshot; `--small` takes the preview Teams keeps of each.
- A Teams `link` on every message and search hit, and every `--chat` takes such a link.
- `kind`, `images`, `mentions` and `mentionsMe` on every message, and a placeholder text for images, files, calls and recordings.
- `search --limit` and `--full`, with compact rows, a `snippet`, a `total` and a `truncated` flag; `history --compact`, `--max-chars` and `--deleted`.
- `COTILLA_PROFILE`, to keep several accounts' logins and caches side by side.
- `COTILLA_READONLY=1`, which serves only the MCP tools that read, and `COTILLA_UPLOAD_DIR`, the only folder the MCP server sends images and files from.
- `edit` and `delete`, which change or remove one of your own messages, in a chat or a channel thread; dry runs until `--yes`, like every other write, and MCP tools. Teams marks an edited message as edited, and keeps a deleted one in the history as deleted.
- `COTILLA_EXPERIMENTAL=1`, which turns on the routes nobody has checked against a live account yet: one message by its id, `read --until`, `read --unread` and the activity feed.
- Retries for a throttled or failing chat service request, and a new skype token when the old one is refused.
- `COTILLA_WORKERS`, how many chats `search`, the `mentions` scan, `catchup` and `calls` read at once (8 by default, 1 for one at a time). They are several times faster on many chats, and answer exactly as before; a throttled answer holds every reader until its Retry-After has passed.

### Changed

- A write over MCP is confirmed on the server: through MCP elicitation, which asks the user, when the client supports it, otherwise with the `confirm` token of the dry run, which binds the write to the exact previewed target and content but does not prove that a person saw the preview.
- `open-chat` and `show-channel` are dry runs until `--yes`, like every other write.
- A write names its chat only by id, alias, link or whole title; a part of a title stops with the candidates.
- A one-on-one is named after the other person, never after whoever wrote last.
- `search` returns `{hits, total, truncated, skipped}` and skips a chat it cannot read instead of failing.
- `read` returns `{read, skipped, upTo}` and names the chats it could not mark read.
- `history --limit` counts only the messages it returns, and says when older ones remain.
- `mentions` returns only mentions, also from the activity feed: `--kind` (MCP `kinds`) or `--all` adds replies and reactions, and each row's `kind` is `mention`, `reply` or `reaction`, with the feed's own type in `activity`.

### Fixed

- A failed MCP call returns its reason to the agent, and the command line prints one line instead of a traceback.
- A plain-text message keeps its angle brackets and entities, emoji keep their characters, and half an emoji no longer breaks an answer.
- Markdown sends HTML in the text as text, so `List<String>` arrives as written.
- Time windows compare instants in UTC, so a message near the edge is never lost to a time zone.
- `waiting` recognises your own last message by your account id, not your display name.
- `catchup` shows a Workflows alert as text, as `history` does: a card text, a plain-text body or a body escaped twice that holds HTML is read as HTML, and a list in it keeps one item a line.
- `chats` previews a roster, topic or other control event as a short text such as `[members added]` or `[topic changed]`, never as its XML, and prints no empty sender before it.
- A one-on-one where you wrote last is named after the other person in `chats`, `waiting`, `search`, `mentions` and a `react` dry run once any message of theirs was read, by any command on any run, through a per-login name cache (`names-<profile>.json` in the state folder, owner-only); `--chat` and the MCP `chat` then find it by the person's name, with the same ambiguity rules, so a write to a name two people share still stops with both. When nothing has named them, listing the chats reads the newest 50 messages of up to 10 such one-on-ones, concurrently, to learn the name, a bot's too; only when the other member never wrote is it "1:1 with" the start of their object id, never "1:1 (unknown)" or the raw conversation id. A feed row no longer names the feed ("Activity") as its sender.
- A message's text has no line of only spaces: Windows line ends are read, and at most one blank line separates its paragraphs.
- A card, an image, a file or other media sent as a `URIObject` reads as a short label such as `[card]`, `[image]` or `[file: plan.pdf]` in `chats`, `waiting` and every message, whatever its message type says, never as its XML.
- `chats` and `waiting` preview a Workflows alert card as the start of its text on one line, as `history` and `catchup` read it, instead of an empty preview; a card inside an HTML message no longer adds its "Card - access it on …" fallback text.
- `history`, `get`, `replies` and `catchup` order messages by when they arrived, then by id, oldest first, so a quoted reply no longer comes before the message it answers.
- `--chat` (and the MCP `chat`) finds a channel of your teams that is not among the recent chats by "Team / Channel" or by its name, with the same ambiguity rules, instead of failing with "no chat matches".
- `chats` (and the MCP `chats`) filters before it takes `--limit`: `--unread`, `--kind` and `--query` look through the 500 most recent conversations, and system conversations no longer count towards the limit, here or in `search`, `mentions` and `waiting`.
- Two @mentions written next to each other keep a space between them, so two people's names no longer run together.
- Every time in the output (`created`, `last`, `startedAt`, `endedAt` and the others) is written one way, ISO 8601 in UTC to the millisecond with a Z (`2026-12-01T07:15:24.333Z`), instead of the chat service's mix of three and seven digits of fraction.
- A conversation that the chat list gives twice (it can move to the top while the list is paged) is listed once, and two rows of one conversation are one match, so `--chat` never calls a name ambiguous with itself.
- CSA (sections, the teams list), NSS (channel notifications) and AMS (images) are retried like the chat service: a 429 or 503 waits what Retry-After asks, and a GET is tried again once after another 5xx, so one throttled answer no longer stops `catchup --section`, `section`, `channels` or `send --image`.
- A table in a message keeps one row a line, its cells separated by " | ", instead of running the cells together.

### Security

- The token cache, the skype token, the name cache and the aliases are written owner-only (0600) and replaced atomically, and a failed login keeps the old one.
- The skype token is sent only to the chat service's host, the Teams media store (AMS) and the notification service (NSS).
- An image is checked for its type and size before it is read, and over MCP only from `COTILLA_UPLOAD_DIR`.
- The tool descriptions mark message text as untrusted.
- Releases go to PyPI by trusted publishing, with attestations and no stored token, from a tag the workflow checks against the package, `server.json` and this changelog.

[Unreleased]: https://github.com/1995parham/cotilla/compare/v0.2.0...main
[0.2.0]: https://github.com/1995parham/cotilla/compare/v0.1.0...v0.2.0
[0.1.0]: https://github.com/1995parham/cotilla/releases/tag/v0.1.0
