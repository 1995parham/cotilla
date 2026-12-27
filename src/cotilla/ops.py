"""The operations the CLI and the MCP server share: each opens a Teams session and returns plain data."""

import hashlib
import json
import stat
import time
from collections import deque
from collections.abc import Callable, Iterable, Iterator
from concurrent.futures import Future, ThreadPoolExecutor
from datetime import UTC, date, datetime, timedelta
from itertools import islice
from pathlib import Path
from typing import Any
from urllib.parse import quote

from cotilla import config
from cotilla.auth import skype
from cotilla.client import Teams
from cotilla.config import load_aliases, load_groups, load_names, remember_names
from cotilla.errors import CotillaError
from cotilla.text import (
    ams_view,
    before,
    besides_text,
    body_html,
    call_info,
    call_names,
    chatty,
    chronological,
    clean,
    image_info,
    image_type,
    img_tag,
    instant,
    is_link,
    kind,
    member_names,
    mention_refs,
    mentions_property,
    message_link,
    move_actions,
    mri_of,
    named,
    names_in,
    one_on_one_title,
    other_member,
    parse_link,
    quoted_property,
    reaction_key,
    reorder,
    reply_quote,
    simplify_msg,
    snippet,
    stamp,
    summarise,
    thread_id,
    utc,
    waiting_from,
)

# Channel notification levels, in the body NSS takes (values: BannerAndFeed, Banner, Feed, Off).
NOTIFY = {
    "all": {"allNewPosts": "BannerAndFeed", "includeReplies": True, "channelMentions": "BannerAndFeed"},
    "mentions": {"allNewPosts": "Off", "includeReplies": False, "channelMentions": "BannerAndFeed"},
    "off": {"allNewPosts": "Off", "includeReplies": False, "channelMentions": "Off"},
}
MAX_IMAGE = 10 * 2**20  # bytes: a larger image is refused before it is read
MAX_FILE = 100 * 2**20  # bytes: a larger file is refused before it is read
IMAGE_HEAD = 2**20  # what a dry run keeps of an image or a file to learn its type and size
HISTORY_SCAN, HISTORY_FLOOR = 10, 1000  # history reads at most this many raw messages per one it keeps
SEARCH_DAYS = 14  # how far back search reads by default
SEARCH_DEPTH = 1000  # search reads at most this many of each chat's newest messages
SEARCH_PER_CHAT = 5  # the least number of hits search keeps from one chat


def load_local(
    path: str, whole: bool = True, root: Path | None = None, limit: int = MAX_IMAGE, what: str = "image"
) -> tuple[bytes, str]:
    """The bytes of a local file (only its first IMAGE_HEAD bytes when not `whole`), and its print.

    The print is the file's size and a hash of all of it, also when only the head is returned, so a
    confirmed call is refused when any byte changed since its dry run.

    The file is checked before it is read: it must be a regular, non-empty file of at most `limit`
    bytes, and an OSError becomes a CotillaError that does not say why. With `root`, the file must
    also lie under that folder once symlinks are followed, and a relative path is taken from it.
    `what` names the file in the errors: an image or a file.
    """
    p = Path(path).expanduser()
    try:
        if root is not None:
            base = root.expanduser().resolve()
            p = (base / p).resolve()
            if not p.is_relative_to(base):
                raise CotillaError(f"{path}: {'an' if what == 'image' else 'a'} {what} must come from {root}")
        st = p.stat()
        if not stat.S_ISREG(st.st_mode):
            raise CotillaError(f"{path} is not a regular file")
        if st.st_size > limit:
            raise CotillaError(f"{path} is over {limit // 2**20} MB")
        if not st.st_size:
            raise CotillaError(f"{path} is empty")
        with p.open("rb") as f:
            data = f.read(limit + 1 if whole else IMAGE_HEAD)
            size, digest = len(data), hashlib.sha256(data)
            while size <= limit and (more := f.read(IMAGE_HEAD)):  # what a dry run hashes and lets go
                size += len(more)
                digest.update(more)
    except OSError:
        raise CotillaError(f"cannot read the {what} {path}") from None
    if size > limit:  # it grew since stat
        raise CotillaError(f"{path} is over {limit // 2**20} MB")
    return data, f"{size}:{digest.hexdigest()}"


def load_image(path: str, whole: bool = True, root: Path | None = None) -> tuple[bytes, str]:
    """A local image of at most MAX_IMAGE bytes, as `load_local` reads it."""
    return load_local(path, whole, root)


def confirm_token(*parts: object) -> str:
    """The token a write's dry run returns: a hash of the operation, its target and its content."""
    return hashlib.sha256("\0".join(map(str, parts)).encode()).hexdigest()[:12]


def check_confirm(confirm: str | None, token: str) -> None:
    """Refuse a confirmed write whose target or content differs from the dry run that gave `confirm`.

    None skips the check: the command line has a person at the terminal, who reads what --yes sends.
    """
    if confirm is not None and confirm != token:
        raise CotillaError("the target or text changed since the preview: run the dry run again and show it")


def target_of(t: Teams, ref: str) -> dict:
    """The chat a write goes to ({"id", "title", "kind"}), with its title also when `ref` is an id."""
    x = find_chat(t, ref, write=True)
    if x["title"] is None:
        x = next((c for c in list_chats(t, 500) if c["id"] == x["id"]), x)
    return {"id": x["id"], "title": x["title"], "kind": x["kind"]}


SYSTEM_SLACK = 20  # conversations read beyond a limit, for the system ones (the feed, calls) it drops
CHATS_SCAN = 500  # conversations `chats` reads before it filters, so a filter is not applied to a few


def unique(rows: list[dict]) -> list[dict]:
    """`rows` with only the first row of each conversation id, in their order."""
    first: dict[str, dict] = {}
    for x in rows:
        first.setdefault(x["id"], x)
    return list(first.values())


def list_chats(t: Teams, limit: int = 300) -> list[dict]:
    """The `limit` most recent conversations, newest first, system ones aside.

    The system ones are dropped before the limit is taken: SYSTEM_SLACK more conversations are
    read for them, so `limit` counts only chats, groups, meetings and channels. A one-on-one is
    named after the other person: from the last messages listed, else from the name cache, which
    every read of messages fills (see `remember`), else from a short read of the chat itself (see
    `learn_names`).
    """
    convs, me = t.conversations(limit + SYSTEM_SLACK), t.sk.get("me")
    seen = member_names(convs, me)
    names = load_names() | seen
    chats = [summarise(conv, me, names) for conv in convs]
    chats = sorted((x for x in chats if x["kind"] != "system"), key=lambda x: x["last"] or "", reverse=True)
    # the listing pages backwards while chats move to its top, so one can come twice: keep its newest row
    chats = unique(chats)[:limit]
    unnamed = [x for x in chats if x["kind"] == "oneOnOne" and x["title"] == one_on_one_title(x["id"], me, {})]
    if unnamed:
        seen |= learn_names(t, unnamed, me)
        names |= seen
        ids = {x["id"] for x in unnamed}
        chats = [x | {"title": named(x["id"], x["title"], me, names)} if x["id"] in ids else x for x in chats]
    remember_names(seen)
    return chats


NAME_LOOKUPS = 10  # the most unnamed one-on-ones one listing reads to learn the other person's name
NAME_PAGE = 50  # how many of such a chat's newest messages it reads
_NAMELESS: set[tuple[str, str | None]] = set()  # (chat, last message) read without finding a name
NAMELESS_MAX = 1000  # the most such misses kept: a long-running MCP server forgets them all past it


def learn_names(t: Teams, unnamed: list[dict], me: str | None) -> dict[str, str]:
    """{MRI: name} of the people who wrote in the newest NAME_PAGE messages of the first NAME_LOOKUPS
    of `unnamed` (chat rows), read concurrently.

    These are one-on-ones the user wrote last in, whose other member no read has named yet. A chat
    that cannot be read, or where the other member wrote nothing, is left as it is; the latter is
    not read again in this process until a new message arrives in it.
    """

    def read(x: dict) -> dict[str, str] | None:
        try:
            return names_in(list(islice(t.pages(x["id"], None), NAME_PAGE)), me)
        except Exception:  # noqa: BLE001 - naming is a courtesy: the listing never fails over it
            return None  # tried again by the next listing

    todo = [x for x in unnamed if (x["id"], x["lastId"]) not in _NAMELESS][:NAME_LOOKUPS]
    seen: dict[str, str] = {}
    for x, found in each_chat(todo, read):
        if not isinstance(found, dict):
            continue
        if one_on_one_title(x["id"], me, found) == x["title"]:
            if len(_NAMELESS) >= NAMELESS_MAX:
                _NAMELESS.clear()
            _NAMELESS.add((x["id"], x["lastId"]))
        seen |= found
    return seen


def _attempt[T, R](read: Callable[[T], R], item: T) -> R | CotillaError:
    """`read(item)`, or the CotillaError it raised: one chat that cannot be read never stops the others."""
    try:
        return read(item)
    except CotillaError as e:
        return e


SKIPPED = CotillaError("not read")  # what each_chat gives for an item its `skip` said not to read


def each_chat[T, R](
    items: Iterable[T], read: Callable[[T], R], skip: Callable[[T], bool] | None = None
) -> Iterator[tuple[T, R | CotillaError]]:
    """(item, `read(item)` or its CotillaError) for each of `items`, in their order, read concurrently.

    At most config.WORKERS reads run at once (1 reads them one at a time, in this thread), and only
    that many are started ahead of the item the caller is at, so a caller that stops early wastes
    little. An item for which `skip`, asked just before its read would start, is true is not read
    and comes with SKIPPED. The order, and so the output built from it, is the same whatever the
    number of workers. A throttled answer holds every read of the session (see `Teams.hold`).
    """
    workers = config.WORKERS
    if workers <= 1:
        for item in items:
            yield item, SKIPPED if skip and skip(item) else _attempt(read, item)
        return
    with ThreadPoolExecutor(max_workers=workers, thread_name_prefix="cotilla") as pool:
        rest = iter(items)
        ahead: deque[tuple[T, Future | None]] = deque()

        def start() -> None:
            for item in rest:
                ahead.append((item, None if skip and skip(item) else pool.submit(_attempt, read, item)))
                return

        for _ in range(workers):
            start()
        while ahead:
            item, future = ahead.popleft()
            got = SKIPPED if future is None else future.result()
            yield item, got
            start()


def remember(raws: list[dict], me: str | None) -> dict[str, str]:
    """Add the senders of `raws` (raw messages, the user aside) to the name cache; their {MRI: name}."""
    seen = names_in(raws, me)
    remember_names(seen)
    return seen


def candidates(chats: list[dict]) -> str:
    return "\n".join(f"  {x['id']}  {x['title']}  [{x['kind']}]" for x in chats[:10])


def channel_rows(t: Teams) -> list[dict]:
    """The channels of the user's teams as chat rows, titled "Team / Channel"; none when they cannot be read."""
    try:
        index = t.channels()
    except CotillaError:
        return []
    return [{"id": k, "title": f"{v['teamName']} / {v['channel']}", "kind": "channel", **v} for k, v in index.items()]


def match_title(ref: str, rows: list[dict], write: bool, names: Any = lambda x: [x["title"]]) -> dict | None:
    """The one row of `rows` that `ref` names by one of its `names`, or None when none does.

    A read takes a part of a name, and a name that matches exactly wins over the others. A write
    takes only a whole name (case does not matter): a partial match fails with its candidates, even
    when there is only one. More than one match fails with the candidates.
    """
    want = ref.casefold()
    rows = unique(rows)  # two rows of one conversation are one match
    exact = [x for x in rows if any(n.casefold() == want for n in names(x))]
    if len(exact) == 1:
        return exact[0]
    hits = exact or [x for x in rows if any(want in n.casefold() for n in names(x))]
    if not hits:
        return None
    if len(hits) > 1:
        raise CotillaError(f"{ref!r} is ambiguous:\n{candidates(hits)}")
    if write:
        raise CotillaError(
            f"no chat is titled {ref!r}; a write takes an id, an alias or the whole title:\n{candidates(hits)}"
        )
    return hits[0]


def find_chat(t: Teams, ref: str, write: bool = False, chats: list[dict] | None = None) -> dict:
    """The conversation `ref` names, as a row of `list_chats` ({"id", "title", "kind", ...}).

    `ref` is a conversation id, a message link, an alias or a title. An id (or a link or an alias of
    one) is taken as it is, without listing the chats, and its title is then None. A title is
    matched as `match_title` says. `chats`, a listing the caller already has, saves listing them
    again. When no recent chat matches, the channels of the user's teams are tried, by "Team /
    Channel" or by the channel's name, with the same rules: a channel nobody wrote in lately is not
    among the recent chats.
    """
    ref = parse_link(ref)[0] if is_link(ref) else load_aliases().get(ref, ref)
    if ref.startswith(("19:", "8:", "48:")):
        return {"id": ref, "title": None, "kind": kind({"id": ref})}
    chats = list_chats(t, 500) if chats is None else chats
    hit = match_title(ref, chats, write)
    if hit is None:
        hit = match_title(ref, channel_rows(t), write, lambda x: [x["title"], x["channel"]])
    if hit is None:
        raise CotillaError(f"no chat matches {ref!r}")
    return hit


def resolve(t: Teams, ref: str, write: bool = False) -> str:
    """The conversation id `ref` names; see `find_chat`."""
    return find_chat(t, ref, write)["id"]


def ago(days: float) -> str:
    """The time `days` before now, as the chat service writes it (UTC, with a Z)."""
    return utc(datetime.now(UTC) - timedelta(days=days))


def op_whoami() -> dict:
    return {k: skype().get(k) for k in ("name", "upn", "me", "chat")}


def op_chats(unread: bool = False, kind_: str | None = None, query: str | None = None, limit: int = 100) -> list[dict]:
    """The `limit` most recent chats that pass the filters, newest first.

    The filters come before the limit: with any of them, the CHATS_SCAN most recent conversations
    (or `limit`, when more) are read and filtered, and then the first `limit` are kept.
    """
    filtered = unread or kind_ or query
    chats = list_chats(Teams(), max(limit, CHATS_SCAN) if filtered else limit)
    if unread:
        chats = [x for x in chats if x["unread"]]
    if kind_:
        chats = [x for x in chats if x["kind"] == kind_]
    if query:
        chats = [x for x in chats if query.casefold() in x["title"].casefold()]
    return chats[:limit]


COMPACT = ("id", "from", "created", "kind", "text", "files", "reactions")  # the fields of a compact message
THREAD = ("postId", "replyCount")  # what a compact message of a channel keeps too, when it has them


def shorten(m: dict, compact: bool, max_chars: int | None) -> dict:
    """A message with only the COMPACT (and THREAD) fields when `compact`, and its text cut to `max_chars`."""
    thread = {k: m[k] for k in THREAD if m.get(k) is not None}
    out = {k: m[k] for k in COMPACT} | thread if compact else dict(m)
    text = out["text"] or ""
    if max_chars is not None and len(text) > max_chars:
        out["text"] = text[: max_chars - 1] + "…"
    return out


def op_history(
    chat: str,
    since: str | None = None,
    limit: int = 50,
    thread: str | None = None,
    include_deleted: bool = False,
    compact: bool = False,
    max_chars: int | None = None,
) -> dict:
    """The last `limit` messages people wrote in one conversation, and its calls, oldest first.

    Roster and topic events do not count towards `limit`: the history is read further back until
    `limit` messages are kept or it ends, and `more` says whether older ones remain. A deleted
    message is left out, or kept as "[deleted]" with `include_deleted`. With `compact`, a message
    keeps only the COMPACT and THREAD fields; with `max_chars`, its text is cut to that many
    characters, the last of them "…". In a channel's history (not a thread's), each post gets a
    `replyCount`: the replies to it among the messages read; a reply names its post in `postId`.
    """
    if max_chars is not None and max_chars < 1:
        raise CotillaError("max_chars must be at least 1")
    try:
        since = utc(start) if (start := instant(since)) else None
    except ValueError:
        raise CotillaError(f"since {since!r} is not an ISO date or time, such as 2026-10-01") from None
    t = Teams()
    cid = resolve(t, chat)
    kept: list[dict] = []
    raws: list[dict] = []
    more = False
    for n, raw in enumerate(t.pages(thread_id(cid, thread), since)):
        if n >= max(limit * HISTORY_SCAN, HISTORY_FLOOR):
            more = True  # a long run of events: stop reading rather than page through all of it
            break
        raws.append(raw)
        m = simplify_msg(raw, t.sk.get("me"), thread_id(cid, thread))
        if not chatty(m, include_deleted):
            continue
        if len(kept) >= limit:
            more = True
            break
        kept.append(m)
    remember(raws, t.sk.get("me"))
    if kind({"id": cid}) == "channel" and not thread:
        count_replies(kept)
    return {"id": cid, "messages": [shorten(m, compact, max_chars) for m in chronological(kept)], "more": more}


def count_replies(messages: list[dict]) -> None:
    """Give each channel post among `messages` its `replyCount`: how many of `messages` reply to it."""
    counts: dict[str, int] = {}
    for m in messages:
        if m["postId"] and m["postId"] != m["id"]:
            counts[m["postId"]] = counts.get(m["postId"], 0) + 1
    for m in messages:
        if not m["postId"] or m["postId"] == m["id"]:
            m["replyCount"] = counts.get(m["id"], 0)


def op_replies(chat: str, post: str, limit: int = 50, compact: bool = False, max_chars: int | None = None) -> dict:
    """The replies under one channel post (its id, a message's `postId` or `id`), oldest first; see op_history."""
    return op_history(chat, limit=limit, thread=post, compact=compact, max_chars=max_chars)


CATCHUP_CHATS = 300  # catchup looks for unread chats among this many of the most recent


def op_catchup(section: str | None = None, per_chat: int = 10, compact: bool = True) -> dict:
    """What arrived in each unread chat since the user last read it, in one call.

    {"chats", "skipped"}: each unread chat (newest first, of the CATCHUP_CHATS most recent) as
    {chatId, chat, kind, messages, more}, with the messages other people wrote after its read mark,
    oldest first, at most `per_chat` of them; `more` says that more are new. `section` keeps only the
    chats of the sidebar sections whose name contains it. Messages are compact unless `compact` is
    false. A chat that cannot be read is named in `skipped` as {chatId, chat, error}.
    """
    if per_chat < 1:
        raise CotillaError("per_chat must be at least 1")
    t = Teams()
    unread = [x for x in list_chats(t, CATCHUP_CHATS) if x["unread"]]
    if section:
        folders = [
            f
            for f in t.folders().get("conversationFolders", [])
            if section.casefold() in (f.get("name") or "").casefold()
        ]
        if not folders:
            raise CotillaError(f"no section matches {section!r}")
        ids = {i["conversationId"] for f in folders for i in f.get("conversationFolderItems") or []}
        unread = [x for x in unread if x["id"] in ids]
    me = t.sk.get("me")
    out, skipped = [], []
    seen: dict[str, str] = {}  # {MRI: name} of everyone whose message was read, for the name cache

    def read(x: dict) -> tuple[list[dict], bool, dict[str, str]]:
        read_at = datetime.fromtimestamp(x["readMs"] / 1000, UTC)
        new: list[dict] = []
        names: dict[str, str] = {}
        for raw in islice(t.pages(x["id"], utc(read_at)), SEARCH_DEPTH):
            names |= names_in([raw], me)
            m = simplify_msg(raw, me, x["id"])
            if not chatty(m) or m["mine"] or before(m["created"], read_at + timedelta(milliseconds=1)):
                continue
            if len(new) >= per_chat:
                return new, True, names
            new.append(m)
        return new, False, names

    for x, got in each_chat(unread, read):
        if isinstance(got, CotillaError):
            skipped.append({"chatId": x["id"], "chat": x["title"], "error": str(got)})
            continue
        new, more, names = got
        seen |= names
        rows = [shorten(m, compact, None) for m in chronological(new)]
        out.append({"chatId": x["id"], "chat": x["title"], "kind": x["kind"], "messages": rows, "more": more})
    remember_names(seen)
    return {"chats": out, "skipped": skipped}


def op_waiting(days: int = 7, ignore: tuple[str, ...] = ()) -> list[dict]:
    t = Teams()
    return waiting_from(list_chats(t, 400), ago(days), ignore)


def compact_hit(hit: dict, query: str) -> dict:
    """A search hit as a short row: where and when, its kind, and a snippet around the match."""
    keys = ("chat", "chatId", "id", "from", "created", "kind", "link")
    return {**{k: hit[k] for k in keys}, "snippet": snippet(hit["text"], query)}


def op_search(query: str, days: int = SEARCH_DAYS, chats: int = 50, limit: int = 30, full: bool = False) -> dict:
    """The chat service has no search endpoint: scan the history of recently active conversations.

    {"hits", "total", "truncated", "skipped"}. `hits` are the newest `limit` matches, newest first,
    at most max(limit // 3, 5) from one chat, each a compact row with a snippet around the match, or
    the whole message with `full`. `total` counts the matches found in the chats read, and
    `truncated` says that more matches exist than `hits` holds, or may exist in chats left unread
    because their last message is older than the oldest hit kept. A chat that cannot be read, one
    the user left or one still throttled after the retries, is skipped and named in `skipped` as
    {"chatId", "chat", "error"}, and the others are kept.
    """
    if limit < 1:
        raise CotillaError("limit must be at least 1")
    t = Teams()
    since = ago(days)
    start = instant(since) or datetime.now(UTC)
    per_chat = max(limit // 3, SEARCH_PER_CHAT)
    q, me = query.casefold(), t.sk.get("me")
    kept: list[dict] = []
    skipped: list[dict] = []
    seen: dict[str, str] = {}  # {MRI: name} of everyone whose message was read, to name the one-on-ones
    total, truncated = 0, False

    def read(x: dict) -> tuple[list[dict], dict[str, str]]:
        found: list[dict] = []
        names: dict[str, str] = {}
        for m in islice(t.pages(x["id"], since), SEARCH_DEPTH):
            names |= names_in([m], me)
            s = simplify_msg(m, me, x["id"])
            if chatty(s) and q in (s["text"] or "").casefold():
                found.append({"chat": x["title"], "chatId": x["id"], **s})
        return found, names

    # The chats are read ahead of this loop, which keeps the order and the cut of a sequential read:
    # a chat whose last message is older than the oldest hit kept is dropped as if never read.
    def stale(x: dict) -> bool:  # every match in it would be older than the oldest hit kept
        return len(kept) >= limit and before(x["last"], newest(kept, start)[limit - 1][0])

    for x, got in each_chat([x for x in list_chats(t, chats) if not before(x["last"], start)], read, stale):
        if stale(x):
            truncated = True
            continue
        if isinstance(got, CotillaError):
            skipped.append({"chatId": x["id"], "chat": x["title"], "error": str(got)})
            continue
        found, names = got
        seen |= names
        total += len(found)
        kept += [h for _, h in newest(found, start)[:per_chat]]
    remember_names(seen)
    hits = [h | {"chat": named(h["chatId"], h["chat"], me, seen)} for _, h in newest(kept, start)[:limit]]
    return {
        "hits": hits if full else [compact_hit(h, query) for h in hits],
        "total": total,
        "truncated": truncated or total > len(hits),
        "skipped": skipped,
    }


def newest(hits: list[dict], start: datetime) -> list[tuple[datetime, dict]]:
    """`hits` paired with their instants, newest first (an unreadable time counts as `start`)."""
    timed = [(instant(h["created"]) or start, h) for h in hits]
    return sorted(timed, key=lambda p: p[0], reverse=True)


def minutes_between(start: str | None, end: datetime) -> int | None:
    """Whole minutes from `start` (a chat service time) to `end`; None when `start` is unknown."""
    at = instant(start)
    return round((end - at).total_seconds() / 60) if at else None


def chat_calls(t: Teams, x: dict, since: str, seen: dict[str, str]) -> tuple[list[dict], list[dict]]:
    """(ongoing, ended): the calls of one chat that started, or ended, since `since`.

    The messages come newest first, so a call's end is read before its start: a start whose callId
    has no end is a call going on now. An end whose start is older than the messages read is still
    an ended call. The participants of each call message, and its sender, go into `seen`.
    """
    me = t.sk.get("me")
    starts: dict[str, dict] = {}
    ends: dict[str, dict] = {}
    for raw in islice(t.pages(x["id"], since), SEARCH_DEPTH):
        seen |= names_in([raw], me)
        if not (raw.get("messagetype") or "").startswith("Event/Call"):
            continue
        content = clean(raw.get("content") or "")
        info = call_info(content)
        seen |= call_names(content, me)
        if not info["callId"]:
            continue
        row = info | {"at": stamp(raw.get("originalarrivaltime") or raw.get("composetime")), "id": raw.get("id")}
        (ends if info["ended"] else starts).setdefault(info["callId"], row)
    chat = {"chatId": x["id"], "chat": named(x["id"], x["title"], me, seen), "kind": x["kind"]}
    now = datetime.now(UTC)
    ongoing = []
    for cid, s in starts.items():
        if cid in ends:
            continue
        at = s["startedAt"] or s["at"]
        ongoing.append(
            chat
            | {"callId": cid, "startedAt": at, "minutes": minutes_between(at, now)}
            | {"organizer": s["organizer"], "meetingType": s["meetingType"], "link": call_link(x["id"], s)}
        )
    done = []
    for cid, e in ends.items():
        s = starts.get(cid, {})
        ended_at = instant(e["at"])
        at = s.get("startedAt") or e["startedAt"] or s.get("at")
        if at is None and ended_at and e["seconds"] is not None:
            at = utc(ended_at - timedelta(seconds=e["seconds"]))
        done.append(
            chat
            | {"callId": cid, "startedAt": at, "endedAt": e["at"]}
            | {"minutes": round(e["seconds"] / 60) if e["seconds"] is not None else None}
            | {"participants": e["participants"], "organizer": e["organizer"] or s.get("organizer")}
            | {"meetingType": e["meetingType"] or s.get("meetingType"), "link": call_link(x["id"], s or e)}
        )
    return ongoing, done


def call_link(conv: str, row: dict) -> str | None:
    """The Teams link of a call's message, which opens its chat at the call."""
    return message_link(conv, row["id"]) if row.get("id") else None


CALLS_HOURS, CALLS_CHATS = 12, 50  # calls looks at the chats active in this many hours, at most this many


def op_calls(hours: float = CALLS_HOURS, chats: int = CALLS_CHATS, ended: bool = False) -> dict:
    """The Teams calls going on now in the `chats` most recent conversations active in the last `hours`.

    {"ongoing", "ended", "skipped"}. A call is going on when its chat holds its callStarted message
    and no callEnded message with the same callId; it is found only when it started in the window.
    Each ongoing call is {chatId, chat, kind, callId, startedAt, minutes, organizer, meetingType,
    link}: `startedAt` is its conversationStartTime, else the arrival of its start message (UTC),
    `minutes` how long it has run, and `link` opens the chat at the call. With `ended`, `ended`
    lists the calls that ended in the window too, each with `endedAt`, `minutes` (its duration) and
    `participants` (display names); otherwise it is empty. Both are newest first. A chat that cannot
    be read is skipped and named in `skipped` as {chatId, chat, error}.
    """
    if hours <= 0:
        raise CotillaError("hours must be more than 0")
    if chats < 1:
        raise CotillaError("chats must be at least 1")
    t = Teams()
    since = ago(hours / 24)
    start = instant(since) or datetime.now(UTC)
    ongoing: list[dict] = []
    done: list[dict] = []
    skipped: list[dict] = []
    seen: dict[str, str] = {}  # {MRI: name} of the senders and participants read, for the name cache

    def read(x: dict) -> tuple[list[dict], list[dict], dict[str, str]]:
        names: dict[str, str] = {}
        now, then = chat_calls(t, x, since, names)
        return now, then, names

    titles: dict[str, str] = {}
    for x, got in each_chat([x for x in list_chats(t, chats) if not before(x["last"], start)], read):
        if isinstance(got, CotillaError):
            skipped.append({"chatId": x["id"], "chat": x["title"], "error": str(got)})
            continue
        ongoing += got[0]
        done += got[1]
        seen |= got[2]
        titles[x["id"]] = x["title"]
    remember_names(seen)
    me = t.sk.get("me")  # a one-on-one is named from every chat read, as a sequential read would
    ongoing = [c | {"chat": named(c["chatId"], titles[c["chatId"]], me, seen)} for c in ongoing]
    done = [c | {"chat": named(c["chatId"], titles[c["chatId"]], me, seen)} for c in done]
    return {
        "ongoing": sorted(ongoing, key=lambda c: c["startedAt"] or "", reverse=True),
        "ended": sorted(done, key=lambda c: c["endedAt"] or "", reverse=True) if ended else [],
        "skipped": skipped,
    }


CALENDAR_DAYS = 1  # calendar lists this many days unless asked for more
SERIES = frozenset({"Occurrence", "Exception"})  # the eventTypes of one occurrence of a series


def calendar_row(ev: dict) -> dict:
    """One event of the Teams calendar as cotilla returns it: times in UTC, a Teams join link if any."""
    return {
        "subject": ev.get("subject") or "",
        "start": stamp(ev.get("startTime")),
        "end": stamp(ev.get("endTime")),
        "organizer": ev.get("organizerName") or ev.get("organizerAddress"),
        "response": ev.get("myResponseType"),
        "showAs": ev.get("showAs"),
        "cancelled": bool(ev.get("isCancelled")),
        "recurring": ev.get("eventType") in SERIES,
        "online": bool(ev.get("isOnlineMeeting")),
        "joinUrl": ev.get("skypeTeamsMeetingUrl") or None,
        "location": ev.get("location") or None,
    }


def local_midnight(day: date) -> datetime:
    """The start of `day` in the local time zone."""
    return datetime(day.year, day.month, day.day).astimezone()


def op_calendar(day: str | None = None, days: int = CALENDAR_DAYS) -> dict:
    """The user's Teams calendar for `days` days from the local start of `day` (YYYY-MM-DD, default today).

    {"from", "to", "events"}: the window in UTC, and each event that overlaps it, by start time, as
    `calendar_row` makes it. A cancelled meeting stays in the list with `cancelled` true.
    """
    if days < 1:
        raise CotillaError("days must be at least 1")
    try:
        first = datetime.fromisoformat(day).date() if day else datetime.now().astimezone().date()
    except ValueError as e:
        raise CotillaError(f"day must be a date such as 2026-12-08, not {day!r}") from e
    start, end = local_midnight(first), local_midnight(first + timedelta(days=days))
    events = [calendar_row(ev) for ev in Teams().calendar(utc(start), utc(end))]
    return {"from": utc(start), "to": utc(end), "events": sorted(events, key=lambda e: e["start"] or "")}


FEED = "48:notifications"  # the activity feed: one item per mention, reply or reaction
ACTIVITIES = ("mention", "reply", "reaction")  # the kinds of activity, each named in the types it covers
MENTIONS_ONLY = ("mention",)  # what mentions returns unless asked for more


def activity_kind(activity_type: str) -> str | None:
    """The kind of an activity feed type, such as "reaction" for reactionInChat; None for another type."""
    folded = activity_type.casefold()
    return next((a for a in ACTIVITIES if a in folded), None)


def feed_row(raw: dict) -> dict | None:
    """An activity feed item as a mentions row, or None when it is not a mention, reply or reaction.

    The item's `properties.activity` (an object, or one as JSON) names the activity's type and the
    message it points at. Its shape comes from the Teams web client, not from a live check.
    """
    activity = (raw.get("properties") or {}).get("activity")
    if isinstance(activity, str):
        try:
            activity = json.loads(activity)
        except ValueError:
            return None
    if not isinstance(activity, dict):
        return None
    what = str(activity.get("activityType") or "")
    label = activity_kind(what)
    if label is None:
        return None
    chat, message = activity.get("sourceThreadId"), activity.get("sourceMessageId")
    if not chat or not message:
        return None
    message, post = str(message), activity.get("sourceReplyChainId")
    return {
        "kind": label,
        "activity": what,
        "chat": activity.get("sourceThreadTopic"),
        "chatId": chat,
        "id": message,
        "from": activity.get("sourceUserImDisplayName") or None,  # the item's own sender is the feed
        "created": stamp(activity.get("activityTimestamp") or raw.get("originalarrivaltime")),
        "text": snippet(clean(str(activity.get("messagePreview") or "")), ""),
        "link": message_link(chat, message, str(post) if post else None),
    }


def feed_mentions(t: Teams, since: str) -> list[dict]:
    """The mentions, replies and reactions of the activity feed since `since`. Experimental.

    The feed names no one-on-one: in one, whoever mentioned, replied or reacted is the other member,
    so a one-on-one takes the name of the person who acted in it.
    """
    me = t.sk.get("me")
    rows = [r for r in (feed_row(raw) for raw in islice(t.pages(FEED, since), SEARCH_DEPTH)) if r]
    names = {o: r["from"] for r in rows if r["from"] and (o := other_member(r["chatId"], me))}
    remember_names(names)
    return [r | {"chat": named(r["chatId"], r["chat"], me, names)} for r in rows]


def scan_mentions(t: Teams, since: str, chats: int, skipped: list[dict]) -> list[dict]:
    """The messages that @mention the user in the `chats` most recently active conversations since `since`."""
    start = instant(since) or datetime.now(UTC)
    me, rows = t.sk.get("me"), []
    seen: dict[str, str] = {}  # {MRI: name} of everyone whose message was read, for the name cache

    def read(x: dict) -> tuple[list[dict], dict[str, str]]:
        found, names = [], {}
        for raw in islice(t.pages(x["id"], since), SEARCH_DEPTH):
            sender = names_in([raw], me)
            names |= sender
            m = simplify_msg(raw, me, x["id"])
            if m["mentionsMe"] and not m["mine"] and chatty(m):
                row = {"kind": "mention", "chat": named(x["id"], x["title"], me, sender)}
                row |= {"chatId": x["id"]}
                row |= {k: m[k] for k in ("id", "from", "created", "link")}
                found.append(row | {"text": snippet(m["text"], "")})
        return found, names

    for x, got in each_chat([x for x in list_chats(t, chats) if not before(x["last"], start)], read):
        if isinstance(got, CotillaError):
            skipped.append({"chatId": x["id"], "chat": x["title"], "error": str(got)})
            continue
        rows += got[0]
        seen |= got[1]
    remember_names(seen)
    return rows


def op_mentions(days: int = 7, chats: int = 50, limit: int = 30, kinds: tuple[str, ...] = MENTIONS_ONLY) -> dict:
    """Who mentioned the user (and, from the feed, who replied or reacted when `kinds` asks), newest first.

    {"mentions", "source", "truncated", "skipped"}. With COTILLA_EXPERIMENTAL the rows come from the
    activity feed (`source` "feed"); without it, or when the feed cannot be read, from a scan of the
    `chats` most recently active conversations for messages that @mention the user (`source` "scan").
    Each row is {kind, chat, chatId, id, from, created, text, link}; `text` is the start of the message
    and `kind` is mention, reply or reaction. `kinds` keeps only the rows of those kinds: mentions
    alone by default. A feed row also names its feed type in `activity`, such as reactionInChat.
    """
    if limit < 1:
        raise CotillaError("limit must be at least 1")
    if not kinds or not set(kinds) <= set(ACTIVITIES):
        raise CotillaError(f"kinds must be some of {', '.join(ACTIVITIES)}")
    t = Teams()
    since = ago(days)
    skipped: list[dict] = []
    rows, source = None, "scan"
    if config.EXPERIMENTAL:
        try:
            rows, source = feed_mentions(t, since), "feed"
        except CotillaError as e:
            skipped.append({"chatId": FEED, "chat": "activity feed", "error": str(e)})
    if rows is None:
        rows = scan_mentions(t, since, chats, skipped)
    start = instant(since) or datetime.now(UTC)
    rows = [r for _, r in newest(rows, start) if r["kind"] in kinds]
    return {"mentions": rows[:limit], "source": source, "truncated": len(rows) > limit, "skipped": skipped}


def op_sections(name: str | None = None, with_chats: bool = False) -> list[dict]:
    t = Teams()
    fs = t.folders().get("conversationFolders", [])
    if name:
        fs = [f for f in fs if name.casefold() in (f.get("name") or "").casefold()]
    titles = {x["id"]: x for x in list_chats(t, 500)} if with_chats else {}
    out = []
    for f in fs:
        items = [i["conversationId"] for i in f.get("conversationFolderItems", [])]
        row = {"id": f["id"], "name": f.get("name"), "type": f.get("folderType"), "count": len(items)}
        if with_chats:
            row["chats"] = [titles.get(i) or {"id": i} for i in items]
        out.append(row)
    return out


MENTION_PAGE = 200  # how many of a chat's newest messages are read for the names a mention may take


def resolve_mentions(t: Teams, text: str, conv: str | None, raw_html: bool = False) -> list[dict]:
    """[{name, mri}] for each @[...] of `text` (markdown), in order; none for `raw_html`.

    @[Label](id) names a person by object id or MRI, and keeps the label. @[Name] must be the whole
    name (in any case) of exactly one person cotilla knows: from the name cache, or from the newest
    MENTION_PAGE messages of `conv`. When `conv` is a chat or a group, the person must also be one
    of its members; a channel's thread does not list its team's members, so there the name alone
    counts. A name nobody or several people have stops with the candidates, as a chat title does.
    """
    refs = [] if raw_html else mention_refs(text)
    if not refs:
        return []
    me = t.sk.get("me")
    names = load_names()
    members: set[str] | None = None
    if conv and any(target is None for _, target in refs):  # a mention by id needs no roster and no names
        if not conv.endswith("@thread.tacv2"):
            members = set(t.members(conv))
        names |= remember(list(islice(t.pages(conv, None), MENTION_PAGE)), me)
    pool = {m: n for m, n in names.items() if members is None or m in members}
    out = []
    for label, target in refs:
        if target:
            out.append({"name": label, "mri": mri_of(target)})
            continue
        hits = sorted((n, m) for m, n in pool.items() if n.casefold() == label.casefold())
        if not hits:
            where = "of the chat " if members is not None else ""
            raise CotillaError(
                f"no member {where}is named {label!r} as far as cotilla knows: write @[{label}](<object id>)"
            )
        if len(hits) > 1:
            listed = "\n".join(f"  {m}  {n}" for n, m in hits)
            raise CotillaError(f"@[{label}] is ambiguous; write @[{label}](<object id>) with one of:\n{listed}")
        out.append({"name": hits[0][0], "mri": hits[0][1]})
    return out


def mention_props(mentions: list[dict]) -> dict:
    """The message properties that make `mentions` notify their people; none without mentions."""
    return {"mentions": mentions_property(mentions)} if mentions else {}


def op_send(
    chat: str,
    text: str,
    yes: bool = False,
    raw_html: bool = False,
    thread: str | None = None,
    images: list[str] | None = None,
    confirm: str | None = None,
    upload_dir: Path | None = None,
    reply_to: str | None = None,
    files: list[str] | None = None,
) -> dict:
    """Send text, PNG or JPEG files shown inline below it, and files attached to it (each read whole
    and uploaded only when yes).

    A file goes to the user's OneDrive, in the folder the Teams client uses for chat files, with a
    view link for everyone in the organisation, and the message names it as the Teams client does;
    a channel keeps its files in its team's SharePoint, so files go only to a chat.
    `reply_to`, a message id of the chat, quotes that message above the text, as the Teams client's
    Reply does; in a channel, a reply goes under its post with `thread` instead. The dry run returns
    the target, its title and kind, the quoted message as `replyTo`, and a `confirm` token; a
    confirmed call that passes `confirm` is refused when its target or content no longer matches
    that preview. With `upload_dir`, every image and file must come from that folder.
    """
    pics: list[tuple[str, bytes, str, str, int, int]] = []
    for p in images or []:
        data, mark = load_image(p, whole=yes, root=upload_dir)
        pics.append((p, data, mark, *image_info(data)))
    docs: list[tuple[str, bytes, str, int]] = []
    for p in files or []:
        data, mark = load_local(p, whole=yes, root=upload_dir, limit=MAX_FILE, what="file")
        docs.append((p, data, mark, int(mark.split(":", 1)[0])))
    t = Teams()
    x = target_of(t, chat)
    if docs and x["kind"] == "channel":
        raise CotillaError("files go only to a chat: a channel keeps its files in its team's SharePoint")
    target = thread_id(x["id"], thread)
    mentions = resolve_mentions(t, text, x["id"], raw_html)
    content = body_html(text, raw_html, mentions or None)
    props: dict[str, Any] = mention_props(mentions)
    replied = None
    if reply_to:
        quoted = quotable(t, x, reply_to)
        content = reply_quote(quoted) + content
        props["qtdMsgs"] = quoted_property(quoted)
        replied = {"id": quoted["id"], "from": quoted["from"], "text": snippet(quoted["text"], "")}
    shown = [{"path": p, "type": ct, "width": w, "height": h} for p, _, _, ct, w, h in pics]
    attached = [{"path": p, "name": Path(p).name, "bytes": size} for p, _, _, size in docs]
    marks = [f"{p}|{mark}" for p, _, mark, *_ in pics]
    marks += [f"file:{p}|{mark}" for p, _, mark, _ in docs]
    token = confirm_token("send", target, content, *marks, *(m["mri"] for m in mentions))
    out = {"to": target, "title": x["title"], "kind": x["kind"], "images": shown, "files": attached}
    out |= {"replyTo": replied, "mentions": mentions}
    if not yes:
        return {"dryRun": True, **out, "html": content, "confirm": token}
    check_confirm(confirm, token)
    for p, data, _, ct, w, h in pics:
        url = t.ams_upload(x["id"], data, ct, "pish/image", "imgpsh", "imgo")
        content += img_tag(url, w, h, Path(p).stem)
    if docs:
        props["files"] = json.dumps([t.share_file(Path(p).name, data) for p, data, _, _ in docs])
    t.send(target, content, props=props or None)
    return {"dryRun": False, **out}


def op_members(chat: str) -> dict:
    """{"id", "title", "partial", "members"}: who is in a conversation, by name, as {name, mri, me}.

    The chat service lists ids only. A name comes from the name cache or from the newest MENTION_PAGE
    messages of the chat, and is None for a person who wrote in no message cotilla read. A channel's
    thread lists only a few of its team's members, which `partial` says.
    """
    t = Teams()
    x = find_chat(t, chat)
    me = t.sk.get("me")
    mris = t.members(x["id"])
    names = load_names()
    if any(m != me and m not in names for m in mris):
        names |= remember(list(islice(t.pages(x["id"], None), MENTION_PAGE)), me)
    called = sorted(
        ((t.sk.get("name") if m == me else names.get(m), m) for m in mris),
        key=lambda x: (x[0] is None, (x[0] or "").casefold()),
    )
    rows = [{"name": name, "mri": m, "me": m == me} for name, m in called]
    return {"id": x["id"], "title": x["title"], "partial": x["kind"] == "channel", "members": rows}


def quotable(t: Teams, x: dict, message: str) -> dict:
    """The message of chat `x` (a target_of row) that a reply quotes; a CotillaError for a channel's
    or for a message that is deleted or is not one people wrote."""
    if x["kind"] == "channel":
        raise CotillaError("a channel takes no quoted reply: reply under the post with thread instead")
    m = find_message(t, x["id"], message)
    if m["deleted"] or not chatty(m) or m["kind"] == "call":
        raise CotillaError(f"message {message} cannot be quoted: it is deleted, a call or an event")
    return m


MESSAGE_DEPTH = 500  # how far back a message is looked for when it cannot be fetched by its id


def find_message(t: Teams, conv: str, message: str, depth: int = MESSAGE_DEPTH) -> dict:
    """One message of `conv` as a row; see `find_raw`."""
    return simplify_msg(find_raw(t, conv, message, depth), t.sk.get("me"), conv)


def find_raw(t: Teams, conv: str, message: str, depth: int = MESSAGE_DEPTH) -> dict:
    """One message of `conv` as the chat service gives it: fetched by its id with COTILLA_EXPERIMENTAL,
    else (or when that fails) found among the last `depth` messages."""
    me = t.sk.get("me")
    if config.EXPERIMENTAL:
        try:
            raw = t.message(conv, message)
        except CotillaError:
            pass  # the route is unproven: fall back to the scan
        else:
            remember([raw], me)
            return raw
    for m in islice(t.pages(conv, None), depth):
        if m.get("id") == message:
            remember([m], me)
            return m
    raise CotillaError(f"no message {message} among the last {depth} of {conv}")


MAX_CONTEXT = 50  # the most messages get shows on each side of the one asked for


def op_get(chat: str, message: str | None = None, context: int = 0) -> dict:
    """One message, by a chat and its id or by its Teams link, with `context` messages on each side.

    {"id", "message", "before", "after"}: `before` holds the older neighbours and `after` the newer
    ones, both oldest first by arrival time. A channel reply's neighbours are those of its thread.
    """
    if not 0 <= context <= MAX_CONTEXT:
        raise CotillaError(f"context must be between 0 and {MAX_CONTEXT}")
    parent = None
    if is_link(chat):
        _, linked, parent = parse_link(chat)
        message = message or linked
    if not message:
        raise CotillaError("give a message id, or a message link as the chat")
    t = Teams()
    cid = resolve(t, chat)
    if not context:
        return {"id": cid, "message": find_message(t, cid, message), "before": [], "after": []}
    conv, me = thread_id(cid, parent), t.sk.get("me")
    newer: list[dict] = []  # newest first
    older: list[dict] = []  # newest first
    found = None
    raws: list[dict] = []
    for raw in islice(t.pages(conv, None), MESSAGE_DEPTH):
        raws.append(raw)
        m = simplify_msg(raw, me, conv)
        if found is None and m["id"] == message:
            found = m
        elif chatty(m):
            (newer if found is None else older).append(m)
            if len(older) >= context:
                break
    remember(raws, me)
    if found is None:
        raise CotillaError(f"no message {message} among the last {MESSAGE_DEPTH} of {conv}")
    # the listing is not always in arrival order: place the neighbours around the message by their times
    around = chronological([*newer, found, *older])
    at = around.index(found)
    return {"id": cid, "message": found, "before": around[:at][-context:], "after": around[at + 1 :][:context]}


FULL_VIEW, SMALL_VIEW = "imgpsh_fullsize_anim", "imgo"  # an inline image as sent, and a small JPEG of it


def fetch_image(t: Teams, url: str, views: list[str], max_bytes: int | None) -> tuple[bytes, str, str]:
    """(bytes, content type, view) of the first of `views` of an inline image that can be read and is
    at most `max_bytes`; the last view is taken whatever its size, and its error is the one raised."""
    *first, (last, at_last) = [(view, ams_view(url, view)) for view in views]  # off the media store: refused
    for view, at in first:
        try:
            data, declared = t.ams_get(at)
        except CotillaError:
            continue
        if max_bytes is None or len(data) <= max_bytes:
            return data, image_type(data, declared), view
    data, declared = t.ams_get(at_last)
    return data, image_type(data, declared), last


def op_image(
    chat: str, message: str | None = None, index: int | None = None, small: bool = False, max_bytes: int | None = None
) -> dict:
    """The inline images of one message, downloaded from the Teams media store (AMS).

    `chat` and `message` name the message as `op_get` takes them, a Teams message link included.
    {"id", "message", "from", "created", "link", "count", "images"}: `count` is how many images the
    message has, and `images` holds each one asked for (all, or the `index`th, from 1) as {index,
    type, bytes, view, data}. Each image is its full size, or the small JPEG preview with `small`,
    or when the full size cannot be read or is over `max_bytes`. A file attached to a message lives
    in SharePoint, which cotilla does not read.
    """
    parent = None
    if is_link(chat):
        _, linked, parent = parse_link(chat)
        message = message or linked
    if not message:
        raise CotillaError("give a message id, or a message link as the chat")
    t = Teams()
    cid = resolve(t, chat)
    m = find_message(t, thread_id(cid, parent) if parent else cid, message)
    urls = m["images"]
    if not urls:
        files = ", ".join(filter(None, m["files"]))
        attached = f"; its files ({files}) are in SharePoint, which cotilla does not read" if files else ""
        raise CotillaError(f"message {message} has no inline image{attached}")
    if index is not None and not 1 <= index <= len(urls):
        raise CotillaError(f"index must be between 1 and {len(urls)}: the message has {len(urls)} image(s)")
    picked = [index] if index is not None else range(1, len(urls) + 1)
    views = [SMALL_VIEW] if small else [FULL_VIEW, SMALL_VIEW]
    images = []
    for i in picked:
        data, ctype, view = fetch_image(t, urls[i - 1], views, max_bytes)
        images.append({"index": i, "type": ctype, "bytes": len(data), "view": view, "data": data})
    keys = ("from", "created", "link")
    return {"id": cid, "message": message, **{k: m[k] for k in keys}, "count": len(urls), "images": images}


def op_react(
    chat: str, message: str, emoji: str = "like", remove: bool = False, yes: bool = False, confirm: str | None = None
) -> dict:
    """React to one message as the user (or take the reaction back). A dry run unless yes; see op_send."""
    t = Teams()
    x = target_of(t, chat)
    cid = x["id"]
    key = reaction_key(emoji)
    m = find_message(t, cid, message)
    out = {
        "chat": cid,
        "title": named(cid, x["title"], t.sk.get("me"), load_names()),
        "kind": x["kind"],
        "message": message,
        "from": m["from"],
        "text": (m["text"] or "")[:300],
        "reaction": key,
        "remove": remove,
    }
    token = confirm_token("react", cid, message, key, remove)
    if not yes:
        return {"dryRun": True, **out, "confirm": token}
    check_confirm(confirm, token)
    t.react(cid, message, key, remove)
    return {"dryRun": False, **out}


def own_message(t: Teams, cid: str, message: str, verb: str) -> tuple[dict, dict]:
    """One of the user's own messages in `cid`, which they may edit or delete, as a row and as the
    chat service gives it; else a CotillaError."""
    raw = find_raw(t, cid, message)
    m = simplify_msg(raw, t.sk.get("me"), cid)
    if not m["mine"]:
        raise CotillaError(f"message {message} is from {m['from']}: you can {verb} only your own messages")
    if m["deleted"]:
        raise CotillaError(f"message {message} is already deleted")
    return m, raw


def op_edit(
    chat: str, message: str, text: str, yes: bool = False, raw_html: bool = False, confirm: str | None = None
) -> dict:
    """Replace the text of one of the user's own messages with markdown (or `raw_html`).

    Only the text changes. An edit sends the whole message again, so the quoted message, the inline
    images, the files and the subject it had go out with the new text, and `keeps` names them.
    Everyone in the chat sees the change: a dry run unless yes; see op_send.
    """
    t = Teams()
    x = target_of(t, chat)
    cid = x["id"]
    m, raw = own_message(t, cid, message, "edit")
    mentions = resolve_mentions(t, text, cid, raw_html)
    kept = besides_text(raw)
    content = kept.quote + body_html(text, raw_html, mentions or None) + "".join(kept.images)
    props = kept.props | mention_props(mentions)
    out = {"chat": cid, "title": x["title"], "kind": x["kind"], "message": message, "was": (m["text"] or "")[:300]}
    out["mentions"] = mentions
    out["keeps"] = {"quote": bool(kept.quote), "images": len(kept.images), "files": m["files"]}
    token = confirm_token("edit", cid, message, content, json.dumps(props, sort_keys=True))
    if not yes:
        return {"dryRun": True, **out, "html": content, "confirm": token}
    check_confirm(confirm, token)
    t.edit(cid, message, content, props or None)
    return {"dryRun": False, **out}


def op_delete(chat: str, message: str, yes: bool = False, confirm: str | None = None) -> dict:
    """Delete one of the user's own messages. It cannot be undone from cotilla.

    A dry run unless yes; see op_send.
    """
    t = Teams()
    x = target_of(t, chat)
    cid = x["id"]
    m, _ = own_message(t, cid, message, "delete")
    out = {"chat": cid, "title": x["title"], "kind": x["kind"], "message": message, "text": (m["text"] or "")[:300]}
    token = confirm_token("delete", cid, message)
    if not yes:
        return {"dryRun": True, **out, "confirm": token}
    check_confirm(confirm, token)
    t.delete(cid, message)
    return {"dryRun": False, **out}


def op_open_chat(user: str, yes: bool = False, confirm: str | None = None) -> dict:
    """The one-on-one chat with a person (object id or MRI), created when missing; sends nothing.

    Creating it is visible to that person, so it is a dry run unless yes; see op_send.
    """
    mri = mri_of(user)
    token = confirm_token("open_chat", mri)
    if not yes:
        return {"dryRun": True, "user": mri, "confirm": token}
    check_confirm(confirm, token)
    return {"dryRun": False, "user": mri, "id": Teams().create_chat(mri)}


RING_SECONDS = (5, 60)  # the shortest and longest a call rings before it gives up
TALK_SECONDS = (5, 600)  # the same for how long a call without audio stays open once answered


def op_call(
    chat: str,
    audio: str | None = None,
    ring: int = 30,
    talk: int = 60,
    yes: bool = False,
    confirm: str | None = None,
    upload_dir: Path | None = None,
    headless: bool = True,
) -> dict:
    """Ring the other person of a one-on-one through Teams web, and play a WAV file once they answer.

    The phone of that person rings as a call from the user: a dry run unless yes; see op_send. The
    `confirm` token covers the chat, the audio file's print and the times.
    """
    from cotilla import call  # noqa: PLC0415 - its browser is an optional dependency

    lo, hi = RING_SECONDS
    if not lo <= ring <= hi:
        raise CotillaError(f"ring is {ring} s; it must be from {lo} to {hi} s")
    lo, hi = TALK_SECONDS
    if not lo <= talk <= hi:
        raise CotillaError(f"talk is {talk} s; it must be from {lo} to {hi} s")
    t = Teams()
    x = target_of(t, chat)
    if x["kind"] != "oneOnOne":
        raise CotillaError(f"{_named(x)} is a {x['kind']} conversation; a call rings only a one-on-one")
    info = call.audio_info(audio, upload_dir) if audio else None
    out = {"chat": x["id"], "title": x["title"], "audio": info, "ring": ring, "talk": None if info else talk}
    token = confirm_token("call", x["id"], info["print"] if info else None, ring, talk)
    if not yes:
        return {"dryRun": True, **out, "confirm": token}
    check_confirm(confirm, token)
    me = t.sk.get("me")
    if not me:
        raise CotillaError("the login names no account: run `cotilla login`")
    result = call.ring(x["id"], x["title"], me, info["file"] if info else None, ring, talk, headless=headless)
    return {"dryRun": False, **out, **result}


def op_call_login() -> dict:
    """Sign in to Teams web once in cotilla's browser profile, as the account of cotilla's own login."""
    from cotilla import call  # noqa: PLC0415 - its browser is an optional dependency

    return call.browser_login(Teams().sk.get("me"))


def _named(x: dict) -> str:
    return f"{x['title']} ({x['id']})" if x.get("title") else x["id"]


def op_picture(
    chat: str, file: str, yes: bool = False, confirm: str | None = None, upload_dir: Path | None = None
) -> dict:
    """Set a group chat's picture (the user must be its admin). Everyone sees it: a dry run unless yes;
    see op_send."""
    data, mark = load_image(file, whole=yes, root=upload_dir)
    ctype, w, h = image_info(data)
    t = Teams()
    x = target_of(t, chat)
    cid = x["id"]
    out = {"chat": cid, "title": x["title"], "kind": x["kind"], "file": file, "type": ctype, "width": w, "height": h}
    token = confirm_token("picture", cid, file, mark)
    if not yes:
        return {"dryRun": True, **out, "confirm": token}
    check_confirm(confirm, token)
    url = t.ams_upload(cid, data, ctype, "avatar/group", "avatar", "avatar_fullsize")
    t.set_picture(cid, url)
    return {"dryRun": False, **out, "url": url}


def op_rename(chat: str, name: str, yes: bool = False, confirm: str | None = None) -> dict:
    """Set the name of a group or meeting chat. Everyone sees it: a dry run unless yes; see op_send."""
    name = " ".join(name.split())
    if not name:
        raise CotillaError("the new name is empty")
    t = Teams()
    x = target_of(t, chat)
    if x["kind"] not in {"group", "meeting"}:
        raise CotillaError(f"only a group or a meeting chat has a name to change, not a {x['kind']}")
    out = {"chat": x["id"], "title": x["title"], "kind": x["kind"], "name": name}
    token = confirm_token("rename", x["id"], name)
    if not yes:
        return {"dryRun": True, **out, "confirm": token}
    check_confirm(confirm, token)
    t.set_topic(x["id"], name)
    return {"dryRun": False, **out}


def op_groups() -> dict[str, list[str]]:
    return load_groups()


def op_broadcast(
    group: str,
    text: str,
    yes: bool = False,
    subject: str | None = None,
    raw_html: bool = False,
    confirm: str | None = None,
) -> dict:
    """Send one message to every chat and channel of a group. One failure does not stop the others.

    A chat the group names twice, by its title and by its id for example, gets the message once: the
    second reference carries `sameAs`, the first one.
    A dry run unless yes; its `confirm` token covers the group, the text, the subject and every target.
    """
    groups = load_groups()
    if group not in groups:
        raise CotillaError(f"no group {group!r}; groups: {', '.join(sorted(groups)) or 'none'} ({config.GROUPS})")
    t = Teams()
    mentions = resolve_mentions(t, text, None, raw_html)  # by the name cache: one text goes to every chat
    content = body_html(text, raw_html, mentions or None)
    targets: list[dict[str, Any]] = []
    first: dict[str, str] = {}  # chat id -> the reference that names it first
    for ref in groups[group]:
        try:
            cid = resolve(t, ref, write=True)
        except CotillaError as e:
            targets.append({"ref": ref, "id": None, "error": str(e)})
            continue
        targets.append({"ref": ref, "id": cid, **({"sameAs": first[cid]} if cid in first else {})})
        first.setdefault(cid, ref)
    mris = (m["mri"] for m in mentions)
    token = confirm_token("broadcast", group, subject, content, *(x["id"] for x in targets), *mris)
    if not yes:
        return {
            "dryRun": True,
            "group": group,
            "subject": subject,
            "html": content,
            "mentions": mentions,
            "targets": targets,
            "confirm": token,
        }
    check_confirm(confirm, token)
    props = mention_props(mentions) or None
    for x in targets:
        if x["id"] is None or "sameAs" in x:
            continue
        try:
            t.send(x["id"], content, subject, props)
            x["sent"] = True
        except CotillaError as e:
            x["sent"], x["error"] = False, str(e)
    return {"dryRun": False, "group": group, "targets": targets}


def ms_of(ts: str | None) -> int:
    """A chat service time in milliseconds since the epoch, as a read mark writes it; 0 when unknown."""
    at = instant(ts)
    return int(at.timestamp() * 1000) if at else 0


def op_read(chats: list[str], until: str | None = None, unread: bool = False) -> dict:
    """Mark conversations read up to their last message, or up to one message, or unread.

    {"read": [ids], "upTo": {id: message id or None}, "skipped": [...]}. A chat is read from the 500
    most recent conversations, listed once; one outside them, or one with no message, is skipped and
    named as {"ref", "chatId", "reason"}. Both of these are experimental (COTILLA_EXPERIMENTAL):
    `until`, a message id of the one chat given, marks it read up to that message and no further, so
    what arrived later stays unread; `unread` moves the mark to just before the last message, which
    brings the chat's unread badge back (`upTo` is then the message now marked, None for none).
    """
    if until or unread:
        config.require_experimental("read with until or unread")
    if until and unread:
        raise CotillaError("give until or unread, not both")
    if until and len(chats) != 1:
        raise CotillaError("until names a message of one chat: give exactly one chat")
    t = Teams()
    listed = list_chats(t, 500)
    known = {x["id"]: x for x in listed}
    done, upto, skipped = [], {}, []
    now = int(time.time() * 1000)
    for ref in chats:
        cid = find_chat(t, ref, chats=listed)["id"]
        x = known.get(cid)
        if not x or not x["lastId"]:
            reason = "no message to mark read" if x else "not among the 500 most recent chats"
            skipped.append({"ref": ref, "chatId": cid, "reason": reason})
            continue
        if until:
            at = ms_of(find_message(t, cid, until)["created"])
            horizon, upto[cid] = f"{at};{at};{until}", until
        elif unread:
            prev = next(islice(t.pages(cid, None), 1, 2), None)
            if prev:
                at = ms_of(prev.get("originalarrivaltime"))
                horizon, upto[cid] = f"{at};{at};{prev['id']}", prev["id"]
            else:
                horizon, upto[cid] = "0;0;0", None
        else:
            horizon, upto[cid] = f"{x['lastMs']};{now};{x['lastId']}", x["lastId"]
        t.set_property(cid, "consumptionhorizon", horizon)
        done.append(cid)
    return {"read": done, "upTo": upto, "skipped": skipped}


def op_section(name: str | None = None, chats: list[str] | None = None, order: list[str] | None = None) -> list[str]:
    """Create a section (when missing) and move chats into it, or order the sections."""
    t = Teams()

    def state() -> tuple[dict, dict, list[str]]:
        d = t.folders()
        names, where = {}, {}
        for f in d["conversationFolders"]:
            if f["folderType"] in ("UserCreated", "Favorites"):
                names[f["name"]] = f["id"]
                for it in f.get("conversationFolderItems") or []:
                    where.setdefault(it["conversationId"], []).append(f["id"])
        return names, where, d["conversationFolderOrder"]

    names, where, current = state()
    log: list[str] = []
    if order:
        missing = [n for n in order if n not in names]
        if missing:
            raise CotillaError(f"no section named {missing}")
        t.folder_actions([{"action": "ReorderFolders", "newFoldersOrder": reorder(current, [names[n] for n in order])}])
        return [f"order: {', '.join(order)}"]
    if not name or not chats:
        raise CotillaError("give a section name and at least one chat, or an order")
    ids = [resolve(t, c) for c in chats]
    if name not in names:
        first = ids.pop(0)
        acts = [{"action": "AddFolder", "itemId": first}]
        acts += [{"action": "RemoveItem", "folderId": f, "itemId": first} for f in where.get(first, [])]
        t.folder_actions(acts, folderName=name, sortType="MostRecent", isExpanded=True)
        log.append(f"created {name} with {first}")
        names, where, _ = state()
    for cid in ids:
        acts = move_actions(cid, names[name], where.get(cid, []))
        if acts:
            t.folder_actions(acts)
        log.append(f"{name} <- {cid}")
    return log


def op_notify(chats: list[str], level: str) -> list[str]:
    """Channels: all, mentions or off. Chats: off mutes, anything else unmutes."""
    if level not in NOTIFY:
        raise CotillaError(f"level must be one of {list(NOTIFY)}")
    t = Teams()
    index: dict[str, dict] | None = None
    log = []
    for ref in chats:
        cid = resolve(t, ref)
        if not cid.endswith("@thread.tacv2"):
            t.set_property(cid, "alerts", "false" if level == "off" else "true")
            log.append(f"chat {cid}: {'muted' if level == 'off' else 'unmuted'}")
            continue
        index = index or t.channels()
        ch = index.get(cid)
        if not ch:
            raise CotillaError(f"{cid} is not a channel of any of your teams")
        t.channel_notify(ch["team"], cid, ch["tenant"], NOTIFY[level])
        log.append(f"channel {ch['teamName']}/{ch['channel']}: {level}")
    return log


def op_show_channel(chats: list[str], yes: bool = False, confirm: str | None = None) -> dict:
    """Join a standard channel that the team list hides, the way the client's 'Show' does.

    Joining changes the channel's member list, which its other members see: a dry run unless yes;
    see op_send. Each chat must be a channel of one of the user's teams. One failure does not stop
    the others: that channel's row carries its `error`.
    """
    t = Teams()
    index = t.channels()
    shown = []
    for ref in chats:
        cid = resolve(t, ref, write=True)
        ch = index.get(cid)
        if not ch:
            raise CotillaError(f"{cid} is not a channel of any of your teams")
        shown.append({"id": cid, "team": ch["teamName"], "channel": ch["channel"]})
    token = confirm_token("show_channel", *(x["id"] for x in shown))
    if not yes:
        return {"dryRun": True, "channels": shown, "confirm": token}
    check_confirm(confirm, token)
    for x in shown:
        try:
            t.call(
                "PUT",
                f"/v1/threads/{quote(x['id'], safe='')}/members/{t.sk['me']}",
                json={"role": "User", "interest": "Interested"},
            )
            t.set_property(
                x["id"], "favorite", "true", {"requirePermanentJoinedState": "true"}, {"x-ms-favorite-mode": "manual"}
            )
        except CotillaError as e:
            x["error"] = str(e)
    return {"dryRun": False, "channels": shown}


def op_channels(team: str | None = None) -> list[dict]:
    rows = [{"id": k, **v} for k, v in Teams().channels().items()]
    return [r for r in rows if not team or team.casefold() in r["teamName"].casefold()]


def op_alias(set_: tuple[str, str] | None = None, unset: str | None = None) -> dict:
    aliases = load_aliases()
    if set_:
        aliases[set_[0]] = set_[1]
    if unset:
        aliases.pop(unset, None)
    if set_ or unset:
        config.write_private(config.ALIASES, json.dumps(aliases, ensure_ascii=False, indent=2) + "\n")
    return aliases


def op_leave(chats: list[str], yes: bool = False, confirm: str | None = None) -> dict:
    """Leave group chats and teams, the way the client's 'Leave' does.

    A channel names its team: Teams cannot leave one standard channel, so the user leaves the team
    with all its channels, which the dry run lists. A one-on-one cannot be left. The other members
    see the user go, and a private team or chat takes them back only when someone adds them again:
    a dry run unless yes; see op_send. One failure does not stop the others: that row carries its
    `error`, so the result always says what was left.
    """
    t = Teams()
    teams: list[dict] | None = None
    leaving: list[dict] = []
    for ref in chats:
        row = find_chat(t, ref, write=True)
        cid = row["id"]
        if row["kind"] == "channel":
            teams = t.teams() if teams is None else teams
            team = next((x for x in teams if any(c["id"] == cid for c in x.get("channels", []))), None)
            if not team:
                raise CotillaError(f"{cid} is not a channel of any of your teams")
            channels = sorted(c["displayName"] for c in team.get("channels", []))
            target = {"id": team["id"], "kind": "team", "title": team["displayName"], "channels": channels}
        elif row["kind"] in ("group", "meeting"):
            target = {"id": cid, "kind": row["kind"], "title": row.get("title")}
        else:
            raise CotillaError(f"{cid} is a {row['kind']} conversation, which cannot be left")
        if all(x["id"] != target["id"] for x in leaving):
            leaving.append(target)
    token = confirm_token("leave", *(x["id"] for x in leaving))
    if not yes:
        return {"dryRun": True, "left": leaving, "confirm": token}
    check_confirm(confirm, token)
    for x in leaving:
        try:
            t.leave(x["id"])
        except CotillaError as e:
            x["error"] = str(e)
    return {"dryRun": False, "left": leaving}
