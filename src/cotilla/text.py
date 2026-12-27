"""Pure helpers: message text, kinds and mentions, alert cards, message links, times, chat summaries,
reactions, images and section moves.

Nothing here touches the network or a file, so all of it is tested directly.
"""

import base64
import contextlib
import html
import json
import re
import secrets
from datetime import UTC, datetime
from typing import Any, NamedTuple
from urllib.parse import parse_qs, quote, unquote, urlsplit

import markdown

from cotilla.errors import CotillaError

IMAGE_WIDTH = 800  # inline images are shown at most this wide

# The reaction keys of the Teams client, by the emoji people type for them. Any other key the
# client knows (lowercase letters, digits and "_", such as "1f440_eyes") is passed through.
REACTIONS = {"👍": "like", "❤": "heart", "😆": "laugh", "😂": "laugh", "😮": "surprised", "😢": "sad", "😡": "angry"}
VS16 = chr(0xFE0F)  # the variation selector in "❤️"; dropped so both hearts match
REACTION_KEY = re.compile(r"[a-z0-9_]+")
OID = re.compile(r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}")


def clean(s: str) -> str:
    """`s` with each lone UTF-16 surrogate (half an emoji that JSON kept) turned into U+FFFD.

    Such a string cannot be encoded as UTF-8, so one of them would break a whole JSON answer.
    """
    return s.encode("utf-16", "surrogatepass").decode("utf-16", "replace")


def cleaned(o: Any) -> Any:
    """`o` with `clean` applied to every string in it, through dicts and lists."""
    if isinstance(o, str):
        return clean(o)
    if isinstance(o, dict):
        return {k: cleaned(v) for k, v in o.items()}
    if isinstance(o, list):
        return [cleaned(v) for v in o]
    return o


IMG = re.compile(r"(?i)<img\b[^>]*>")
EMOJI = re.compile(r"(?i)<emoji\b[^>]*>")
REPLY = re.compile(r'(?is)<blockquote\b[^>]*itemtype="[^"]*/Reply"[^>]*>(.*?)</blockquote>')


def attr(tag: str, name: str) -> str:
    """The value of one attribute of an HTML tag, still escaped; "" when it has none."""
    m = re.search(rf'(?i)\b{name}="([^"]*)"', tag)
    return m.group(1) if m else ""


def _img(m: re.Match) -> str:
    """An emoji as its own character, an inline image as [image], any other picture as its alt text."""
    tag = m.group(0)
    if "/AMSImage" in attr(tag, "itemtype"):
        return "[image]"
    return attr(tag, "alt")


def _reply(m: re.Match) -> str:
    """A quoted reply as "> who: what", one "> " per line, on lines of its own."""
    inner = m.group(1)
    who = re.search(r'(?is)<strong\b[^>]*itemprop="mri"[^>]*>(.*?)</strong>', inner)
    preview = re.search(r'(?is)<p\b[^>]*itemprop="preview"[^>]*>(.*?)</p>', inner)
    said = _untag(preview.group(1) if preview else inner)
    said = f"{_untag(who.group(1))}: {said}" if who and preview else said
    return "\n" + "\n".join(f"> {line}" for line in said.splitlines()) + "\n"


# A block tag, the space around which HTML does not show: "</li>\r\n<li>" is one line break, not two.
BLOCK = re.compile(r"(?i)\s*(</?(?:p|div|ul|ol|li|table|thead|tbody|tr|td|th|h[1-6]|blockquote)\b[^>]*>|<br\s*/?>)\s*")


ROW = re.compile(r"(?is)<tr\b[^>]*>(.*?)</tr>")
CELL = re.compile(r"(?is)<t([dh])\b[^>]*>(.*?)</t\1>")


def _row(m: re.Match) -> str:
    """A table row as one line, its cells separated by " | "; a cell's own line breaks become spaces."""
    cells = [" ".join(_untag(c.group(2)).split()) for c in CELL.finditer(m.group(1))]
    return " | ".join(cells) + "\n"


URI_BLOCK = re.compile(r"(?is)<URIObject\b[^>]*?(?:/>|>.*?</URIObject>)")


def _uri(m: re.Match) -> str:
    """A URIObject inside HTML as its label; a card with text as nothing, since `card_texts` reads it."""
    block = m.group(0)
    return "" if card_texts(block) else media_text(uri_kind(block) or "media", block, [], [])


# A mention span followed straight by another: Teams writes each word of a name as a span of its
# own, so two people mentioned one after the other would otherwise read as one run of names.
ADJACENT_MENTION = re.compile(
    r'(?is)(<span\b[^>]*itemtype="[^"]*/Mention"[^>]*>.*?</span>)(?=<span\b[^>]*itemtype="[^"]*/Mention")'
)


def _untag(content: str) -> str:
    """Message HTML as text, its entities still escaped: emoji, images and quotes kept as text, a
    table row as one line of cells, a URIObject in it as a label, and adjacent mentions apart."""
    content = URI_BLOCK.sub(_uri, content)
    content = ADJACENT_MENTION.sub(r"\1 ", content)
    content = BLOCK.sub(r"\1", content)
    content = ROW.sub(_row, content)
    content = REPLY.sub(_reply, content)
    content = IMG.sub(_img, content)
    content = EMOJI.sub(lambda m: attr(m.group(0), "alt"), content)
    content = re.sub(r"(?i)<br\s*/?>|</p>|</div>|</li>|</tr>|</h[1-6]>", "\n", content)
    content = re.sub(r"(?i)<li[^>]*>", "• ", content)
    content = re.sub(r"<[^>]+>", "", content)
    return re.sub(r"\n{3,}", "\n\n", content).strip()


def tidy(text: str) -> str:
    """`text` with Windows and old Mac line ends as "\\n", no space at the end of a line, a line of
    only spaces left empty, and at most one blank line in a row.

    The chat service puts "\\n\\r\\n\\n\\r\\n" between the paragraphs of a message, which would
    otherwise show as lines that hold only spaces.
    """
    text = text.replace("\r\n", "\n").replace("\r", "\n")
    text = "\n".join(line.rstrip() for line in text.split("\n"))
    return re.sub(r"\n{3,}", "\n\n", text).strip()


# A text that opens with one of these tags and closes a tag is HTML, whatever its message type says.
HTMLISH = re.compile(r"(?is)^\s*<(?:p|div|span|ul|ol|li|strong|b|i|em|a|br|table|h[1-6]|blockquote)\b[^>]*>.*</\w+>")


def text_of(content: str | None, mtype: str | None = "RichText/Html") -> str:
    """The text of a message: plain text as it is, HTML without its tags and entities, both tidied.

    A plain-text body or a card text that is HTML all the same (a Workflows alert), and HTML that
    was escaped twice, are read as HTML too: no tag ever reaches the text.
    """
    content = clean(content or "")
    if mtype and "Html" not in mtype and not HTMLISH.match(content):
        return tidy(content)  # plain text: a "<" or an "&amp;" in it is what the sender typed
    out = html.unescape(_untag(content))
    if HTMLISH.match(out):  # escaped twice: the first pass only unescaped the tags
        out = html.unescape(_untag(out))
    return tidy(out.replace("\xa0", " "))


def card_texts(content: str | None) -> list[str]:
    """The text of an Adaptive Card (Workflows alerts), which the chat service hides in <Swift b64="...">."""
    m = re.search(r'b64="([^"]+)"', content or "")
    if not m:
        return []
    try:
        card = json.loads(base64.b64decode(html.unescape(m.group(1))))
    except ValueError:
        return []
    out: list[str] = []

    def walk(o: Any) -> None:
        if isinstance(o, dict):
            if isinstance(o.get("text"), str) and o["text"].strip():
                out.append(text_of(o["text"]) if HTMLISH.match(o["text"]) else o["text"].strip())
            for v in o.values():
                walk(v)
        elif isinstance(o, list):
            for v in o:
                walk(v)

    walk(card)
    return out


def instant(ts: str | None) -> datetime | None:
    """An ISO date or time as an aware UTC datetime; one without an offset is taken as local time.

    None for an empty value; a ValueError for one that does not parse.
    """
    return datetime.fromisoformat(ts).astimezone(UTC) if ts else None


def utc(dt: datetime) -> str:
    """A time as the chat service writes it: UTC, to the millisecond, with a Z."""
    return dt.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%S.") + f"{dt.microsecond // 1000:03d}Z"


def stamp(ts: str | None) -> str | None:
    """A chat service time as cotilla writes every time it outputs: UTC, to the millisecond, with a Z.

    The chat service writes some times with seven digits of fraction ("…24.3330000Z") and others
    with three; both become "…24.333Z". None stays None, and a time that does not parse is kept as
    it is.
    """
    try:
        at = instant(ts)
    except ValueError:
        return ts
    return utc(at) if at else ts


def before(ts: str | None, since: datetime) -> bool:
    """Whether a chat service time comes before `since`; a missing time counts as before."""
    t = instant(ts)
    return t is None or t < since


def when(ts: str | None) -> str:
    return datetime.fromisoformat(ts).astimezone().strftime("%Y-%m-%d %H:%M") if ts else "?"


def kind(conv: dict) -> str:
    cid, tp = conv.get("id", ""), conv.get("threadProperties") or {}
    if cid.startswith("48:"):
        return "system"
    if cid.endswith("@thread.tacv2") or tp.get("groupId"):
        return "channel"
    if cid.endswith("@unq.gbl.spaces"):
        return "oneOnOne"
    if tp.get("meetingInfo") or "meeting" in (tp.get("threadType") or "").lower():
        return "meeting"
    return "group"


def is_mine(m: dict, me: str | None) -> bool:
    return bool(me) and (m.get("from") or "").endswith(me or "")


MEDIA = {"Media_GenericFile": "file", "Media_CallRecording": "recording", "Media_Card": "card"}
# The kind of a URIObject (a card, an image, a file, ...), by the first part of its type attribute,
# such as SWIFT in "SWIFT.1"; any other type is "" (media of no known kind).
URI_OBJECT = re.compile(r"(?is)^\s*<URIObject\b[^>]*>")
URI_KINDS = {"swift": "card", "picture": "image", "file": "file", "video": "video", "audio": "audio"}


def uri_kind(content: str) -> str | None:
    """The kind of a message whose content is a URIObject, whatever its message type says ("" for a
    type it does not know); None for any other content."""
    m = URI_OBJECT.match(content)
    if not m:
        return None
    return URI_KINDS.get(re.split(r"[./]", attr(m.group(0), "type"))[0].casefold(), "")


def ams_images(content: str | None) -> list[str]:
    """The URLs of the inline images (AMS objects) of a message's HTML."""
    tags = IMG.findall(content or "")
    return [html.unescape(attr(t, "src")) for t in tags if "/AMSImage" in attr(t, "itemtype") and attr(t, "src")]


# The hosts of the Teams media store: a message's inline images are on as-api.asm.skype.com (or a
# regional *.asm.skype.com), and the images cotilla uploads on *.asyncgw.teams.microsoft.com.
AMS_HOSTS = (".asm.skype.com", ".asyncgw.teams.microsoft.com")
AMS_PATH = re.compile(r"/v1/objects/([A-Za-z0-9-]+)(?:/views/[A-Za-z0-9_]+)?/?")


def ams_view(url: str, view: str) -> str:
    """The URL of one view (imgo, imgpsh_fullsize_anim, ...) of the AMS object an image URL names.

    Only an https URL on a media store host, whose path names an object, is taken: the skype token
    goes with the request, and a message, which anyone in the chat can write, says where it points.
    """
    parts = urlsplit(url)
    host = parts.hostname or ""
    m = AMS_PATH.fullmatch(parts.path)
    if parts.scheme != "https" or not host.endswith(AMS_HOSTS) or parts.port or not m:
        raise CotillaError(f"not a Teams media store image: {url!r}")
    return f"https://{host}/v1/objects/{m.group(1)}/views/{view}"


def xml_field(content: str, name: str) -> str | None:
    """The text of the first <name> element of `content`, unescaped and stripped; None when empty or missing."""
    m = re.search(rf"(?is)<{name}\b[^>]*>(.*?)</{name}>", content)
    value = html.unescape(m.group(1)).strip() if m else ""
    return value or None


CALL_TIME = "%m/%d/%Y %H:%M:%S"  # how an Event/Call message writes a time, in UTC: 10/27/2026 13:21:56
CALL_PART = re.compile(r"(?is)<part\b([^>]*)>(.*?)</part>")


def call_time(value: str | None) -> str | None:
    """A call message's time (UTC) as the chat service writes times; None for the 01/01/0001 placeholder."""
    try:
        at = datetime.strptime(value or "", CALL_TIME).replace(tzinfo=UTC)
    except ValueError:
        return None
    return None if at.year == 1 else utc(at)


def call_ended(content: str) -> bool:
    """Whether an Event/Call message says its call ended: by its callEventType, else by an <ended/>."""
    event = xml_field(content, "callEventType")
    if event:
        return event.casefold() == "callended"
    return "<ended" in content or 'type="ended"' in content


def call_info(content: str) -> dict:
    """What an Event/Call message says of its call.

    {callId, ended, startedAt, organizer, meetingType, seconds, participants}: `startedAt` is the
    conversationStartTime (UTC, None when missing or the placeholder), `seconds` the longest
    <duration> (None at a start), and `participants` the display names in its <partlist>, empty at
    a start.
    """
    secs = [float(d) for d in re.findall(r"<duration>([\d.]+)</duration>", content)]
    return {
        "callId": xml_field(content, "callId"),
        "ended": call_ended(content),
        "startedAt": call_time(xml_field(content, "conversationStartTime")),
        "organizer": xml_field(content, "organizerUpn"),
        "meetingType": xml_field(content, "meetingType"),
        "seconds": max(secs) if secs else None,
        "participants": [n for _, part in CALL_PART.findall(content) if (n := xml_field(part, "displayName"))],
    }


def call_names(content: str, me: str | None) -> dict[str, str]:
    """{MRI: display name} of the participants an Event/Call message lists, the user aside."""
    names = {}
    for attrs, part in CALL_PART.findall(content):
        mri, name = html.unescape(attr(attrs, "identity")), xml_field(part, "displayName")
        if mri and name and mri != me:
            names[mri] = name
    return names


def call_text(content: str) -> str:
    """ "[call ended, N min]" from an Event/Call message, or "[call started]"."""
    info = call_info(content)
    if not info["ended"]:
        return "[call started]"
    return f"[call ended, {round((info['seconds'] or 0) / 60)} min]"


def media_text(k: str, content: str, card: list[str], files: list) -> str:
    """The text of a file, a recording, a card or other media, whose URIObject holds none for a person."""
    name = html.unescape(attr(content, "v") or (files[0] if files else "") or "")
    title = (
        text_of(m.group(1)).removeprefix("Title: ") if (m := re.search(r"(?is)<Title>(.*?)</Title>", content)) else ""
    )
    shown = {
        "card": "\n".join(card) or "[card]",
        "image": "[image]",
        "file": f"[file: {name or title}]" if name or title else "[file]",
        "recording": f"[recording: {title or name}]",
    }
    return shown.get(k, f"[{k}]")


# The roster, topic and other control events of a thread, by the last part of their message type,
# as a person reads them; their content is XML (<addmember>…</addmember>), never something to show.
EVENTS = {
    "AddMember": "members added",
    "DeleteMember": "members removed",
    "MemberJoined": "member joined",
    "MemberLeft": "member left",
    "TopicUpdate": "topic changed",
    "HistoryDisclosedUpdate": "chat history shared",
    "PictureUpdate": "picture changed",
    "JoiningEnabledUpdate": "join link changed",
}
CONTROL = ("ThreadActivity/", "Control/")


def event_text(mtype: str | None) -> str | None:
    """A short text for a control event, such as "[members added]"; None for a message people wrote."""
    mtype = mtype or ""
    name = mtype.rsplit("/", 1)[-1]
    if not mtype.startswith(CONTROL) and name not in EVENTS:
        return None
    words = EVENTS.get(name) or re.sub(r"(?<=[a-z0-9])(?=[A-Z])", " ", name).lower() or "event"
    return f"[{words}]"


def preview_of(m: dict) -> str:
    """The text of a conversation's last message, as `simplify_msg` reads it: a control event as
    `event_text`, a call as `call_text`, an image or a file as a short label, never as XML, and a
    card (a Workflows alert) as the start of its text, on one line."""
    row = simplify_msg(m, None)
    return snippet(row["text"], "") if row["kind"] == "card" else row["text"] or ""


def kind_and_text(
    mtype: str, content: str, text: str, card: list[str], files: list, images: list[str]
) -> tuple[str, str]:
    """(kind, text) of a message: what it is, and a text that says so when it has none of its own.

    kind is text, image, file, card, call, recording, event (a roster or topic change), video,
    audio, media (another URIObject) or media:<subtype>. A content that is a URIObject is media,
    whatever `mtype` says. A card's text comes after the message's own text.
    """
    if event := event_text(mtype):
        return "event", event
    if mtype.startswith("Event/Call"):
        return "call", call_text(content)
    sub = mtype.removeprefix("RichText/")
    uri = uri_kind(content)
    media = sub.startswith(("Media_", "UriObject"))
    if media or uri is not None:
        k = "card" if card else MEDIA.get(sub) or uri or (f"media:{sub}" if media else "media")
        return k, media_text(k, content, card, files)
    text = "\n".join(filter(None, [text, *card]))
    if card:
        k = "card"
    elif images and not text.replace("[image]", "").strip():
        k, text = "image", text or "[image]"
    elif files and not text:
        k, text = "file", f"[file: {', '.join(filter(None, files))}]"
    else:
        k = "text"
    return k, text


MENTION = re.compile(r'(?is)<span\b[^>]*itemtype="[^"]*/Mention"[^>]*>(.*?)</span>')


def mentions_of(content: str, mentions: Any) -> list[dict]:
    """[{name, mri, type}] of the @mentions of a message: from its `mentions` property (a list, or that
    list as JSON), else from the Mention spans of its HTML, which name no MRI."""
    if isinstance(mentions, str):
        try:
            mentions = json.loads(mentions)
        except ValueError:
            mentions = None
    if isinstance(mentions, list) and mentions:
        return [
            {"name": x.get("displayName"), "mri": x.get("mri"), "type": x.get("mentionType") or "person"}
            for x in mentions
            if isinstance(x, dict)
        ]
    names = [html.unescape(_untag(n)) for n in MENTION.findall(content)]
    return [{"name": n, "mri": None, "type": "person"} for n in names if n]


def post_of(m: dict, conv: str | None = None) -> str | None:
    """The channel post a reply sits under: from its parentMessageId property, its conversationLink,
    or `conv` (`<id>;messageid=<post>`); None for a post or a chat message."""
    parent = (m.get("properties") or {}).get("parentMessageId")
    if parent and str(parent) != m.get("id"):
        return str(parent)
    for where in (m.get("conversationLink") or "", conv or ""):
        if ";messageid=" in where:
            return where.rsplit(";messageid=", 1)[1]
    return None


def link_of(m: dict, conv: str | None = None) -> str | None:
    """The Teams link of a message of `conv` (or of the conversation its conversationLink names)."""
    base = (conv or (m.get("conversationLink") or "").rsplit("/", 1)[-1]).split(";", 1)[0]
    return message_link(base, m["id"], post_of(m, conv)) if base and m.get("id") else None


def simplify_msg(m: dict, me: str | None, conv: str | None = None) -> dict:
    """A message as a row; `conv`, the conversation it was read from, gives its link."""
    props = m.get("properties") or {}
    files = props.get("files")
    try:
        files = [f.get("fileName") for f in json.loads(files)] if isinstance(files, str) else []
    except ValueError:
        files = []
    content = clean(m.get("content") or "")
    images = ams_images(content)
    k, body = kind_and_text(
        m.get("messagetype") or "", content, text_of(content, m.get("messagetype")), card_texts(content), files, images
    )
    deleted = bool(props.get("deletetime"))
    reactions = reactions_of(props.get("emotions"), me)
    mentions = mentions_of(content, props.get("mentions"))
    return cleaned(
        {
            "id": m.get("id"),
            "from": m.get("imdisplayname") or sender_mri(m),
            "fromId": sender_mri(m),
            "mine": is_mine(m, me),
            "created": stamp(m.get("originalarrivaltime") or m.get("composetime")),
            "type": m.get("messagetype"),
            "kind": k,
            "subject": props.get("subject"),
            "text": "[deleted]" if deleted else body,
            "card": k == "card",
            "files": files,
            "images": images,
            "deleted": deleted,
            "edited": bool(props.get("edittime")),
            "reactions": reactions,
            "mentions": mentions,
            "mentionsMe": bool(me) and any(x["mri"] == me for x in mentions),
            "postId": post_of(m, conv),
            "link": link_of(m, conv),
        }
    )


def chronological(messages: list[dict]) -> list[dict]:
    """Simplified `messages` oldest first, by when each arrived (`created`), then by id.

    The chat service does not always list a conversation in that order: a quoted reply can come
    before the message it was written after. An id of digits sorts as a number; a message with no
    readable time comes first.
    """

    def key(m: dict) -> tuple[datetime, int, str]:
        try:
            at = instant(m.get("created")) or datetime.min.replace(tzinfo=UTC)
        except ValueError:
            at = datetime.min.replace(tzinfo=UTC)
        mid = str(m.get("id") or "")
        return at, int(mid) if mid.isdigit() else -1, mid

    return sorted(messages, key=key)


SNIPPET = 200  # characters of a search hit's text around its match


def snippet(text: str | None, query: str, width: int = SNIPPET) -> str:
    """About `width` characters of `text` around the first case-folded match of `query`, on one line.

    Whitespace runs become one space, and "…" marks a cut at either end. Without a match (or with
    an empty query) it is the start of the text.
    """
    flat = " ".join((text or "").split())
    if len(flat) <= width:
        return flat
    q = " ".join(query.split())
    m = re.search(re.escape(q), flat, re.IGNORECASE) if q else None
    if m is None and q:
        folded = flat.casefold()
        at = folded.find(q.casefold())
        pos = at if at >= 0 and len(folded) == len(flat) else 0
    else:
        pos = m.start() if m else 0
    start = max(0, min(pos - (width - len(q)) // 2, len(flat) - width))
    out = flat[start : start + width]
    return ("…" if start else "") + out + ("…" if start + width < len(flat) else "")


def reactions_of(emotions: Any, me: str | None) -> list[dict]:
    """[{key, count, mine}] from a message's `emotions` (a list, or that list as a JSON string)."""
    if isinstance(emotions, str):
        try:
            emotions = json.loads(emotions)
        except ValueError:
            return []
    out = []
    for e in emotions if isinstance(emotions, list) else []:
        users = [u.get("mri") or "" for u in e.get("users") or [] if isinstance(u, dict)]
        if users:
            out.append({"key": e.get("key"), "count": len(users), "mine": bool(me) and me in users})
    return out


def reaction_key(emoji: str) -> str:
    """The Teams reaction key for an emoji (👍) or a key (like)."""
    e = emoji.strip().replace(VS16, "")
    key = REACTIONS.get(e, e.lower())
    if not REACTION_KEY.fullmatch(key):
        raise CotillaError(
            f"unknown reaction {emoji!r}; use a key such as {', '.join(sorted(set(REACTIONS.values())))}"
        )
    return key


def mri_of(user: str) -> str:
    """`8:orgid:<oid>` from an object id or an MRI."""
    oid = user.strip().lower().removeprefix("8:orgid:")
    if not OID.fullmatch(oid):
        raise CotillaError(f"{user!r} is not an Entra object id or an 8:orgid: MRI")
    return f"8:orgid:{oid}"


def image_info(data: bytes) -> tuple[str, int, int]:
    """(content type, width, height) of a PNG or JPEG."""
    if data[:8] == b"\x89PNG\r\n\x1a\n" and len(data) >= 24:
        return "image/png", int.from_bytes(data[16:20]), int.from_bytes(data[20:24])
    if data[:2] == b"\xff\xd8":
        i = 2
        while i + 9 < len(data):
            if data[i] != 0xFF:
                break
            marker, size = data[i + 1], int.from_bytes(data[i + 2 : i + 4])
            if marker in (0xC0, 0xC1, 0xC2):  # start of frame: height, then width
                return "image/jpeg", int.from_bytes(data[i + 7 : i + 9]), int.from_bytes(data[i + 5 : i + 7])
            i += 2 + size
    raise CotillaError("only PNG and JPEG images are supported")


IMAGE_MAGIC = ((b"\x89PNG\r\n\x1a\n", "image/png"), (b"\xff\xd8\xff", "image/jpeg"), (b"GIF8", "image/gif"))
IMAGE_EXT = {"image/png": "png", "image/jpeg": "jpg", "image/gif": "gif", "image/webp": "webp"}


def image_type(data: bytes, declared: str = "") -> str:
    """The content type of a downloaded image: `declared` when it is one of IMAGE_EXT, else what the
    first bytes say; a CotillaError for anything that is not a PNG, JPEG, GIF or WebP image."""
    if declared in IMAGE_EXT:
        return declared
    if data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return "image/webp"
    found = next((t for magic, t in IMAGE_MAGIC if data.startswith(magic)), None)
    if found is None:
        raise CotillaError(f"the media store gave {declared or 'no type'}, not a PNG, JPEG, GIF or WebP image")
    return found


def img_tag(url: str, width: int, height: int, alt: str = "") -> str:
    """An inline AMS image, scaled down to IMAGE_WIDTH."""
    if width > IMAGE_WIDTH:
        width, height = IMAGE_WIDTH, max(1, round(height * IMAGE_WIDTH / width))
    return (
        f'<p><img src="{html.escape(url)}" itemtype="http://schema.skype.com/AMSImage" itemscope="" '
        f'width="{width}" height="{height}" alt="{html.escape(alt)}"></p>'
    )


# The OneDrive folder the Teams client puts the files of a chat in; cotilla puts them there too.
CHAT_FILES = "Microsoft Teams Chat Files"


def file_property(item: dict, drive_url: str, link: dict) -> dict:
    """One entry of a message's `files` property, as the Teams client writes it for a file in a chat.

    `item` is the uploaded driveItem with its `sharepointIds`, `drive_url` the web URL of the user's
    OneDrive library (`.../Documents`) and `link` the sharing permission that `createLink` returned.
    The file's URL is built from the library and the name, as the Teams client builds it: Graph's own
    `webUrl` of an Office file opens the Office viewer instead of naming the file.
    """
    name, sp = item["name"], item["sharepointIds"]
    site = sp["siteUrl"].rstrip("/") + "/"
    url = f"{drive_url.rstrip('/')}/{quote(CHAT_FILES)}/{quote(name)}"
    ext = name.rsplit(".", 1)[-1].lower() if "." in name else ""
    uid = sp["listItemUniqueId"]
    return {
        "@type": "http://schema.skype.com/File",
        "version": 2,
        "id": uid,
        "itemid": uid,
        "fileName": name,
        "fileType": ext,
        "type": ext,
        "title": name,
        "state": "active",
        "baseUrl": site,
        "objectUrl": url,
        "fileInfo": {
            "itemId": item["id"],
            "fileUrl": url,
            "siteUrl": site,
            "serverRelativeUrl": "",
            "shareUrl": link["link"]["webUrl"],
            "shareId": link["id"],
        },
        "fileChicletState": {"serviceName": "p2p", "state": "active"},
        "permissionScope": "Organization",
        "sharepointIds": sp,
    }


def chatty(m: dict, include_deleted: bool = False) -> bool:
    """Whether a simplified message is one people wrote or a call, not a roster or topic event.

    A deleted message counts only with `include_deleted`.
    """
    return (m.get("type") or "").startswith(("RichText", "Text", "Event/Call")) and (
        include_deleted or not m["deleted"]
    )


def sender_mri(m: dict) -> str:
    """The MRI of a message's sender: the last part of its `from` URL."""
    return (m.get("from") or "").rsplit("/", 1)[-1]


def member_names(convs: list[dict], me: str | None) -> dict[str, str]:
    """{MRI: display name} of the people who wrote the last message of a conversation, the user aside."""
    names = {}
    for conv in convs:
        last = conv.get("lastMessage") or {}
        if last.get("imdisplayname") and sender_mri(last) and not is_mine(last, me):
            names[sender_mri(last)] = last["imdisplayname"]
    return names


def other_member(conv_id: str, me: str | None) -> str | None:
    """The other person of a one-on-one, from its id `19:<oid>_<oid>@unq.gbl.spaces`."""
    oids = conv_id.removeprefix("19:").removesuffix("@unq.gbl.spaces").split("_")
    mine = (me or "").rsplit(":", 1)[-1]
    others = [o for o in oids if o and o != mine]
    return f"8:orgid:{others[0]}" if len(oids) == 2 and len(others) == 1 else None


def names_in(messages: list[dict], me: str | None) -> dict[str, str]:
    """{MRI: display name} of the people other than the user who wrote any of `messages` (raw ones)."""
    return {
        sender_mri(m): m["imdisplayname"]
        for m in messages
        if m.get("imdisplayname") and sender_mri(m) and not is_mine(m, me)
    }


def one_on_one_title(conv_id: str, me: str | None, names: dict[str, str]) -> str:
    """A one-on-one's name: the other member's name as far as `names` knows it (under their MRI, or
    under 28: for a bot), else "1:1 with" the start of their object id, which tells two such
    chats apart without the whole conversation id."""
    other = other_member(conv_id, me)
    if other is None:
        return "1:1 (unknown)"
    oid = other.removeprefix("8:orgid:")
    bot = f"28:{oid}"  # a bot's MRI
    return names.get(other) or names.get(bot) or f"1:1 with {oid[:8]}"


def named(conv_id: str, title: str | None, me: str | None, names: dict[str, str]) -> str | None:
    """`title`, or, for a one-on-one that `title` does not name, the name `names` knows for it.

    Search and mentions call it with the names their own reads saw, which `list_chats` did not.
    """
    if kind({"id": conv_id}) != "oneOnOne" or (title and title != one_on_one_title(conv_id, me, {})):
        return title
    return one_on_one_title(conv_id, me, names)


def title_of(conv: dict, me: str | None, names: dict[str, str]) -> str:
    """A conversation's name, which never depends on who wrote last.

    A topic wins. A one-on-one is named after the other member, as far as `names` knows them; an
    untitled group or meeting is named after its kind, so a person's name never points at it.
    """
    tp = conv.get("threadProperties") or {}
    topic = tp.get("topic") or tp.get("spaceThreadTopic") or tp.get("topicThreadTopic")
    if topic:
        return topic
    k = kind(conv)
    if k == "oneOnOne":
        return one_on_one_title(conv["id"], me, names)
    return conv["id"] if k == "channel" else f"untitled {k}"


def summarise(conv: dict, me: str | None, names: dict[str, str] | None = None) -> dict:
    """One conversation as a row; `names` ({MRI: name}, from `member_names`) names its one-on-ones."""
    last = conv.get("lastMessage") or {}
    props = conv.get("properties") or {}
    horizon = (props.get("consumptionhorizon") or "").split(";")
    read_ms = int(horizon[1]) if len(horizon) > 1 and horizon[1].isdigit() else 0
    last_ts = last.get("originalarrivaltime") or last.get("composetime")
    last_ms = int(datetime.fromisoformat(last_ts).timestamp() * 1000) if last_ts else 0
    return cleaned(
        {
            "id": conv["id"],
            "title": title_of(conv, me, names if names is not None else member_names([conv], me)),
            "kind": kind(conv),
            "last": stamp(last_ts),
            "lastFrom": last.get("imdisplayname"),
            "lastMine": bool(last) and is_mine(last, me),
            "lastText": preview_of(last) if last else "",
            "unread": bool(last_ms and last_ms > read_ms and not is_mine(last, me)),
            "muted": props.get("alerts") == "false",
            "lastId": last.get("id"),
            "lastMs": last_ms,
            "readMs": read_ms,
        }
    )


def waiting_from(chats: list[dict], since: str, ignore: tuple[str, ...] = ()) -> list[dict]:
    """Chats and groups where someone else wrote last since `since` (an ISO time), oldest first.

    Times are compared as instants, whatever their offsets. The user's own last message is known by
    its sender id (`lastMine`), not by a display name that Teams may write differently; `ignore`
    leaves out other senders by name, such as bots.
    """
    start = instant(since) or datetime.min.replace(tzinfo=UTC)
    skip = {None, *ignore}
    out = [
        x
        for x in chats
        if x["kind"] in ("oneOnOne", "group")
        and not before(x["last"], start)
        and not x["lastMine"]
        and x["lastFrom"] not in skip
    ]
    return sorted(out, key=lambda x: instant(x["last"]) or start)


def move_actions(conv: str, target: str, current: list[str]) -> list[dict]:
    """CSA actions that put `conv` in section `target` only: a conversation lives in one user section."""
    acts = [] if target in current else [{"action": "AddItem", "folderId": target, "itemId": conv}]
    return acts + [{"action": "RemoveItem", "folderId": f, "itemId": conv} for f in current if f != target]


def reorder(order: list[str], first: list[str]) -> list[str]:
    """`order` with `first` moved to the top, after QuickViews; the server wants a permutation."""
    quick = [o for o in order if o.endswith("~QuickViews")]
    rest = [o for o in order if o not in first and o not in quick]
    return quick + [f for f in first if f in order] + rest


# A mention in markdown: @[Name], or @[Label](<object id or MRI>) for a person named by id. A "@\["
# is a literal "@[", since markdown reads "\[" as "[".
MENTION_REF = re.compile(r"(?<!\\)@\[([^\[\]\n]+)\](?:\(([^()\s]+)\))?")
MENTION_TYPE = "http://schema.skype.com/Mention"


# What of rendered markdown is not text: code, and a tag with its attributes.
NOT_TEXT = re.compile(r"(<code\b[^>]*>.*?</code>|<[^>]+>)", re.DOTALL)


def render(text: str) -> str:
    """Markdown as HTML, with raw HTML shown as text: `List<String>` stays, and a tag is not one."""
    md = markdown.Markdown(extensions=["fenced_code", "tables", "nl2br"])
    md.preprocessors.deregister("html_block")
    for name in ("html", "automail"):
        md.inlinePatterns.deregister(name)
    return md.convert(text)


def render_mentions(text: str) -> tuple[list[str], list[re.Match[str]]]:
    """`text` (markdown) as HTML cut at each mention outside code, and those mentions, in order.

    markdown itself says what is code: each @[...] goes through it as a word nobody writes, and one
    that comes out inside code (a span, a fence or an indented block) is put back as it was.
    """
    nonce = secrets.token_hex(6)
    refs: list[re.Match[str]] = []

    def mark(m: re.Match[str]) -> str:
        refs.append(m)
        return f"cotillamention{nonce}n{len(refs) - 1}x"

    out = render(MENTION_REF.sub(mark, text))
    word = re.compile(f"cotillamention{nonce}n(\\d+)x")
    pieces, found = [""], []
    for i, part in enumerate(NOT_TEXT.split(out)):
        if i % 2:
            pieces[-1] += word.sub(lambda m: html.escape(refs[int(m.group(1))].group(0)), part)
            continue
        for k, bit in enumerate(word.split(part)):
            if k % 2:
                found.append(refs[int(bit)])
                pieces.append("")
            else:
                pieces[-1] += bit
    return pieces, found


def mention_refs(text: str) -> list[tuple[str, str | None]]:
    """(label, object id or MRI, or None) of each mention of `text` (markdown) outside code, in order."""
    return [(m.group(1).strip(), m.group(2)) for m in render_mentions(text)[1]]


def mentions_property(mentions: list[dict]) -> str:
    """The `mentions` property of a message whose Nth Mention span (itemid N) names `mentions[N]`."""
    rows = [
        {"@type": MENTION_TYPE, "itemid": i, "mri": x["mri"], "mentionType": "person", "displayName": x["name"]}
        for i, x in enumerate(mentions)
    ]
    return json.dumps(rows, ensure_ascii=False)


def body_html(text: str, raw_html: bool = False, mentions: list[dict] | None = None) -> str:
    """The HTML a message is sent as: markdown, whose raw HTML is shown as text, or `text` as it is.

    Only `raw_html` lets HTML through, and it goes out unsanitised. With `mentions` ({name, mri},
    one for each of `mention_refs(text)`, in order), each @[...] becomes a Mention span of its name.
    """
    if raw_html:
        return text
    if mentions is None:
        return render(text)
    pieces, found = render_mentions(text)
    if len(found) != len(mentions):
        raise CotillaError(f"the text has {len(found)} mention(s), but {len(mentions)} were resolved")
    out = pieces[0]
    for i, (x, after) in enumerate(zip(mentions, pieces[1:], strict=True)):
        name = html.escape(x["name"], quote=False)
        out += f'<span itemtype="{MENTION_TYPE}" itemscope="" itemid="{i}">{name}</span>{after}'
    return out


REPLY_PREVIEW = 150  # characters of the quoted message that a reply shows, as the Teams client cuts it


def reply_quote(message: dict) -> str:
    """The quote a reply to `message` (a row of `simplify_msg`) starts with, as the Teams client writes it."""
    mid, mri = str(message["id"]), message["fromId"]
    if not mid.isdigit():
        raise CotillaError(f"cannot quote message {mid!r}: a message id is digits")
    who = html.escape(message["from"] or mri, quote=False)
    said = html.escape(snippet(message["text"], "", REPLY_PREVIEW), quote=False)
    return (
        f'<blockquote itemscope itemtype="http://schema.skype.com/Reply" itemid="{mid}">'
        f'<strong itemprop="mri" itemid="{html.escape(mri)}">{who}</strong>'
        f'<span itemprop="time" itemid="{mid}"></span>'
        f'<p itemprop="preview">{said}</p></blockquote>\n'
    )


def quoted_property(message: dict) -> list[dict]:
    """The `qtdMsgs` property of a reply to `message`: the message it quotes, by id, sender and time."""
    at = instant(message["created"])
    ms = int(at.timestamp() * 1000) if at else int(message["id"])
    return [{"messageId": int(message["id"]), "sender": message["fromId"], "time": ms}]


class Kept(NamedTuple):
    """What a message holds besides its text; see `besides_text`."""

    quote: str
    images: list[str]
    props: dict[str, Any]


def besides_text(raw: dict) -> Kept:
    """The quoted reply, the inline images and the properties that an edit of `raw` must send again.

    The images follow the text, as `op_send` writes them; `qtdMsgs` comes back as JSON text or as a
    list, and goes out as a list.
    """
    content = raw.get("content") or ""
    quoted = REPLY.search(content)
    images = [f"<p>{tag}</p>" for tag in IMG.findall(REPLY.sub("", content)) if ams_images(tag)]
    had = raw.get("properties") or {}
    props = {k: had[k] for k in ("importance", "subject", "files", "qtdMsgs") if had.get(k)}
    if isinstance(props.get("qtdMsgs"), str):
        with contextlib.suppress(ValueError):
            props["qtdMsgs"] = json.loads(props["qtdMsgs"])
    return Kept(quoted.group(0) + "\n" if quoted else "", images, props)


def kept_text(keeps: dict) -> str:
    """What `op_edit` says an edited message keeps besides its text, in words; "" for nothing."""
    parts = ["the quoted message"] if keeps["quote"] else []
    parts += [f"{keeps['images']} image(s)"] if keeps["images"] else []
    return ", ".join([*parts, *filter(None, keeps["files"])])


def thread_id(conv: str, thread: str | None) -> str:
    return f"{conv};messageid={thread}" if thread else conv


LINK = "https://teams.microsoft.com/l/message/"
CHAT_CONTEXT = quote(json.dumps({"contextType": "chat"}, separators=(",", ":")), safe="")


def message_link(conv: str, message: str, parent: str | None = None) -> str:
    """The Teams link that opens one message: in a channel, under its post `parent` (itself for a post)."""
    base = f"{LINK}{quote(conv, safe='')}/{quote(message, safe='')}"
    if conv.endswith("@thread.tacv2"):
        return f"{base}?parentMessageId={quote(parent or message, safe='')}"
    return f"{base}?context={CHAT_CONTEXT}"


def parse_link(url: str) -> tuple[str, str, str | None]:
    """(conversation id, message id, channel post id or None) of a Teams message link."""
    parts = urlsplit(url.strip())
    path = parts.path.removeprefix("/l/message/").split("/")
    if (
        parts.scheme != "https"
        or parts.netloc != "teams.microsoft.com"
        or not parts.path.startswith("/l/message/")
        or len(path) != 2
        or not all(path)
    ):
        raise CotillaError(f"not a Teams message link: {url!r}")
    conv, message = unquote(path[0]), unquote(path[1])
    parent = parse_qs(parts.query).get("parentMessageId", [None])[0]
    return conv, message, parent if parent and parent != message else None


def is_link(ref: str) -> bool:
    return ref.strip().startswith(LINK)
