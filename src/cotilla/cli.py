"""The `cotilla` command: argparse subcommands over the shared operations."""

import argparse
import json
import sys
from collections.abc import Callable
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

import requests

import cotilla
from cotilla import config
from cotilla.archive import (
    FORMATS,
    INDEX_DAYS,
    delete_index,
    index_path,
    op_export,
    op_index,
    op_search_index,
    op_unindex,
)
from cotilla.auth import forget_login, forget_skype, login
from cotilla.errors import CotillaError
from cotilla.listen import EVERY, listen
from cotilla.ops import (
    ACTIVITIES,
    CALENDAR_DAYS,
    CALLS_CHATS,
    CALLS_HOURS,
    MENTIONS_ONLY,
    NOTIFY,
    SEARCH_DAYS,
    op_alias,
    op_broadcast,
    op_calendar,
    op_call,
    op_call_login,
    op_calls,
    op_catchup,
    op_channels,
    op_chats,
    op_delete,
    op_edit,
    op_get,
    op_groups,
    op_history,
    op_image,
    op_leave,
    op_members,
    op_mentions,
    op_notify,
    op_open_chat,
    op_picture,
    op_react,
    op_read,
    op_rename,
    op_replies,
    op_search,
    op_section,
    op_sections,
    op_send,
    op_show_channel,
    op_waiting,
    op_whoami,
)
from cotilla.server import build_server
from cotilla.text import (
    IMAGE_EXT,
    kept_text,
    when,
)


def emit(obj: Any, as_json: bool, printer: Callable[[Any], object]) -> None:
    if as_json:
        print(json.dumps(obj, ensure_ascii=False, indent=2))
    else:
        printer(obj)


def print_chats(cs: list[dict]) -> None:
    for x in cs:
        dot = "●" if x["unread"] else " "
        preview = (x["lastText"] or "").replace("\n", " ")[:90]
        said = f"{x['lastFrom']}: {preview}" if x["lastFrom"] else preview
        print(
            f"{dot} {when(x['last'])}  {x['title']}  [{x['kind']}]\n    {x['id']}" + (f"\n    {said}" if said else "")
        )


def print_messages(o: dict) -> None:
    for m in o["messages"]:
        replies = f"  ({m['replyCount']} replies)" if m.get("replyCount") else ""
        print(f"[{when(m['created'])}] {m['from']}{' (edited)' if m.get('edited') else ''}  #{m['id']}{replies}")
        if m.get("subject"):
            print(f"  ## {m['subject']}")
        for line in (m["text"] or "").splitlines():
            print(f"  {line}" if line else "")
        if m["files"]:
            print(f"  📎 {', '.join(filter(None, m['files']))}")
        if m["reactions"]:
            print("  " + "  ".join(f"{r['key']} {r['count']}{' (you)' if r['mine'] else ''}" for r in m["reactions"]))
        print()
    if o.get("more"):
        print("older messages remain: raise --limit or set --since", file=sys.stderr)


def print_lines(lines: list[str]) -> None:
    print("\n".join(lines))


def _login(_args: argparse.Namespace) -> None:
    print(f"logged in as {login()}")


def _logout(_args: argparse.Namespace) -> None:
    config.LEGACY_SKYPE.unlink(missing_ok=True)
    config.names_path().unlink(missing_ok=True)
    try:
        forget_login()
    finally:
        forget_skype()  # also when the login could not be deleted
    print("removed the token caches and the name cache")
    if index_path().exists():
        print("the search index stays, with the text of your messages: `cotilla index --delete` removes it")


def _mcp(_args: argparse.Namespace) -> None:
    build_server().run("stdio")


def _whoami(args: argparse.Namespace) -> None:
    emit(op_whoami(), args.json, lambda m: print(f"{m['name']} <{m['upn']}>  {m['me']}  via {m['chat']}"))


def _chats(args: argparse.Namespace) -> None:
    emit(op_chats(args.unread, args.kind, args.query, args.limit), args.json, print_chats)


def _waiting(args: argparse.Namespace) -> None:
    emit(op_waiting(args.days, tuple(args.ignore)), args.json, print_chats)


def print_catchup(found: dict) -> None:
    for x in found["chats"]:
        print(f"== {x['chat']}  [{x['kind']}]  {x['chatId']}\n")
        print_messages({"messages": x["messages"]})
        if x["more"]:
            print(f"more new messages in {x['chat']}: raise --per-chat", file=sys.stderr)
    for x in found["skipped"]:
        print(f"skipped {x['chat']}: {x['error']}", file=sys.stderr)


def _catchup(args: argparse.Namespace) -> None:
    emit(op_catchup(args.section, args.per_chat, not args.full), args.json, print_catchup)


def _history(args: argparse.Namespace) -> None:
    emit(
        op_history(args.chat, args.since, args.limit, args.thread, args.deleted, args.compact, args.max_chars),
        args.json,
        print_messages,
    )


def _replies(args: argparse.Namespace) -> None:
    emit(op_replies(args.chat, args.post, args.limit, args.compact, args.max_chars), args.json, print_messages)


def _get(args: argparse.Namespace) -> None:
    r = op_get(args.chat, args.message, args.context)
    emit(r, args.json, lambda o: print_messages({"messages": [*o["before"], o["message"], *o["after"]]}))


def _image(args: argparse.Namespace) -> None:
    r = op_image(args.chat, args.message, args.index, args.small)
    out = Path(args.out).expanduser()
    out.mkdir(parents=True, exist_ok=True)
    for x in r["images"]:
        path = out / f"{r['message']}-{x['index']}.{IMAGE_EXT[x['type']]}"
        path.write_bytes(x.pop("data"))
        x["path"] = str(path)
    emit(r, args.json, lambda o: print_lines([f"{x['path']}  {x['type']}, {x['bytes']} bytes" for x in o["images"]]))


def print_search(found: dict) -> None:
    for h in found["hits"]:
        text = h["snippet"] if "snippet" in h else " ".join((h["text"] or "").split())
        print(f"[{when(h['created'])}] {h['from']}  in {h['chat']}  #{h['id']}\n  {text}\n")
    if found.get("truncated"):
        shown, total = len(found["hits"]), found.get("total", 0)
        print(f"{shown} of {total} matches shown, newest first: raise --limit or narrow --query", file=sys.stderr)
    for x in found["skipped"]:
        print(f"skipped {x['chat']}: {x['error']}", file=sys.stderr)


def _search(args: argparse.Namespace) -> None:
    if args.local:
        found = op_search_index(args.query, args.days, args.limit, args.full)
    else:
        found = op_search(args.query, args.days or SEARCH_DAYS, args.chats, args.limit, args.full)
    emit(found, args.json, print_search)


LISTEN_TIMED_OUT = 3  # the exit status of a listen whose --timeout ran out before --count messages came


def _listen(args: argparse.Namespace) -> None:
    got = 0
    for batch in listen(args.chat, args.count, args.timeout, args.after, args.incoming, args.every):
        got += len(batch)
        for m in batch:
            if args.json:
                print(json.dumps(m, ensure_ascii=False), flush=True)
            else:
                print(f"{m['chat'] or m['chatId']}:")
                print_messages({"messages": [m]})
                sys.stdout.flush()
    if args.count is not None and got < args.count:
        print(f"cotilla: {got} of {args.count} messages came in {args.timeout:g} seconds", file=sys.stderr)
        sys.exit(LISTEN_TIMED_OUT)


def print_members(found: dict) -> None:
    for m in found["members"]:
        print(f"{m['name'] or '(no name known)'}{' (you)' if m['me'] else ''}  {m['mri']}")
    if found["partial"]:
        print("a channel lists only some of its team's members", file=sys.stderr)


def _members(args: argparse.Namespace) -> None:
    emit(op_members(args.chat), args.json, print_members)


def _export(args: argparse.Namespace) -> None:
    done = op_export(args.chat, Path(args.out), args.format, args.since, args.until, args.force)
    emit(done, args.json, lambda r: print(f"exported {r['messages']} messages of {r['chat']} to {r['path']}"))


def print_index(done: dict) -> None:
    for x in done["chats"]:
        print(f"{x['chat']}: {x['messages']} messages, {x['new']} new")
    for x in done["skipped"]:
        print(f"skipped {x['chat']}: {x['error']}", file=sys.stderr)


def _index(args: argparse.Namespace) -> None:
    if args.delete:
        print("deleted the search index" if delete_index() else "there is no search index")
    elif args.drop:
        emit(op_unindex(args.drop), args.json, lambda gone: print_lines([f"removed {x}" for x in gone]))
    else:
        emit(op_index(args.chat, args.days), args.json, print_index)


def print_mentions(found: dict) -> None:
    for x in found["mentions"]:
        where = x["chat"] or x["chatId"]
        print(f"[{when(x['created'])}] {x['kind']}  {x['from']}  in {where}  #{x['id']}")
        print(f"  {x['text']}\n  {x['link']}\n")
    if found["truncated"]:
        print("more remain: raise --limit or lower --days", file=sys.stderr)
    for x in found["skipped"]:
        print(f"skipped {x['chat']}: {x['error']}", file=sys.stderr)


def _mentions(args: argparse.Namespace) -> None:
    kinds = ACTIVITIES if args.all else tuple(args.kind or MENTIONS_ONLY)
    emit(op_mentions(args.days, args.chats, args.limit, kinds), args.json, print_mentions)


def print_calls(found: dict) -> None:
    for c in found["ongoing"]:
        who = f"  by {c['organizer']}" if c["organizer"] else ""
        what = f" ({c['meetingType']})" if c["meetingType"] else ""
        print(f"● since {when(c['startedAt'])}, {c['minutes']} min  {c['chat']}  [{c['kind']}]{who}{what}")
        print(f"    {c['link'] or c['chatId']}")
    if not found["ongoing"]:
        print("no ongoing calls")
    if found["ended"]:
        print("\nended:")
    for c in found["ended"]:
        took = f", {c['minutes']} min" if c["minutes"] is not None else ""
        print(f"  {when(c['startedAt'])} to {when(c['endedAt'])}{took}  {c['chat']}  [{c['kind']}]")
        if c["participants"]:
            print(f"    {', '.join(c['participants'])}")
    for x in found["skipped"]:
        print(f"skipped {x['chat']}: {x['error']}", file=sys.stderr)


def _calls(args: argparse.Namespace) -> None:
    emit(op_calls(args.hours, args.chats, args.ended), args.json, print_calls)


def print_calendar(found: dict) -> None:
    for e in found["events"]:
        marks = ("cancelled" if e["cancelled"] else "", e["response"] or "", e["showAs"] or "")
        state = ", ".join(x for x in marks if x)
        who = f"  by {e['organizer']}" if e["organizer"] else ""
        print(f"{when(e['start'])} to {when(e['end'])}  {e['subject']}  [{state}]{who}")
        if e["joinUrl"]:
            print(f"    {e['joinUrl']}")
    if not found["events"]:
        print("no events")


def _calendar(args: argparse.Namespace) -> None:
    emit(op_calendar(args.day, args.days), args.json, print_calendar)


def _sections(args: argparse.Namespace) -> None:
    emit(
        op_sections(args.name, args.chats),
        args.json,
        lambda fs: [print(f"{f['name']}  [{f['type']}]  {f['count']} item(s)  {f['id']}") for f in fs],
    )


def _channels(args: argparse.Namespace) -> None:
    emit(
        op_channels(args.team),
        args.json,
        lambda rs: [print(f"{'✓' if r['member'] else ' '} {r['teamName']} / {r['channel']}  {r['id']}") for r in rs],
    )


def _groups(args: argparse.Namespace) -> None:
    emit(op_groups(), args.json, lambda g: [print(f"{k}: {', '.join(v)}") for k, v in sorted(g.items())])


def _broadcast(args: argparse.Namespace) -> None:
    text = Path(args.file).read_text() if args.file else args.text
    r = op_broadcast(args.group, text, args.yes, args.subject, args.html)
    for x in r["targets"]:
        state = "error: " + x["error"] if x.get("error") else ("sent" if x.get("sent") else "would send")
        if x.get("sameAs"):
            state = f"the same chat as {x['sameAs']}, which gets it once"
        print(f"  {x['ref']}  {x['id'] or ''}  {state}")
    if r["dryRun"]:
        head = f"{r['group']}, subject {r['subject']!r}:{notified(r)}"
        print(f"\nDRY RUN — {head}\n{r['html']}\n\nre-run with --yes to send")


def notified(r: dict) -> str:
    """A line that names the people a write @mentions, who get a notification; "" for none."""
    people = ", ".join(f"{m['name']} ({m['mri']})" for m in r.get("mentions") or [])
    return f"\nmentions, who get a notification: {people}" if people else ""


def named(r: dict, key: str) -> str:
    """A write's target as a person reads it: its title and its id, or the id alone."""
    title = r.get("title")
    return f"{title} ({r[key]})" if title and title != r[key] else r[key]


def _send(args: argparse.Namespace) -> None:
    r = op_send(
        args.chat, args.text, args.yes, args.html, args.thread, args.image, reply_to=args.reply_to, files=args.file
    )
    pics = "".join(f"\n  🖼 {x['path']} ({x['width']}×{x['height']})" for x in r["images"])
    pics += "".join(f"\n  📎 {x['path']} ({x['bytes']} bytes)" for x in r.get("files") or [])
    quoted = r.get("replyTo")
    reply = f"\nin reply to {quoted['from']} #{quoted['id']}: {quoted['text']}" if quoted else ""
    head = f"{reply}{notified(r)}"
    print(
        f"DRY RUN — would post to {named(r, 'to')}:{head}\n{r['html']}{pics}\n\nre-run with --yes to send"
        if r["dryRun"]
        else f"sent to {named(r, 'to')}{head}{pics}"
    )


def _react(args: argparse.Namespace) -> None:
    r = op_react(args.chat, args.message, args.emoji, args.remove, args.yes)
    verb = "take back" if r["remove"] else "add"
    line = f"{verb} {r['reaction']} on #{r['message']} by {r['from']} in {named(r, 'chat')}:\n  {r['text']}"
    print(f"DRY RUN — would {line}\n\nre-run with --yes" if r["dryRun"] else f"done: {line}")


def _edit(args: argparse.Namespace) -> None:
    r = op_edit(args.chat, args.message, args.text, args.yes, args.html)
    line = f"#{r['message']} in {named(r, 'chat')}:{notified(r)}\n  was: {r['was']}"
    if kept := kept_text(r["keeps"]):
        line += f"\n  keeps: {kept}"
    print(f"DRY RUN — would edit {line}\n  now: {r['html']}\n\nre-run with --yes" if r["dryRun"] else f"edited {line}")


def _delete(args: argparse.Namespace) -> None:
    r = op_delete(args.chat, args.message, args.yes)
    line = f"#{r['message']} in {named(r, 'chat')}:\n  {r['text']}"
    print(f"DRY RUN — would delete {line}\n\nre-run with --yes" if r["dryRun"] else f"deleted {line}")


def _open_chat(args: argparse.Namespace) -> None:
    r = op_open_chat(args.user, args.yes)
    print(f"DRY RUN — would open the one-on-one with {r['user']}\n\nre-run with --yes" if r["dryRun"] else r["id"])


def _picture(args: argparse.Namespace) -> None:
    r = op_picture(args.chat, args.file, args.yes)
    line = f"{named(r, 'chat')} picture <- {r['file']} ({r['width']}×{r['height']})"
    print(f"DRY RUN — would set {line}\n\nre-run with --yes" if r["dryRun"] else f"set {line}")


def _rename(args: argparse.Namespace) -> None:
    r = op_rename(args.chat, args.name, args.yes)
    line = f"{named(r, 'chat')} -> {r['name']}"
    print(f"DRY RUN — would rename {line}\n\nre-run with --yes" if r["dryRun"] else f"renamed {line}")


def _read(args: argparse.Namespace) -> None:
    r = op_read(args.chat, args.until, args.unread)
    verb = "marked unread" if args.unread else "marked read"
    print_lines([f"{verb} {i}" + (f" up to #{r['upTo'][i]}" if r["upTo"].get(i) else "") for i in r["read"]])
    for x in r["skipped"]:
        print(f"skipped {x['ref']}: {x['reason']}", file=sys.stderr)


def _section(args: argparse.Namespace) -> None:
    print_lines(op_section(args.name, args.chat, args.order))


def _notify(args: argparse.Namespace) -> None:
    print_lines(op_notify(args.chat, args.level))


def print_done(verb: str, lines: list[str], rows: list[dict]) -> None:
    """What a write on several chats did, one line for each row; a CotillaError when one failed."""
    failed = [x for x in rows if x.get("error")]
    done = [
        f"not {verb} {y}: {x['error']}" if x.get("error") else f"{verb} {y}" for x, y in zip(rows, lines, strict=True)
    ]
    print_lines(done)
    if failed:
        raise CotillaError(f"{len(failed)} of {len(rows)} failed")


def _show_channel(args: argparse.Namespace) -> None:
    r = op_show_channel(args.chat, args.yes)
    lines = [f"{x['team']} / {x['channel']}  {x['id']}" for x in r["channels"]]
    if r["dryRun"]:
        print_lines(["DRY RUN — would join and show:", *(f"  {x}" for x in lines), "", "re-run with --yes"])
    else:
        print_done("shown", lines, r["channels"])


def left_line(x: dict) -> str:
    """One conversation `leave` leaves, and for a team the channels that go with it."""
    line = f"{x['kind']} {named(x, 'id')}"
    return line + (f": {', '.join(x['channels'])}" if x.get("channels") else "")


def _leave(args: argparse.Namespace) -> None:
    r = op_leave(args.chat, args.yes)
    lines = [left_line(x) for x in r["left"]]
    if r["dryRun"]:
        print_lines(["DRY RUN — would leave:", *(f"  {x}" for x in lines), "", "re-run with --yes"])
    else:
        print_done("left", lines, r["left"])


def _call_login(_args: argparse.Namespace) -> None:
    print("sign in to Teams in the browser window; it closes once Teams has loaded")
    r = op_call_login()
    print(f"Teams web is signed in as {r['me']} ({r['profile']})")


def call_lines(r: dict) -> list[str]:
    """What `call` would do or did, one fact a line."""
    audio = r.get("audio")
    then = (
        f"play {audio['file']} ({audio['seconds']} s) and hang up"
        if audio
        else f"stay silent for at most {r['talk']} s and hang up"
    )
    lines = [f"ring {named(r, 'chat')} for at most {r['ring']} s", f"once answered, {then}"]
    if not r["dryRun"]:
        lines.append(f"result: {r['phase']}" + (f" after {r['rang']} s" if r.get("rang") is not None else ""))
    return lines


def _call(args: argparse.Namespace) -> None:
    r = op_call(args.chat, args.audio, args.ring, args.talk, args.yes, headless=not args.show)
    if args.json:
        print(json.dumps(r, ensure_ascii=False, indent=2))
    elif r["dryRun"]:
        print_lines(["DRY RUN — would call as you:", *(f"  {x}" for x in call_lines(r)), "", "re-run with --yes"])
    else:
        print_lines(call_lines(r))


def _alias(args: argparse.Namespace) -> None:
    for k, v in sorted(op_alias(tuple(args.set) if args.set else None, args.unset).items()):
        print(f"{k:24} {v}")


COMMANDS: dict[str, Callable[[argparse.Namespace], None]] = {
    "login": _login,
    "logout": _logout,
    "mcp": _mcp,
    "whoami": _whoami,
    "chats": _chats,
    "waiting": _waiting,
    "catchup": _catchup,
    "history": _history,
    "get": _get,
    "image": _image,
    "replies": _replies,
    "search": _search,
    "listen": _listen,
    "members": _members,
    "export": _export,
    "index": _index,
    "mentions": _mentions,
    "calls": _calls,
    "calendar": _calendar,
    "sections": _sections,
    "channels": _channels,
    "groups": _groups,
    "broadcast": _broadcast,
    "send": _send,
    "react": _react,
    "edit": _edit,
    "delete": _delete,
    "open-chat": _open_chat,
    "picture": _picture,
    "rename": _rename,
    "read": _read,
    "section": _section,
    "notify": _notify,
    "show-channel": _show_channel,
    "leave": _leave,
    "call-login": _call_login,
    "call": _call,
    "alias": _alias,
}


def run(args: argparse.Namespace) -> None:
    COMMANDS[args.cmd](args)


def build_parser() -> argparse.ArgumentParser:  # noqa: PLR0915 - one declaration per command, kept flat
    p = argparse.ArgumentParser(prog="cotilla", description=(cotilla.__doc__ or "").splitlines()[0])
    p.add_argument("--version", action="version", version=f"cotilla {cotilla.__version__}")
    sub = p.add_subparsers(dest="cmd", required=True)

    sub.add_parser("login", help="device-code login")
    sub.add_parser("logout", help="forget the cached tokens")
    sub.add_parser("mcp", help="serve the tools over MCP (stdio)")

    def reads(name: str, help_: str) -> argparse.ArgumentParser:
        s = sub.add_parser(name, help=help_)
        s.add_argument("--json", action="store_true")
        return s

    reads("whoami", "the signed-in account")
    s = reads("chats", "conversations, newest first")
    s.add_argument("--unread", action="store_true")
    s.add_argument("--kind", choices=["oneOnOne", "group", "meeting", "channel"])
    s.add_argument("--query", help="title substring")
    s.add_argument("--limit", type=int, default=100, help="the most chats to print, counted after the filters")
    s = reads("waiting", "chats where someone else wrote last")
    s.add_argument("--days", type=int, default=7)
    s.add_argument("--ignore", action="append", default=[], help="a sender to leave out (a bot), repeatable")
    s = reads("catchup", "what is new in each unread chat since you last read it")
    s.add_argument("--section", help="only the chats of sections whose name contains this")
    s.add_argument("--per-chat", type=int, default=10, help="the most new messages to show per chat")
    s.add_argument("--full", action="store_true", help="every field of each message, not the compact row")
    s = reads("history", "messages in one conversation, oldest first")
    s.add_argument("--chat", required=True, help="id, alias or title substring")
    s.add_argument("--thread", help="channel post id: that thread only")
    s.add_argument("--since", help="ISO date, e.g. 2026-10-01")
    s.add_argument("--limit", type=int, default=50)
    s.add_argument("--deleted", action="store_true", help="also show deleted messages, as [deleted]")
    s.add_argument("--compact", action="store_true", help="keep only id, from, created, kind, text, files, reactions")
    s.add_argument("--max-chars", type=int, help="cut each message's text to this many characters")
    s = reads("replies", "the replies under one channel post, oldest first")
    s.add_argument("--chat", required=True, help="the channel: id, alias or title substring")
    s.add_argument("--post", required=True, help="the post's message id")
    s.add_argument("--limit", type=int, default=50)
    s.add_argument("--compact", action="store_true", help="keep only id, from, created, kind, text, files, reactions")
    s.add_argument("--max-chars", type=int, help="cut each message's text to this many characters")
    s = reads("get", "one message by its id or its Teams link, with context")
    s.add_argument("--chat", required=True, help="id, alias, title substring, or a message link")
    s.add_argument("--message", help="message id, as history prints it after # (not needed with a link)")
    s.add_argument("--context", type=int, default=0, help="messages to show on each side (at most 50)")
    s = reads("image", "save the inline images of one message to files")
    s.add_argument("--chat", required=True, help="id, alias, title substring, or a message link")
    s.add_argument("--message", help="message id, as history prints it after # (not needed with a link)")
    s.add_argument("--index", type=int, help="only the Nth image of the message, from 1")
    s.add_argument("--small", action="store_true", help="the small JPEG preview, not the full image")
    s.add_argument("--out", default=".", help="the folder to save them in (default: the current one)")
    s = reads("search", "substring search over recently active conversations")
    s.add_argument("--query", required=True)
    s.add_argument("--local", action="store_true", help="search the index on this disk (see index), not Teams")
    s.add_argument("--days", type=int, help=f"how far back (default {SEARCH_DAYS}; with --local, the whole index)")
    s.add_argument("--chats", type=int, default=50, help="how many recent conversations to scan")
    s.add_argument("--limit", type=int, default=30, help="the newest matches to show (default 30)")
    s.add_argument("--full", action="store_true", help="the whole message of each hit, not a snippet")
    s = reads("listen", "wait for new messages and print each as it arrives")
    s.add_argument("--chat", action="append", required=True, help="id, alias or title substring; repeatable")
    s.add_argument("--count", type=int, help="stop after this many messages")
    s.add_argument("--timeout", type=float, help="stop after this many seconds (status 3 when --count did not come)")
    s.add_argument("--after", help="start from this message id, so nothing since it is lost (one chat)")
    s.add_argument("--incoming", action="store_true", help="leave out your own messages")
    s.add_argument("--every", type=float, default=EVERY, help=f"seconds between two reads (default {EVERY:g})")
    s = reads("members", "who is in a chat")
    s.add_argument("--chat", required=True, help="id, alias or title substring")
    s = reads("export", "save a whole conversation to a file")
    s.add_argument("--chat", required=True, help="id, alias or title substring")
    s.add_argument("--out", required=True, help="the file to write")
    s.add_argument("--format", choices=FORMATS, default="jsonl", help="JSON Lines (default) or Markdown")
    s.add_argument("--since", help="ISO date, e.g. 2026-10-01")
    s.add_argument("--until", help="ISO date or time")
    s.add_argument("--force", action="store_true", help="replace the file when it exists")
    s = reads("index", "keep the text of chats on this disk, for search --local; alone, update every indexed chat")
    what = s.add_mutually_exclusive_group()
    what.add_argument("--chat", action="append", help="add this chat; repeatable")
    what.add_argument("--drop", action="append", metavar="CHAT", help="remove this chat from the index; repeatable")
    what.add_argument("--delete", action="store_true", help="delete the whole index")
    s.add_argument("--days", type=int, help=f"how far back to read (default {INDEX_DAYS} for a new chat)")
    s = reads("mentions", "who mentioned you (the activity feed with COTILLA_EXPERIMENTAL)")
    s.add_argument("--days", type=int, default=7)
    s.add_argument("--chats", type=int, default=50, help="how many recent conversations to scan without the feed")
    s.add_argument("--limit", type=int, default=30)
    s.add_argument(
        "--kind", action="append", choices=ACTIVITIES, help="mention (default), reply or reaction; repeatable"
    )
    s.add_argument("--all", action="store_true", help="mentions, replies and reactions: every kind the feed lists")
    s = reads("calls", "the Teams calls going on now in the recently active chats")
    s.add_argument("--hours", type=float, default=CALLS_HOURS, help="look at the chats active in this many hours")
    s.add_argument("--chats", type=int, default=CALLS_CHATS, help="how many recent conversations to scan")
    s.add_argument("--ended", action="store_true", help="also list the calls that ended in the window")
    s = reads("calendar", "your Teams calendar: the meetings of today, or of other days")
    s.add_argument("--day", help="the first day, as YYYY-MM-DD in local time (default: today)")
    s.add_argument("--days", type=int, default=CALENDAR_DAYS, help="how many days from it (default 1)")
    s = reads("sections", "sidebar sections")
    s.add_argument("--name", help="section name substring")
    s.add_argument("--chats", action="store_true", help="list the conversations in each")
    s = reads("channels", "every channel of your teams, also the hidden ones")
    s.add_argument("--team", help="team name substring")

    s = sub.add_parser("send", help="send markdown to a chat (dry run without --yes)")
    s.add_argument("--chat", required=True)
    s.add_argument("--thread", help="channel post id to reply under")
    s.add_argument("--reply-to", help="a message id of the chat to quote above the text, as Teams' Reply does")
    s.add_argument("--text", required=True)
    s.add_argument("--html", action="store_true", help="--text is HTML, sent as it is, unsanitised")
    s.add_argument("--image", action="append", default=[], help="a PNG or JPEG shown inline, repeatable")
    s.add_argument("--file", action="append", default=[], help="a file to attach, through your OneDrive; repeatable")
    s.add_argument("--yes", action="store_true")
    s = sub.add_parser("react", help="react to a message, or take it back (dry run without --yes)")
    s.add_argument("--chat", required=True)
    s.add_argument("--message", required=True, help="message id, as history prints it after #")
    s.add_argument("--emoji", default="like", help="like, heart, laugh, surprised, sad, angry, or the emoji")
    s.add_argument("--remove", action="store_true", help="take the reaction back")
    s.add_argument("--yes", action="store_true")
    s = sub.add_parser("edit", help="change the text of your own message (dry run without --yes)")
    s.add_argument("--chat", required=True)
    s.add_argument("--message", required=True, help="message id, as history prints it after #")
    s.add_argument("--text", required=True)
    s.add_argument("--html", action="store_true", help="--text is HTML, sent as it is, unsanitised")
    s.add_argument("--yes", action="store_true")
    s = sub.add_parser("delete", help="delete your own message (dry run without --yes)")
    s.add_argument("--chat", required=True)
    s.add_argument("--message", required=True, help="message id, as history prints it after #")
    s.add_argument("--yes", action="store_true")
    s = sub.add_parser(
        "open-chat", help="the one-on-one chat with a person, created when missing (dry run without --yes)"
    )
    s.add_argument("--user", required=True, help="Entra object id or 8:orgid: MRI")
    s.add_argument("--yes", action="store_true")
    s = sub.add_parser("picture", help="set a group chat's picture (dry run without --yes)")
    s.add_argument("--chat", required=True)
    s.add_argument("--file", required=True, help="PNG or JPEG")
    s.add_argument("--yes", action="store_true")
    s = sub.add_parser("rename", help="set the name of a group or meeting chat (dry run without --yes)")
    s.add_argument("--chat", required=True)
    s.add_argument("--name", required=True, help="the new name")
    s.add_argument("--yes", action="store_true")
    reads("groups", "the broadcast groups and their chats")
    s = sub.add_parser("broadcast", help="send one message to every chat of a group (dry run without --yes)")
    s.add_argument("--group", required=True)
    body = s.add_mutually_exclusive_group(required=True)
    body.add_argument("--text")
    body.add_argument("--file", help="a markdown file to send")
    s.add_argument("--subject", help="the title of a channel post")
    s.add_argument("--html", action="store_true", help="the text is HTML, sent as it is, unsanitised")
    s.add_argument("--yes", action="store_true")
    s = sub.add_parser("read", help="mark conversations read")
    s.add_argument("--chat", action="append", required=True)
    s.add_argument("--until", help="a message id: read up to it only (experimental, one chat)")
    s.add_argument("--unread", action="store_true", help="mark the chats unread again (experimental)")
    s = sub.add_parser("section", help="move chats into a section (created when missing), or order sections")
    s.add_argument("--name")
    s.add_argument("--chat", action="append")
    s.add_argument("--order", nargs="+", metavar="SECTION")
    s = sub.add_parser("notify", help="channel notifications (all, mentions, off); for a chat, off mutes")
    s.add_argument("--chat", action="append", required=True)
    s.add_argument("--level", choices=list(NOTIFY), required=True)
    s = sub.add_parser("show-channel", help="join and show a channel the team list hides (dry run without --yes)")
    s.add_argument("--chat", action="append", required=True)
    s.add_argument("--yes", action="store_true")
    s = sub.add_parser("leave", help="leave a group chat, or the team of a channel (dry run without --yes)")
    s.add_argument("--chat", action="append", required=True)
    s.add_argument("--yes", action="store_true")
    sub.add_parser("call-login", help="sign in to Teams web once in cotilla's browser, for call")
    s = sub.add_parser("call", help="ring a person in a one-on-one, and play a WAV file (dry run without --yes)")
    s.add_argument("--chat", required=True)
    s.add_argument("--audio", help="a PCM WAV file to play once the call is answered")
    s.add_argument("--ring", type=int, default=30, help="seconds to ring before giving up (5-60, default 30)")
    s.add_argument("--talk", type=int, default=60, help="seconds an answered call without audio stays open (5-600)")
    s.add_argument("--show", action="store_true", help="show the browser window")
    s.add_argument("--json", action="store_true")
    s.add_argument("--yes", action="store_true")
    s = sub.add_parser("alias", help="name a conversation once")
    s.add_argument("--set", nargs=2, metavar=("NAME", "CONV_ID"))
    s.add_argument("--unset", metavar="NAME")
    return p


def main(argv: list[str] | None = None) -> None:
    args = build_parser().parse_args(argv)
    try:
        run(args)
    except CotillaError as e:
        sys.exit(f"cotilla: {e}")
    except requests.RequestException as e:
        # a request outside the network guards: name the host and the failure, never the URL
        url = e.request.url if e.request is not None else None
        sys.exit(f"cotilla: {urlsplit(url).netloc if url else 'network'}: {e.__class__.__name__}")
