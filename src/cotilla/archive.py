"""Conversations kept on this disk: an export to a file, and the search index.

The index is one SQLite file for each login (`index_path`), readable by the owner only. It exists only
after `cotilla index --chat …`, because it keeps the text of the messages. Each update reads a chat from
a day before its last message, so an edit or a deletion of the last day is noticed, and an older one is
not.
"""

import contextlib
import json
import os
import sqlite3
from collections.abc import Generator
from datetime import UTC, datetime, timedelta
from pathlib import Path

from cotilla import config, ops
from cotilla.errors import CotillaError
from cotilla.text import chatty, chronological, instant, simplify_msg, utc, when

FORMATS = ("jsonl", "md")
INDEX_DAYS = 365  # how far back a chat is read when it is first indexed
REREAD = timedelta(days=1)  # how much of an indexed chat an update reads again, for edits and deletions

SCHEMA = """
CREATE TABLE IF NOT EXISTS chats (id TEXT PRIMARY KEY, title TEXT, since REAL NOT NULL, newest REAL NOT NULL);
CREATE TABLE IF NOT EXISTS messages (
    chat TEXT NOT NULL, id TEXT NOT NULL, created REAL NOT NULL, folded TEXT NOT NULL, data TEXT NOT NULL,
    PRIMARY KEY (chat, id)
) WITHOUT ROWID;
"""
# Persian text is typed with two forms of ye and kaf, and with or without the zero-width non-joiner
SAME = str.maketrans({"ي": "ی", "ك": "ک", "\u200c": None})


def fold(text: str) -> str:
    """`text` as the index compares it: in lower case, on one line, with one form of each Persian letter."""
    return " ".join(text.casefold().translate(SAME).split())


def moment(value: str | None, name: str) -> datetime | None:
    try:
        return instant(value)
    except ValueError:
        raise CotillaError(f"{name} {value!r} is not an ISO date or time, such as 2026-10-01") from None


def as_markdown(title: str, messages: list[dict]) -> str:
    out = [f"# {title}", ""]
    for m in messages:
        out += [f"**{m['from']}** — {when(m['created'])} ([#{m['id']}]({m['link']}))", ""]
        if m["subject"]:
            out += [f"## {m['subject']}", ""]
        out += [m["text"] or "", ""]
    return "\n".join(out)


def op_export(
    chat: str, out: Path, fmt: str = "jsonl", since: str | None = None, until: str | None = None, force: bool = False
) -> dict:
    """Write every message of a conversation to `out`, oldest first: JSON Lines (the rows of `history`) or Markdown.

    A file that exists is replaced only with `force`. The file is written whole at the end, readable by
    the owner only, so a run that stops leaves nothing half-written.
    """
    out = out.expanduser()
    if out.exists() and not force:
        raise CotillaError(f"{out} exists: give another name, or --force to replace it")
    start, end = moment(since, "since"), moment(until, "until")
    t = ops.Teams()
    found = ops.find_chat(t, chat)
    raws = list(t.pages(found["id"], utc(start) if start else None))
    me = t.sk.get("me")
    ops.remember(raws, me)
    rows = [m for raw in raws if chatty(m := simplify_msg(raw, me, found["id"]))]
    rows = chronological([m for m in rows if not end or ((at := instant(m["created"])) and at <= end)])
    title = found["title"] or found["id"]
    text = as_markdown(title, rows) if fmt == "md" else "".join(json.dumps(m, ensure_ascii=False) + "\n" for m in rows)
    config.write_private(out, text)
    return {"chatId": found["id"], "chat": title, "path": str(out), "format": fmt, "messages": len(rows)}


def index_path() -> Path:
    """The search index of the current login."""
    return config.STATE / f"index-{config.login_name(config.TOKEN, config.PROFILE)}.db"


@contextlib.contextmanager
def opened(create: bool = False) -> Generator[sqlite3.Connection]:
    """The index, committed when the block ends well; a CotillaError when there is none and not `create`."""
    path = index_path()
    if create:
        path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        os.close(os.open(path, os.O_CREAT | os.O_RDWR, 0o600))  # SQLite gives its journal the mode of the file
    elif not path.exists():
        raise CotillaError("nothing is indexed: name the chats with `cotilla index --chat …` first")
    try:
        with contextlib.closing(sqlite3.connect(path, timeout=30)) as db, db:
            db.executescript(SCHEMA)
            yield db
    except sqlite3.DatabaseError as e:
        raise CotillaError(f"{path}: {e}; `cotilla index --delete` removes it") from e


def op_index(chats: list[str] | None = None, days: int | None = None) -> dict:
    """Add `chats` to the index and bring every indexed chat up to date: {"chats", "skipped"}.

    A new chat is read `days` back (INDEX_DAYS by default); with `days`, an indexed one is read again
    when it does not reach that far. Each chat is stored whole or not at all, so a run that stops loses
    only the chat it was at. A chat that cannot be read is named in `skipped`.
    """
    if days is not None and days < 1:
        raise CotillaError("days must be at least 1")
    t = ops.Teams()
    me = t.sk.get("me")
    named = ops.unique([ops.find_chat(t, ref) for ref in chats or []])
    with opened(create=bool(chats)) as db:
        known = {i: (title, since, newest) for i, title, since, newest in db.execute("SELECT * FROM chats")}
    todo = {i: title for i, (title, _, _) in known.items()} | {x["id"]: x["title"] for x in named if x["title"]}
    todo |= {x["id"]: todo.get(x["id"]) or x["id"] for x in named}
    want = (datetime.now(UTC) - timedelta(days=days or INDEX_DAYS)).timestamp()

    def start(cid: str) -> float:
        if cid not in known or (days and want < known[cid][1]):
            return want
        return max(known[cid][1], known[cid][2] - REREAD.total_seconds())

    done, skipped = [], []
    for cid, got in ops.each_chat(todo, lambda c: list(t.pages(c, utc(datetime.fromtimestamp(start(c), UTC))))):
        title = todo[cid]
        if isinstance(got, CotillaError):
            skipped.append({"chatId": cid, "chat": title, "error": str(got)})
            continue
        ops.remember(got, me)
        times = [at.timestamp() for m in got if (at := instant(m.get("originalarrivaltime")))]
        since = min(start(cid), known[cid][1]) if cid in known else start(cid)
        newest = max([*times, known[cid][2] if cid in known else since])
        with opened() as db:
            before = db.execute("SELECT count(*) FROM messages WHERE chat = ?", (cid,)).fetchone()[0]
            for m in (simplify_msg(raw, me, cid) for raw in got):
                db.execute("DELETE FROM messages WHERE chat = ? AND id = ?", (cid, m["id"]))
                at = instant(m["created"])
                if chatty(m) and at:
                    row = (cid, m["id"], at.timestamp(), fold(m["text"] or ""), json.dumps(m, ensure_ascii=False))
                    db.execute("INSERT INTO messages VALUES (?, ?, ?, ?, ?)", row)
            db.execute("INSERT OR REPLACE INTO chats VALUES (?, ?, ?, ?)", (cid, title, since, newest))
            total = db.execute("SELECT count(*) FROM messages WHERE chat = ?", (cid,)).fetchone()[0]
        done.append({"chatId": cid, "chat": title, "messages": total, "new": total - before})
    return {"chats": done, "skipped": skipped}


def op_unindex(chats: list[str]) -> list[str]:
    """Remove `chats` (ids or titles of the index, or aliases) with their messages; the titles removed."""
    with opened() as db:
        rows = [{"id": i, "title": title, "kind": "indexed"} for i, title in db.execute("SELECT id, title FROM chats")]
        gone = []
        for ref in chats:
            name = config.load_aliases().get(ref, ref)
            hit = next((x for x in rows if x["id"] == name), None) or ops.match_title(name, rows, write=True)
            if hit is None:
                raise CotillaError(f"{ref!r} is not in the index")
            db.execute("DELETE FROM messages WHERE chat = ?", (hit["id"],))
            db.execute("DELETE FROM chats WHERE id = ?", (hit["id"],))
            gone.append(hit["title"])
    with contextlib.closing(sqlite3.connect(index_path())) as db:
        db.execute("VACUUM")  # a deleted row stays readable in the file until its page is written again
    return gone


def delete_index() -> bool:
    """Delete the index of the current login; whether there was one."""
    path = index_path()
    there = path.exists()
    for file in (path, path.with_name(f"{path.name}-journal")):
        file.unlink(missing_ok=True)
    return there


def op_search_index(query: str, days: int | None = None, limit: int = 30, full: bool = False) -> dict:
    """`op_search` over the index: {"hits", "total", "truncated", "skipped"}, with no request to Teams.

    `days` limits how old a hit may be; without it, the whole index is searched.
    """
    if limit < 1:
        raise CotillaError("limit must be at least 1")
    after = (datetime.now(UTC) - timedelta(days=days)).timestamp() if days else 0.0
    where = "FROM messages JOIN chats ON chats.id = messages.chat WHERE instr(folded, ?) AND created >= ?"
    with opened() as db:
        found = (fold(query), after)
        total = db.execute(f"SELECT count(*) {where}", found).fetchone()[0]
        rows = db.execute(
            f"SELECT chats.title, chats.id, data {where} ORDER BY created DESC LIMIT ?",
            (*found, limit),
        ).fetchall()
    hits = [{"chat": title, "chatId": cid, **json.loads(data)} for title, cid, data in rows]
    return {
        "hits": hits if full else [ops.compact_hit(h, query) for h in hits],
        "total": total,
        "truncated": total > len(hits),
        "skipped": [],
    }
