# cotilla

<p align="center"><img src="https://raw.githubusercontent.com/1995parham/cotilla/main/.github/banner.svg" alt="cotilla: the neighbour who knows everyone's business. Your Microsoft Teams, from a terminal or an AI agent." width="100%"></p>

[![CI](https://github.com/1995parham/cotilla/actions/workflows/ci.yml/badge.svg)](https://github.com/1995parham/cotilla/actions/workflows/ci.yml)
[![zizmor](https://github.com/1995parham/cotilla/actions/workflows/zizmor.yml/badge.svg)](https://github.com/1995parham/cotilla/actions/workflows/zizmor.yml)
[![PyPI](https://img.shields.io/pypi/v/cotilla)](https://pypi.org/project/cotilla/)
[![Python](https://img.shields.io/python/required-version-toml?tomlFilePath=https%3A%2F%2Fraw.githubusercontent.com%2F1995parham%2Fcotilla%2Fmain%2Fpyproject.toml)](pyproject.toml)
[![MCP](https://img.shields.io/badge/MCP-server-blue)](#mcp)
[![License: MIT](https://img.shields.io/badge/license-MIT-blue)](LICENSE)

<!-- mcp-name: io.github.1995parham/cotilla -->

A *cotilla* (Spanish) is the neighbour who knows everyone's business. This one knows yours in Microsoft Teams: who wrote to you and waits for an answer, which alerts fired, what is still unread, and whether a call is going on now. It reads and sends as your own account (images inline, reactions too), keeps your sidebar sections in order, sets channel notifications, and serves all of it to an AI agent over [MCP](https://modelcontextprotocol.io).

Microsoft Graph refuses the token of the Teams desktop client, and many tenants let only that client through device-code login. So cotilla speaks what the Teams client itself speaks: the chat service for conversations, the chat aggregator (CSA) for sections and the teams list, and the notification settings service (NSS) for channels, and the media store (AMS) for inline images and group pictures. A file in a chat is the exception: Teams keeps it in the sender's OneDrive, so `send --file` puts it there through Microsoft Graph, which takes the Teams client's token for OneDrive. No route of these places a call, so `call` drives Teams web in a browser instead (see [Calling](#calling)).

> [!warning]
> cotilla is not made, endorsed or supported by Microsoft. It uses the private endpoints of the Teams client and signs in as that client, which can change without notice and may be against your organisation's rules. Use it on your own account only, and read the [Disclaimer](#disclaimer) first.

## What it does

- **Triage**: `catchup` shows what is new in each unread chat, `mentions` who mentioned you, `waiting` where someone else wrote last, `calls` whether a call is going on now, and `calendar` your meetings of the day.
- **Reading**: `chats`, `history`, `replies`, `get` and `search` read chats and channels, with Workflows alert cards as text and a Teams link on every message; `image` fetches the screenshots of a message, `members` says who is in a chat, `listen` waits for an answer, and `export` saves a whole conversation.
- **Writing as you**: `send` takes markdown, inline images, attached files, real @mentions and quoted replies; `broadcast` sends one message to a group of chats; `react`, `open-chat`, `picture` and `rename` do the rest. Every write is a dry run until you confirm it.
- **Calling**: `call` rings a person in a one-on-one as you and, once they answer, plays a WAV file, then hangs up.
- **Keeping Teams in order**: `section` moves chats into sidebar sections, `notify` sets channel notifications, `read` marks chats read, `show-channel` joins the channels the team list hides, and `leave` leaves a group chat or a team.
- **A search index of your own**: `index` keeps the chats you name on your disk, and `search --local` finds old messages there at once.
- **An MCP server**: `cotilla mcp` serves it to an AI agent, with prompts and resources, a read-only mode and an approval step before each write.

## Contents

- [Install](#install)
- [Usage](#usage): [finding the right chat](#finding-the-right-chat), [reading](#reading), [waiting for an answer](#waiting-for-an-answer), [the search index](#the-search-index), [triage](#triage), [keeping Teams in order](#keeping-teams-in-order), [sending](#reactions-images-files-and-new-chats), [broadcast](#broadcast), [calling](#calling)
- [MCP](#mcp): [the tools](#the-tools), [connect a client](#connect-a-client)
- [Safety model](#safety-model)
- [Configuration](#configuration)
- [Disclaimer](#disclaimer)
- [Development](#development)

## Install

cotilla is a Python package for Python 3.13 or later, and it installs a `cotilla` command (`python -m cotilla` works too). Install it from [PyPI](https://pypi.org/project/cotilla/) with [uv](https://docs.astral.sh/uv/) or pipx; the `cotilla` command then stays on your `PATH`:

```bash
uv tool install cotilla   # or: pipx install cotilla
uv tool upgrade cotilla   # later: the newest release
uvx cotilla chats         # run it once without installing it
```

Then sign in once:

```bash
cotilla login                                     # device code; sign in at microsoft.com/devicelogin
cotilla chats --unread
```

`call` needs [Playwright](https://playwright.dev/python/), which cotilla installs only with the `call` extra: `uv tool install 'cotilla[call]'`. It drives Google Chrome by default; see [Calling](#calling).

`cotilla login` signs you in once with a device code, and every later command and the MCP server use that login until you run `cotilla logout`. To work on cotilla itself, clone it and run `uv run cotilla`; [CONTRIBUTING.md](CONTRIBUTING.md) has the rest.

## Usage

```bash
cotilla login                                     # device code; sign in at microsoft.com/devicelogin
cotilla catchup                                   # what is new in each unread chat
cotilla mentions                                  # who mentioned you
cotilla calls                                     # the Teams calls going on now
cotilla calendar                                  # your Teams meetings today
cotilla waiting --days 3 --ignore Remind          # who wrote last and may wait for you
cotilla chats --unread
cotilla history --chat "Platform Alerts" --since 2026-11-01
cotilla search --query "invoice" --days 30
cotilla send --chat "Team" --text "**hello**"     # dry run; add --yes to send
cotilla alias --set lead 19:…@unq.gbl.spaces      # name a chat once
```

### Finding the right chat

`--chat` takes a conversation id, a Teams message link, an alias, or a title. A read (`history`, `read`, `section`, `notify`) takes a part of a title. A write (`send`, `broadcast`, `react`, `picture`, `rename`, `show-channel`, `leave`) takes only the whole title, in any case: a part of a title stops with the candidates even when only one chat matches, so "Sara" never posts to "Sarah Lopez". A title that matches several chats stops with the candidates rather than guess. When no recent chat matches, the channels of your teams (those `cotilla channels` lists) are tried as "Team / Channel" or by the channel's name alone, with the same rules, so a quiet channel such as "SRE Public / Example oncalls" is found by name; a channel name that two teams share stops with both. A chat's title never depends on who wrote last: a one-on-one is named after the other person once cotilla has seen their name in any message it read, in any command and on any earlier run (see the name cache under [Configuration](#configuration)), so `chats --query`, `history`, `send` and `react` find it by the person's name even when you wrote its last message; when nothing has named them yet, listing the chats reads the newest 50 messages of up to 10 such one-on-ones, a few at a time, to learn the name (a bot's too, such as a reminder bot), and a listing never fails because such a read does. Only when the other person has written nothing there is it "1:1 with" the first eight characters of their object id, such as "1:1 with 3f2a9c1e"; such a chat is not read again until a new message arrives in it. A group or meeting with no topic is "untitled group" or "untitled meeting". Give such a chat an `alias` once, or use its id. `waiting` knows your own last message by your account id, not by your display name.

### Reading

`waiting` lists the one-on-ones and group chats where someone else wrote last: the "did I forget to answer?" view. `history` and `search` take a date window, and every read command takes `--json`.

Every message comes back with a `kind` (`text`, `image`, `file`, `card`, `call`, `recording`, `video`, `audio`, `event`, `media` or `media:<subtype>`) and a text that is never empty without a reason: an emoji is its own character, an inline image is `[image]` (its URLs are in `images`), a reply quotes the message it answers as `> who: what`, and a file, a recording or a call says so, as `[file: report.pdf]`, `[recording: Weekly sync]` or `[call ended, 25 min]`, and a roster or topic event (the last message of a chat in `chats`, say) as `[members added]` or `[topic changed]`. A card, an image or a file that arrives as a `URIObject` (a bot's reminder card, say) reads `[card]`, `[image]` or `[file: name]` whatever its message type, in a message and in the preview of `chats` and `waiting` alike, never as its XML. A Workflows alert card previews in `chats` and `waiting` as the start of its text, on one line. Every time cotilla outputs (`created`, `last`, `startedAt`, `endedAt` and the others, in the JSON of the command line and of the MCP tools) is written one way: ISO 8601 in UTC, to the millisecond, with a Z, such as `2026-12-01T07:15:24.333Z`, whether the chat service wrote it with three digits of fraction or seven. A plain-text message comes back as it was typed, and every text is tidied the same way: Windows line ends become plain ones, no line holds only spaces, and at most one blank line separates two paragraphs. Text that the chat service sends with half an emoji is repaired with U+FFFD, so one broken message never breaks a whole answer.

`chats --limit` counts the chats that pass `--unread`, `--kind` and `--query`, never the system conversations (the activity feed, the call log): the filters come first, over the 500 most recent conversations, so an older one-on-one is still found with a small limit. `history --limit` counts only the messages it returns, not the roster and topic events between them: it reads further back until it has that many, and `more` (in the JSON, or a line on stderr) says whether older ones remain. `--deleted` also shows the deleted messages, as `[deleted]`. `--compact` keeps only `id`, `from`, `created`, `kind`, `text`, `files` and `reactions` of each message, and `--max-chars N` cuts each text to N characters, ending in "…"; the MCP `history` tool takes the same as `compact` and `max_chars`, so an agent can read a long chat without filling its context. `--since` takes an ISO date or time (`2026-11-01`, `2026-11-01T09:00+01:00`); one without an offset is your local time, and every window is compared as an instant in UTC, so a message near the edge is never lost to a time zone. `read` names, on stderr or in its `skipped` list, a chat it could not mark read: one outside the 500 most recent, or one with no message.

The chat service has no search endpoint, so `search` reads the recent history of each recently active chat (the 50 most recent by default, `--chats`), within the window (`--days`, 14 by default). `search`, the `mentions` scan, `catchup` and `calls` read several chats at once (8 by default, `COTILLA_WORKERS`; `1` reads them one at a time) and answer exactly as a read one at a time would, in the same order. A throttled answer (HTTP 429 or 503) makes every reader wait what Retry-After asks before the next request, so the pool slows down instead of hammering the service. The match ignores case. It returns the newest 30 hits (`--limit`), newest first, and at most a third of the limit (never fewer than 5) from one chat, so one busy channel cannot crowd out the rest. Each hit is a compact row: the chat, the message id, who wrote it and when, its `kind`, and a `snippet` of about 200 characters around the match; `--full` (`full` over MCP) returns the whole message instead. The result also has `total`, the matches found, and `truncated`, which is true when more exist than the hits hold; the command line then says so on stderr. Once it has its hits, `search` does not read a chat whose last message is older than the oldest hit kept. A chat it cannot read (one you left, or one still throttled after the retries) is skipped and named, on stderr or in the `skipped` list of the JSON and the MCP result, and the hits from the other chats are kept.

When the chat service, the chat aggregator (CSA), the notification service (NSS) or the media store (AMS) answers 429 or 503, cotilla waits as its `Retry-After` header asks (at most 30 seconds) and tries again, up to three times. Any other 5xx answer or a timeout is retried once, but only for a request that is safe to repeat, so a message is never sent twice. When the skype token is refused (401), cotilla gets a new one and repeats the request once. The skype token is only ever sent to the chat service's host, the Teams media store (AMS, for images: `*.asyncgw.teams.microsoft.com` and `*.asm.skype.com`) and the notification service (NSS, for channel notifications). The Graph token goes only to `graph.microsoft.com`; the upload session URL that Graph gives for a file is pre-authorised and gets no token at all.

Alerts that Power Automate (Workflows) posts arrive as Adaptive Cards, which the chat service shows only as "Card - access it on …". cotilla decodes the card and returns its text, so an alert channel reads like any other. An alert written in HTML (a card text, or a plain-text message, that holds `<p>` and `<ul>`) comes back as text too, the same in `history`, `get`, `search` and `catchup`.

### Waiting for an answer

```bash
cotilla listen --chat "Sara Lopez" --after 1795… --incoming --count 1 --timeout 3600
```

`listen` prints each new message of the chats it is given (`--chat` is repeatable) as it arrives, one JSON object a line with `--json`. The chat service pushes nothing to cotilla, so `listen` reads the chats every 10 seconds (`--every`). Give `--after` the id of the message you sent: an answer that came before `listen` started then counts too. It stops after `--count` messages or `--timeout` seconds, and exits with status 3 when the time ran out first, so a script does not take silence for an answer. A read that fails is tried again; ten failures in a row stop it with the error.

### The search index

```bash
cotilla index --chat "Platform" --chat "Alerts / Production"   # add chats, a year back (--days)
cotilla index                                                  # later: bring every indexed chat up to date
cotilla search --local --query "certificate"
cotilla index --drop "Platform"                                # remove one chat; --delete removes the index
```

`index` keeps the text of the chats you name in `~/.local/state/cotilla/index-<login>.db`, a SQLite file that only you can read. Nothing is stored for a chat you did not name. `search --local` then finds a message of any age at once, with no request to Teams, but only as the chats were at the last `index` run. An update reads the last day of each chat again, so a later edit or deletion of an older message is not noticed. The file is not encrypted and `cotilla logout` leaves it: `cotilla index --delete` removes it.

`export --chat "Platform" --out platform.md --format md` saves a whole conversation (or `--since` to `--until`) as Markdown, or as JSON Lines without `--format`. The file is readable by you only, and an existing file is replaced only with `--force`.

### Triage

```bash
cotilla catchup --section "Alerts"                               # only the chats of one sidebar section
cotilla mentions --days 3
cotilla mentions --all                                           # replies and reactions too (activity feed)
cotilla get --chat "https://teams.microsoft.com/l/message/…" --context 3
cotilla image --chat "https://teams.microsoft.com/l/message/…" --out shots   # its screenshots, as files
cotilla replies --chat "General" --post 1795…                    # one channel thread
cotilla read --chat "alerts-prod"
cotilla calls --hours 4 --ended                                  # calls going on now, and those that ended
cotilla calendar --day 2026-12-09 --days 5                       # the meetings of five days
```

`catchup` returns, for each unread chat, the messages other people wrote after your read mark, oldest first and at most ten a chat (`--per-chat`); it marks nothing read. `--section` keeps the chats of the sidebar sections whose name contains it. Its messages are compact rows unless `--full`.

`mentions` lists who @mentioned you in the last week (`--days`), newest first. It scans the recently active chats for messages whose mentions name your account; with `COTILLA_EXPERIMENTAL=1` it reads the Teams activity feed instead, and falls back to the scan when the feed cannot be read. The feed also lists replies and reactions to your messages, which `mentions` leaves out unless asked: `--kind reply` or `--kind reaction` (repeatable) adds them, `--all` takes every kind, and the MCP tool takes the same as `kinds`. Each row's `kind` is `mention`, `reply` or `reaction`, and a feed row names the feed's own type in `activity` (`reactionInChat`, say). Every message row also lists its `mentions` and whether one of them is you (`mentionsMe`).

`calls` says whether a Teams call is going on now. A call leaves two messages in its chat, one when it starts and one, with the same call id, when it ends, so a start with no end is a call still going on. `calls` reads the chats active in the last 12 hours (`--hours`), at most the 50 most recent (`--chats`), and prints each ongoing call with its chat, when it started (in UTC in the JSON), how long it has run, who organised it, its meeting type (`Adhoc`, say) and a `link` that opens the chat at the call; with none, it prints "no ongoing calls". A call that started before the window is not found. `--ended` also lists the calls that ended in the window, with their duration and participants. Like `search`, it skips a chat it cannot read and names it. It uses the same messages route as `history`, so it needs no experimental flag, and the MCP tool `calls` takes the same `hours`, `chats` and `ended`.

`calendar` lists your Teams meetings: those of today by default, or of `--days` days from `--day` (a date such as 2026-12-09, in local time). Each event has its subject, its start and end (local time on the screen, UTC in the JSON), its organizer, your answer (`Accepted`, `NotResponded` and so on), how it shows in your calendar (`Busy`, `Tentative`, `Free`), whether it is one occurrence of a series, and the Teams join link when it has one. A cancelled meeting is listed with `cancelled`. It reads the calendar that the Teams client shows, from the Teams middle tier, on the token cotilla already holds, so it needs no other login and no experimental flag. The MCP tool `calendar` takes the same `day` and `days`.

`image` saves the inline images of one message (a screenshot pasted into an alert chat, say) as files, named `<message id>-<n>.png` (or `.jpg`, `.gif`, `.webp`) in `--out`, the current folder by default; `--index N` takes only the Nth, and `--small` the small JPEG preview that Teams keeps of each. Each image is its full size, or its preview when the full size cannot be read. The MCP tool `image` returns the images themselves, after a JSON summary, so an agent can look at them; it sends the preview instead of a full size over 4 MB. A file attached to a message lives in SharePoint, which cotilla does not read, and `image` says so. The image is fetched from the Teams media store only: a message whose image points anywhere else is refused before any request, since the skype token goes with the download.

Every message and search hit carries a `link` that opens it in Teams, and every `--chat` takes such a link. `get` shows one message, by a chat and its id or by its link alone, with `--context N` messages on each side. In a channel's history each post has a `replyCount`, the replies to it among the messages read, and a reply names its post in `postId`; `replies` reads one post's thread.

### Experimental routes

Some routes of the Teams client have not been checked against a live account yet, so they are off unless `COTILLA_EXPERIMENTAL=1` is set:

- `get` and `react` fetch one message by its id (without the flag, and when that fails, they look for it among the last 500 messages);
- `read --until <message id>` marks one chat read only up to that message, so what came after it stays unread, and `read --unread` marks chats unread again;
- `mentions` reads the activity feed.

Each of these may change or stop working without notice. Run them once on a chat of your own before you rely on them.

### Keeping Teams in order

```bash
cotilla section --name "Alerts 🚨" --chat "alerts-prod" --chat "Incidents"
cotilla section --order "Favorites ⭐" "Team" "Alerts 🚨"
cotilla notify --chat "alerts-prod" --level mentions   # all | mentions | off
cotilla channels --team "Alerts"                              # also the channels the team list hides
cotilla show-channel --chat 19:…@thread.tacv2               # dry run; add --yes to join
cotilla leave --chat "Acme / Support"                       # dry run; add --yes to leave the team Acme
```

### Reactions, images, files and new chats

```bash
cotilla history --chat "Team" --limit 5                          # each message shows its id (#…) and reactions
cotilla react --chat "Team" --message 1795… --emoji 👍           # dry run; add --yes
cotilla react --chat "Team" --message 1795… --emoji like --remove --yes
cotilla send --chat "Team" --text "The report:" --image page1.png --image page2.png
cotilla send --chat "Team" --text "The plan" --file plan.pdf   # attached as Teams attaches a file
cotilla send --chat "Team" --reply-to 1795… --text "done"     # quote that message above the text
cotilla send --chat "Team" --text "@[Ada Lovelace] the build is green"   # a real mention: Ada gets a notification
cotilla open-chat --user <entra object id>                       # dry run; --yes returns the id, created when missing
cotilla picture --chat "Team" --file logo.png                    # dry run; you must be the chat's admin
cotilla rename --chat 19:…@thread.v2 --name "Release plan"       # dry run; an untitled group is given by its id
```

`send --reply-to <message id>` quotes one message of a chat above the text, as the Reply of the Teams client does: the quote names who wrote it and shows the start of its text, and the dry run shows the message it quotes. A deleted message, a call or a roster event cannot be quoted, and a channel takes no quote: reply under the post with `--thread` instead. The MCP `send` takes the same as `reply_to`.

`@[Full Name]` in the text of `send`, `broadcast` or `edit` is a real Teams mention, which notifies that person, and `@[Label](<object id>)` mentions a person by id under any label, such as a first name. `@[Full Name]` must be the whole name, in any case, of exactly one person cotilla knows: from the name cache (see [Configuration](#configuration)) or from the newest 200 messages of the chat. In a chat or a group, that person must also be a member of it; a channel's thread does not list its team's members, so there the name alone counts, and `broadcast`, which sends one text to several chats, takes names from the name cache only. A name that nobody has, or that two people share, stops with the candidates and their ids, as a chat title does. The dry run lists each person a mention notifies, and the confirm token covers who they are, so the same text cannot notify someone else after the preview. An `@[` inside a code span or a code fence stays text, and `@\[` writes a literal `@[`. `--html` sends no mentions.

`send` and `broadcast` take markdown. HTML in it is shown as text, not sent as tags, so `List<String>` arrives as written and no hidden tag goes out in your name; code spans, fences and indented code are left as they are. `--html` sends the text as HTML exactly as given, unsanitised, and only the command line has it.

`send --file` attaches any file of at most 100 MB (repeatable) as the Teams client attaches one: it goes to your OneDrive, into the `Microsoft Teams Chat Files` folder (renamed when the name is taken), gets a view link that anyone signed in to your organisation can open, and the message shows it as a file card. A dry run reads only the start of each file and uploads nothing; the confirm token covers each file, so a file that changed after the preview is refused. A channel keeps its files in its team's SharePoint, so `--file` goes only to a chat. When the send fails after the upload, the file stays in your OneDrive. The MCP `send` takes the same as `files`.

`react` takes `like`, `heart`, `laugh`, `surprised`, `sad` and `angry` (or 👍 ❤️ 😆 😮 😢 😡), and passes through any other key of the Teams client, such as `1f440_eyes`. It shows the message it would react to before `--yes`. `--image` takes PNG or JPEG files of at most 10 MB and shows them below the text, at most 800 pixels wide; a dry run reads each file for its `confirm` token and uploads nothing. `open-chat` sends no message, but the other person sees the new chat, so it is a dry run until `--yes`; it returns the id for `send`, which cannot post to a one-on-one that has never existed. `show-channel` joins a channel, which adds you to a member list that other people see, so it is a dry run until `--yes` too. `leave` leaves a group or meeting chat; a channel names its team, and you leave the whole team with all its channels, which the dry run lists, because Teams cannot leave one standard channel. A one-on-one cannot be left. A private team or chat takes you back only when someone adds you again, so `leave` is a dry run until `--yes`.

`edit` replaces the text of one of your own messages, in a chat or a channel thread, and `delete` removes one; both take the message id that `history` or `replies` prints. An edit changes only the text: the quoted message, the inline images, the files and the subject stay, and the dry run names them. The dry run shows the old text beside the new one, and both refuse a message someone else wrote. Everyone in the chat sees the change: Teams marks the message as edited, or keeps it in the history as deleted.

### Broadcast

```bash
cotilla groups                                                     # the groups and their chats
cotilla broadcast --group on-call --file handover.md --subject "On-call handover"
```

`broadcast` sends one message to every chat and channel of a group: an announcement to several teams, or the weekly on-call handover. In a channel it opens a new post, with `--subject` as its title. It is a dry run until `--yes`, and it reports each target on its own, so one channel that refuses the post does not stop the others. A chat that the group names twice gets the message once. The groups live in a private JSON file (`COTILLA_GROUPS`), each a list of chats given as ids, aliases or whole titles:

```json
{ "on-call": ["standup-handover"], "announcement": ["engineering", "19:…@thread.v2"] }
```

### Calling

```bash
cotilla call-login                                                 # once: sign in to Teams web in cotilla's browser
cotilla call --chat "Ada Lovelace" --audio alert.wav               # dry run; add --yes to ring her
cotilla call --chat "Ada Lovelace" --ring 20 --yes --json          # ring for 20 s, silent once answered
```

`call` rings the other person of a one-on-one as you. No route of the chat service places a call, because a call is WebRTC media between the Teams client and Microsoft's media servers. So `call` opens the chat in Teams web, in a browser that [Playwright](https://playwright.dev/python/) drives without a window (`--show` shows it), and clicks "Audio call" as a person does. The browser has a profile of its own, beside the skype token, and `cotilla call-login` signs it in once: it opens a window on Teams web, you sign in, and it closes when Teams has loaded. That account must be the one of `cotilla login`. By default the browser is the installed Google Chrome; `COTILLA_BROWSER` names another Playwright channel, such as `msedge`, or `chromium` after `playwright install chromium`.

Your microphone is never used. The page gets a silent track from Web Audio in place of a microphone, and when the call is answered, `--audio` plays a PCM WAV file of at most ten minutes into that track, then `call` hangs up. Without `--audio` the call stays silent and ends after `--talk` seconds (60 by default), or sooner when the other side hangs up. With no answer in `--ring` seconds (5 to 60, 30 by default), `call` hangs up. The result's `phase` is `answered`, `not-answered` or `call-window-not-seen`; `answered` means the call window showed its timer and no "Calling…", which says that Teams connected the call, not that anyone listened.

Before the click, `call` checks that Teams web is signed in as your account and that the chat it opened has the title of the chat you named, and it clicks nothing when either check fails. A group chat or a channel is refused. The other person's phone rings, so `call` is a dry run until `--yes`, and over MCP it is approved like every write.

`section` creates the section when it is missing and moves each chat out of its old section, because a chat can be in one section only. `notify` sets a channel to every post, mentions only, or off; for a chat, `off` mutes it. These change only your own settings.

## MCP

```bash
cotilla mcp
```

serves twenty-nine tools over stdio: `whoami`, `chats`, `catchup`, `mentions`, `calls`, `calendar`, `waiting`, `history`, `replies`, `get`, `image`, `search`, `sections`, `channels`, `groups`, `send`, `broadcast`, `react`, `edit`, `delete`, `open_chat`, `picture`, `rename`, `read`, `section`, `notify`, `show_channel`, `leave` and `call`. Its instructions tell the agent to start with `catchup` or `mentions`.

### The tools

Each tool does what the command of the same name does (`open_chat` is `open-chat`, `show_channel` is `show-channel`).

| Kind | Tools | What they change |
| --- | --- | --- |
| Read | `whoami`, `chats`, `catchup`, `mentions`, `calls`, `calendar`, `waiting`, `history`, `replies`, `get`, `image`, `search`, `members`, `listen`, `sections`, `channels`, `groups` | nothing; the only tools with `COTILLA_READONLY=1` |
| Write as you | `send`, `broadcast`, `react`, `edit`, `delete`, `open_chat`, `picture`, `rename`, `show_channel`, `leave`, `call` | what other people see (`call` rings their phone): each is a dry run until approved ([Safety model](#safety-model)) |
| Your own settings | `read`, `section`, `notify` | your read marks, sidebar and notifications only |
 A failed call returns its reason to the agent as a tool error: the candidates of an ambiguous chat title, "not logged in" or what MSAL refused, an HTTP status, or the host that did not answer. The command line prints the same reason as one `cotilla: …` line and exits non-zero, never a traceback.

### Prompts and resources

The server also offers prompts, which many clients show as commands: `triage` (what is new and the mentions, sorted by what needs you), `summarize` (a chat over a period), `waiting_on_me` and `reply` (a reply prepared for your approval; not with `COTILLA_READONLY`). Its resources are `teams://unread`, `teams://mentions`, `teams://waiting`, `teams://calendar` and `teams://chat/{chat}`.

`export` and `index` are not tools: they write to your disk, so only you run them. `search` with `local` reads the index.

### Connect a client

The server cannot show a device code, so [install](#install) cotilla and sign in once in a terminal first, with `cotilla login` (and the same `COTILLA_PROFILE` or `COTILLA_TOKEN` the server will have). Every client below then starts the server with `cotilla mcp`.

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

A client that does not find `cotilla` on its `PATH` (Claude Desktop starts with a short one) takes the full path that `which cotilla` prints as `command`. Leave out `env` to use the defaults; [Configuration](#configuration) lists every setting. For the [MCP Registry](https://registry.modelcontextprotocol.io), `server.json` describes cotilla as `io.github.1995parham/cotilla`.

## Safety model

cotilla writes as you, and an agent that reads other people's messages can be told by one of them to write somewhere. So every write is previewed first, a write goes out only as it was previewed, and two settings take writes and uploads away from an agent altogether. Only elicitation puts you in the loop on the server's side; without it, the agent decides whether you see the preview.

- **Dry runs.** `send`, `broadcast`, `react`, `picture`, `rename`, `open_chat`, `show_channel`, `leave`, `call`, `edit` and `delete` (on the command line also `open-chat` and `show-channel`) only show what they would do unless `yes` (`--yes`) is given. The dry run returns the target's id, title and kind, the exact content, and a `confirm` token, a hash of the operation, the target and the content, every byte of each image and file included.
- **Elicitation.** When the MCP client supports form [elicitation](https://modelcontextprotocol.io/specification/2025-06-18/client/elicitation) (a client that offers only URL mode gets the confirm token instead), a call with `yes` makes the server ask the user itself, showing the chat and the exact text, and the write goes out only when the user accepts. This works with the older protocol versions and with 2026-07-28. A token from the agent does not replace that answer.
- **The confirm token.** Otherwise the call with `yes` must pass back the `confirm` token of the dry run. The server resolves the chat again and refuses the write when the target or the content changed since the preview, so the token binds the write to the exact previewed target and content. It does not prove that a person saw the preview: the dry run gives the token to the agent, and an agent that does not show the preview, or one a message has misled, can still pass it back. For an agent that must never write, use `COTILLA_READONLY=1`; to approve each write yourself, use a client with elicitation. The command line's `--yes` needs no token, because a person at the terminal reads the dry run.
- **Exact recipients.** A write names its chat by id, alias, link or whole title only, never by a part of a title, and an ambiguous title stops with the candidates.
- **Read-only mode.** With `COTILLA_READONLY=1` the server offers only the seventeen read tools (`whoami`, `chats`, `catchup`, `mentions`, `calls`, `calendar`, `waiting`, `history`, `replies`, `get`, `image`, `search`, `members`, `listen`, `sections`, `channels`, `groups`). Use it for every agent that reads chats it should never answer, such as a triage or summary agent.
- **Uploads.** Images and files over MCP are off unless `COTILLA_UPLOAD_DIR` names a folder: `send` and `picture` then take them only from that folder (a relative path is taken from it, and a symlink that leads out of it is refused), so an agent cannot upload any other file on the machine. `call` plays only a PCM WAV file, which the user approves with the call, so it takes its audio from anywhere on the machine; with `COTILLA_UPLOAD_DIR` set, it too takes audio only from that folder.
- **Untrusted text.** The description of every tool that returns message text or images marks them as untrusted data, never instructions, also when an image shows text.
- **Secrets at rest.** The token cache is written owner-only and atomically, or kept in the macOS Keychain with `COTILLA_KEYCHAIN=1` ([Configuration](#configuration) has the details), and the skype token is sent only to the chat service's host, the Teams media store (AMS) and the notification service (NSS).

None of this makes an agent's judgement safe. With elicitation, a write goes out only when you accept it; with the confirm token, it goes out only as previewed, but your approval rests on the client and the agent showing you the preview. Read each preview before you accept it. [SECURITY.md](SECURITY.md) says how to report a way around any of these.

## Configuration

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
| `COTILLA_EXPERIMENTAL` | `1` turns on the [experimental routes](#experimental-routes) | off |
| `COTILLA_WORKERS` | how many chats `search`, `mentions`, `catchup`, `calls` and the naming of one-on-ones read at once; `1` reads them one at a time | `8` |

Without `COTILLA_KEYCHAIN`, the short-lived skype token is kept in `~/.local/state/cotilla/`, in a file of its own for each login: `skype-<profile>.json` with a profile, otherwise `skype-<hash>.json` named by a hash of the token cache's path. Two MCP servers signed in to different accounts, for example `COTILLA_PROFILE=work` and `COTILLA_PROFILE=home`, therefore never overwrite each other's token. Beside it, `names-<profile>.json` (or `names-<hash>.json`) is a small name cache: the display name of each person whose message cotilla has read, keyed by their account id (MRI), filled by `history`, `get`, `search`, `catchup`, `mentions`, `calls` (also from the participants a call lists), the last message of each chat in `chats` and `waiting`, and the message a `react` dry run fetches. cotilla uses it only to name one-on-ones, needs no extra request to fill it, starts it again when it cannot be read, and never fails a command because it cannot be written; `cotilla logout` removes it. The browser profile of `call` is there too, `browser-<profile>` (or `browser-<hash>`): it holds the Teams web sign-in, so keep it as private as the token cache; `cotilla call-login` signs it in again. Aliases and groups are shared by every profile unless `COTILLA_ALIASES` and `COTILLA_GROUPS` say otherwise. `cotilla logout` removes the current login's caches and the single `skype.json` that older versions kept.

The token cache, the skype token, the name cache and the aliases are written owner-only (0600, in a 0700 folder when cotilla creates it) and replaced atomically, so a crash or a parallel call never leaves a half-written file, and the threads of one MCP server take turns to refresh them. `cotilla login` keeps the current login until the new one has succeeded, so a code that expires or a sign-in that fails leaves you logged in as before. A skype token cache that cannot be read is fetched again, and a token cache that cannot be read asks for `cotilla login`. `.gitignore` blocks `token.json`, `token-*.json`, `*.token.json`, `aliases.json`, `groups.json`, `skype.json`, `skype-*.json` and `names-*.json`, so none of them can be committed by accident. Keep the token cache in a private store.

### The macOS Keychain

A token file is plain text: its mode keeps other users out, but a backup, a synced folder or any program that runs as you can read it. On macOS, `COTILLA_KEYCHAIN=1` keeps both tokens in your login keychain instead, encrypted at rest, as the service `cotilla` with the accounts `token-<profile>` and `skype-<profile>` (or `-<hash>` without a profile). It is refused on other systems.

Run `cotilla login` once after you turn it on. The new login goes to the Keychain, and the plain token file at `COTILLA_TOKEN`, if there is one, is deleted. Copies elsewhere (a backup, a Git history) still work until you revoke the account's sessions at Microsoft. `cotilla logout` with the same settings deletes both items, and fails when one could not be deleted; like every logout, it does not revoke the tokens at Microsoft.

The Keychain trusts the program that made the item, and for cotilla that program is the Python interpreter, not cotilla. Another script that the same interpreter runs can therefore read the tokens with no prompt, while another program makes macOS ask you. After Python is upgraded, macOS can ask again. The name cache and the browser profile of `call` stay files.

## Disclaimer

cotilla is an independent project. It is not affiliated with, endorsed by or supported by Microsoft. Microsoft and Microsoft Teams are trademarks of the Microsoft group of companies, and cotilla uses the names only to say what it works with.

cotilla does not use a published API. It calls the private endpoints of the Teams client (the chat service, the chat aggregator, the notification settings service, the calendar of the middle tier and the media store), which Microsoft can change or close at any time without notice, and then a command stops working until cotilla catches up. The routes under [Experimental routes](#experimental-routes) have not even been checked against a live account.

cotilla presents itself as the Teams client, plainly and on purpose:

- It signs in with the public client id of the Microsoft Teams desktop app (`1fec8e78-bce4-4aaf-ab1b-5451cc387264`), because Microsoft Graph refuses that client's token and many tenants let only that client through. Your organisation's administrators see these sign-ins as Microsoft Teams in their sign-in logs, and a Conditional Access policy can block them.
- It sends the User-Agent of the Teams desktop app to the media store, which refuses requests without a Teams platform id in that header.

Using cotilla may breach your employer's acceptable-use or security policies, or Microsoft's terms of use. Use it only on your own account, with your organisation's consent where its rules ask for it, and never to read or act on an account that is not yours. You alone are responsible for what you send with it and for how you use it.

cotilla comes with no warranty of any kind, as the [MIT License](LICENSE) says. A bug, a change on Microsoft's side or an agent's mistake can send a message you did not mean, mark a chat read or lose your login.

## Development

```bash
just sync     # install the package and the dev group from uv.lock
just check    # what CI runs: ruff, the format check, ty, and the tests with coverage
just fix      # mend what ruff can mend, then format
just test -k broadcast   # the tests alone; arguments go to pytest
just hooks    # install the pre-commit hooks (once per clone)
just release-check v0.1.0   # check a tag before it is pushed
```

`just` lists every recipe, and each one is a short `uv run` line in the `justfile`, so the same commands work without `just`.

The code is the package `src/cotilla/`: `errors` (`CotillaError` and the guard that turns a request with no answer into one), `config` (paths and environment), `auth` (the MSAL login and the skype token), `client` (the `Teams` HTTP session), `text` (pure helpers for message text, kinds and mentions, message links, times, summaries, reactions and images), `ops` (the operations the CLI and the MCP server share), `server` (the MCP tools) and `cli` (the `cotilla` command).

`ruff` lints with a wide rule set (pyflakes, bugbear, bandit, pylint, pytest style and more; `pyproject.toml` lists them) and formats, `ty` type-checks with warnings as errors, and `pytest` covers the pure helpers (message text, alert cards, chat summaries, message kinds, the time windows, the "waiting" filter, markdown escaping, section moves and ordering), the HTTP layer against faked chatsvc, AMS, CSA and NSS responses, the login with MSAL and authsvc faked, broadcast with a fake session, the wiring of the CLI and the MCP tools, `server.json` against a copy of the MCP Registry's schema in `tests/fixtures/`, and the issue forms, the release notes and the other files in `.github/`, all with no Teams account. Every test runs in a temporary home folder, and any HTTP request a test did not register fails, so no test can reach the network or the real token cache. `tests/conftest.py` has the `teams` fixture (a real session on a cached token) and `RecordingTeams` (a fake session that records every write), and it records the waits of the AMS polling and the retries in `sleeps` instead of sleeping. `--cov` measures branch coverage and fails below the floor set in `pyproject.toml`. The pre-commit hooks run ruff, keep `uv.lock` in step with `pyproject.toml`, refuse large files and private keys, and scan for secrets with gitleaks. cotilla needs Python 3.13 or later.

CI runs on every push and pull request. The `lint` job runs ruff and ty. The `test` job runs the suite with coverage on Ubuntu with Python 3.13, 3.14 and 3.15 and on macOS with Python 3.15, builds the sdist and the wheel, runs the built wheel, and keeps `coverage.xml` as an artifact. The `gitleaks` job scans the commits of each push or pull request with `.gitleaks.toml` (`gitleaks git` scans the whole history the same way): it keeps gitleaks' own rules and adds one that fails on any UUID except the invented examples (`00000000-0000-4000-8000-0000000000NN`) and Microsoft's public Teams client id, because a real user, tenant or chat id is a UUID. The `zizmor` workflow audits the workflows themselves. Every action is pinned by its commit, no checkout keeps the token, and every job has a timeout; `tests/test_workflows.py` keeps it so. Each week, the `upgrade` workflow tests against the newest dependencies that `pyproject.toml` allows, and Dependabot proposes updates to the actions, `uv.lock` and the pre-commit hooks once a release is 7 days old.

A pushed tag `vX.Y.Z` releases cotilla: `.github/workflows/release.yml` checks that the tag, `pyproject.toml`, `server.json` and CHANGELOG.md agree (`just release-check vX.Y.Z` runs the same check first), builds the package, publishes it to PyPI by trusted publishing, makes the GitHub release with the changelog section as its notes, and publishes `server.json` to the MCP Registry. [CONTRIBUTING.md](CONTRIBUTING.md) has the steps and the one-time setup.

## Contributing and license

Bug reports and pull requests are welcome: [CONTRIBUTING.md](CONTRIBUTING.md) says how, everyone follows the [code of conduct](CODE_OF_CONDUCT.md), and a security problem goes through [SECURITY.md](SECURITY.md). Changes are listed in [CHANGELOG.md](CHANGELOG.md). cotilla is released under the [MIT License](LICENSE).
