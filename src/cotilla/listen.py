"""Waiting for new messages: the chat service has no push for cotilla, so the chats are read again and again."""

import time
from collections.abc import Iterator
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta

from cotilla import ops
from cotilla.client import Teams
from cotilla.errors import CotillaError
from cotilla.text import chatty, chronological, instant, simplify_msg, utc

EVERY = 10.0  # seconds between two reads of the chats
OVERLAP = timedelta(minutes=1)  # each read starts this long before the newest message seen: one can arrive late
FAILURES = 10  # reads of one chat that may fail in a row before listening stops with the error


@dataclass
class Watch:
    """One chat listened to: where the next read starts, and the messages at or after it already seen."""

    chat: dict
    since: datetime
    seen: set[str] = field(default_factory=set)
    failed: int = 0

    def fresh(self, raws: list[dict]) -> list[dict]:
        """The messages of one read that no read before it had; moves the start of the next read."""
        new = [m for m in raws if m.get("id") not in self.seen]
        newest = max((at for m in raws if (at := instant(m.get("originalarrivaltime")))), default=None)
        if newest and newest - OVERLAP > self.since:
            self.since = newest - OVERLAP
        # the next read starts no earlier than this one did, so older ids can be forgotten
        self.seen = {str(m.get("id")) for m in raws}
        return new


def sent_at(message: str) -> datetime:
    """When a message was sent: its id is that time in milliseconds."""
    if not message.isdigit():
        raise CotillaError(f"{message!r} is not a message id, as history prints it after #")
    return datetime.fromtimestamp(int(message) / 1000, UTC)


def watches(t: Teams, chats: list[str], after: str | None) -> list[Watch]:
    """What to listen to, with what is there already marked as seen; with `after`, only up to that message."""
    if after and len(chats) != 1:
        raise CotillaError("after needs exactly one chat: a message id belongs to one chat")
    found = ops.unique([ops.find_chat(t, ref) for ref in chats])
    if after:
        start = sent_at(after)
        watch = Watch(found[0], start - OVERLAP)
        raws = list(t.pages(found[0]["id"], utc(watch.since)))
        watch.seen = {str(m["id"]) for m in raws if str(m.get("id")).isdigit() and int(m["id"]) <= int(after)}
        return [watch]
    out = [Watch(x, datetime.now(UTC) - OVERLAP) for x in found]
    for watch in out:
        watch.fresh(list(t.pages(watch.chat["id"], utc(watch.since))))
    return out


def listen(
    chats: list[str],
    count: int | None = None,
    timeout: float | None = None,
    after: str | None = None,
    incoming: bool = False,
    every: float = EVERY,
) -> Iterator[list[dict]]:
    """The new messages of `chats`, one list for each read that found some, each message once.

    It ends after the read that reached `count` messages, with every message of that read, or when
    `timeout` seconds have passed. `after`, a message id of the one chat, starts from that message, so
    nothing that came in the meantime is lost. `incoming` leaves out the user's own messages. A read
    that fails is tried again; FAILURES of one chat in a row end the listening with a CotillaError.
    """
    if every <= 0:
        raise CotillaError("every must be more than 0 seconds")
    t = ops.Teams()
    me = t.sk.get("me")
    deadline = None if timeout is None else time.monotonic() + timeout
    watched = watches(t, chats, after)
    total = 0
    while True:
        batch: list[dict] = []
        for watch, got in ops.each_chat(watched, lambda w: list(t.pages(w.chat["id"], utc(w.since)))):
            if isinstance(got, CotillaError):
                watch.failed += 1
                if watch.failed >= FAILURES:
                    raise CotillaError(f"reading {watch.chat['id']} failed {FAILURES} times in a row: {got}")
                continue
            watch.failed = 0
            new = watch.fresh(got)
            ops.remember(new, me)
            place = {"chat": watch.chat["title"], "chatId": watch.chat["id"]}
            rows = (simplify_msg(raw, me, place["chatId"]) for raw in new)
            batch += [place | m for m in rows if chatty(m) and not (incoming and m["mine"])]
        if batch:
            total += len(batch)
            yield chronological(batch)
            if count is not None and total >= count:
                return
        left = every if deadline is None else min(every, deadline - time.monotonic())
        if left <= 0:
            return
        time.sleep(left)


def op_listen(chats: list[str], count: int = 1, timeout: float = 60, after: str | None = None) -> dict:
    """{"messages", "timedOut"}: what other people write in `chats`, compact, until `count` came or time ran out."""
    rows = [m for batch in listen(chats, count, timeout, after, incoming=True) for m in batch]
    keep = ("chat", "chatId", "link")
    messages = [{**{k: m[k] for k in keep}, **ops.shorten(m, True, None)} for m in rows]
    return {"messages": messages, "timedOut": len(rows) < count}
