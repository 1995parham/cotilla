"""The features for the daily triage: one message by id or link, catch-up, mentions, read marks,
edit and delete, and thread replies. Routes nobody has checked live run only with COTILLA_EXPERIMENTAL;
edit and delete were checked live on 2026-12-09 and run without it."""

import json
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from conftest import CHAT, ME, RecordingTeams

from cotilla import ops, text
from cotilla.errors import CotillaError
from cotilla.text import message_link, summarise, utc

PROD = "19:alerts-prod@thread.v2"
MSGS = f"{CHAT}/v1/users/ME/conversations/19%3Aalerts-prod%40thread.v2/messages"
ADA = "8:orgid:ada"


def raw(mid: str, text: str = "hi", sender: str = ADA, at: str = "2026-11-22T10:00:00.000Z", **extra) -> dict:
    """A chat service message, from Ada unless `sender` says otherwise."""
    return {
        "id": mid,
        "from": f"{CHAT}/v1/users/ME/contacts/{sender}",
        "imdisplayname": "Me" if sender == ME else "Ada Example",
        "originalarrivaltime": at,
        "messagetype": "RichText/Html",
        "content": text,
        **extra,
    }


def hours_ago(n: float) -> str:
    return utc(datetime.now(UTC) - timedelta(hours=n))


def conversation(cid: str, topic: str, age: float = 1, **last) -> dict:
    """A conversation whose last message, from Ada, came `age` hours ago."""
    message = raw("last", at=hours_ago(age)) | last
    return {"id": cid, "threadProperties": {"topic": topic}, "lastMessage": message}


def use(monkeypatch, conversations: list[dict] | None = None, messages: dict | None = None) -> RecordingTeams:
    fake = RecordingTeams(conversations=conversations, messages=messages)
    monkeypatch.setattr(ops, "Teams", lambda: fake)
    return fake


# one message by id


@pytest.mark.usefixtures("experimental")
def test_teams_message_gets_one_message_by_id(teams, http):
    http.get(f"{MSGS}/5", json=raw("5", "disk full"))
    assert teams.message(PROD, "5")["content"] == "disk full"


@pytest.mark.usefixtures("experimental")
def test_teams_message_refuses_an_answer_for_another_message(teams, http):
    http.get(f"{MSGS}/5", json={})
    with pytest.raises(CotillaError, match="no message 5"):
        teams.message(PROD, "5")


@pytest.mark.usefixtures("experimental")
def test_find_message_uses_the_direct_route(monkeypatch):
    fake = use(monkeypatch, messages={PROD: [raw("4"), raw("5", "disk full")]})
    assert ops.find_message(ops.Teams(), PROD, "5")["text"] == "disk full"
    assert fake.fetched == [(PROD, "5")]
    assert fake.read_messages == 0


@pytest.mark.usefixtures("experimental")
def test_find_message_falls_back_to_the_scan_on_404(teams, http):
    http.get(f"{MSGS}/5", status=404)
    http.get(MSGS, json={"messages": [raw("6"), raw("5", "disk full")]})
    assert ops.find_message(teams, PROD, "5")["text"] == "disk full"


def test_find_message_scans_without_the_flag(monkeypatch):
    fake = use(monkeypatch, messages={PROD: [raw("5", "disk full"), raw("6")]})
    assert ops.find_message(ops.Teams(), PROD, "5")["text"] == "disk full"
    assert fake.fetched == []


def test_find_message_names_how_far_it_looked(monkeypatch):
    use(monkeypatch, messages={PROD: [raw("6")]})
    with pytest.raises(CotillaError, match="no message 5 among the last 500"):
        ops.find_message(ops.Teams(), PROD, "5")


@pytest.mark.usefixtures("experimental")
def test_react_fetches_its_message_by_id(monkeypatch):
    fake = use(monkeypatch, messages={PROD: [raw("5", "disk full")]})
    r = ops.op_react(PROD, "5")
    assert r["text"] == "disk full"
    assert fake.fetched == [(PROD, "5")]


# get


def thread(n: int) -> list[dict]:
    """n messages of Ada, ids "1" (oldest) to str(n), a minute apart."""
    return [raw(str(i), f"message {i}", at=f"2026-11-22T10:{i:02d}:00.000Z") for i in range(1, n + 1)]


def test_get_one_message_by_chat_and_id(monkeypatch):
    use(monkeypatch, messages={PROD: thread(3)})
    r = ops.op_get(PROD, "2")
    assert r == {"id": PROD, "message": r["message"], "before": [], "after": []}
    assert r["message"]["text"] == "message 2"


def test_get_takes_a_link(monkeypatch):
    use(monkeypatch, messages={PROD: thread(3)})
    r = ops.op_get(message_link(PROD, "2"))
    assert r["id"] == PROD
    assert r["message"]["id"] == "2"


def test_get_a_context_window(monkeypatch):
    msgs = thread(9)
    msgs.insert(3, {**raw("x"), "messagetype": "ThreadActivity/AddMember"})  # an event does not count
    use(monkeypatch, messages={PROD: msgs})
    r = ops.op_get(PROD, "5", context=2)
    assert [m["id"] for m in r["before"]] == ["3", "4"]
    assert r["message"]["id"] == "5"
    assert [m["id"] for m in r["after"]] == ["6", "7"]


def test_get_a_context_window_at_the_ends(monkeypatch):
    use(monkeypatch, messages={PROD: thread(3)})
    assert [m["id"] for m in ops.op_get(PROD, "1", context=5)["after"]] == ["2", "3"]
    assert ops.op_get(PROD, "1", context=5)["before"] == []
    assert [m["id"] for m in ops.op_get(PROD, "3", context=5)["before"]] == ["1", "2"]


def test_get_reads_a_replys_context_in_its_thread(monkeypatch):
    channel = "19:general@thread.tacv2"
    fake = use(monkeypatch, messages={f"{channel};messageid=1": thread(3)})
    r = ops.op_get(message_link(channel, "2", parent="1"), context=1)
    assert [m["id"] for m in (*r["before"], r["message"], *r["after"])] == ["1", "2", "3"]
    assert fake.read_messages == 3


def test_get_names_a_missing_message(monkeypatch):
    use(monkeypatch, messages={PROD: thread(2)})
    with pytest.raises(CotillaError, match="no message 9 among the last 500"):
        ops.op_get(PROD, "9", context=1)


@pytest.mark.parametrize("context", [-1, 51])
def test_get_bounds_the_context(context):
    with pytest.raises(CotillaError, match="context must be between 0 and 50"):
        ops.op_get(PROD, "1", context)


def test_get_needs_a_message_id_or_a_link():
    with pytest.raises(CotillaError, match="give a message id"):
        ops.op_get(PROD)


# mentions

FIXTURES = Path(__file__).parent / "fixtures"
FEED = f"{CHAT}/v1/users/ME/conversations/48%3Anotifications/messages"


@pytest.mark.usefixtures("experimental")
def test_mentions_read_the_activity_feed(teams, http, monkeypatch):
    monkeypatch.setattr(ops, "Teams", lambda: teams)
    http.get(FEED, json=json.loads((FIXTURES / "notifications.json").read_text()))
    r = ops.op_mentions(days=36500, kinds=ops.ACTIVITIES)
    assert r["source"] == "feed"
    assert r["skipped"] == []
    assert r["truncated"] is False
    assert r["mentions"] == [
        {
            "kind": "mention",
            "activity": "mention",
            "chat": "General",
            "chatId": "19:general@thread.tacv2",
            "id": "1700000000500",
            "from": "Ada Example",
            "created": "2026-11-30T10:05:00.000Z",
            "text": "Me can you look at node-1?",
            "link": message_link("19:general@thread.tacv2", "1700000000500", parent="1700000000000"),
        },
        {
            "kind": "reaction",
            "activity": "reactionInChat",
            "chat": None,
            "chatId": PROD,
            "id": "1700000000004",
            "from": "Bo Example",
            "created": "2026-11-30T09:00:00.000Z",
            "text": "disk full",
            "link": message_link(PROD, "1700000000004"),
        },
    ]


def test_feed_row_skips_what_is_not_an_activity():
    assert ops.feed_row({"properties": {"activity": 3}}) is None
    assert ops.feed_row({"properties": {"activity": {"activityType": "mention"}}}) is None


def mentioning(mid: str, who: str, age: float) -> dict:
    mentions = json.dumps([{"mri": who, "displayName": "x", "mentionType": "person"}])
    return raw(mid, f"<p>x</p>{mid}", at=hours_ago(age), properties={"mentions": mentions})


def scan_fixture(monkeypatch) -> RecordingTeams:
    return use(
        monkeypatch,
        conversations=[conversation(PROD, "alerts-prod", 1), conversation("19:old@thread.v2", "old", 24 * 30)],
        messages={
            PROD: [
                mentioning("1", ME, 3),
                mentioning("2", ADA, 2),
                raw("3", at=hours_ago(1.5)),
                mentioning("4", ME, 1),
            ],
            "19:old@thread.v2": [mentioning("9", ME, 24 * 30)],
        },
    )


def test_mentions_scan_the_chats_without_the_flag(monkeypatch):
    fake = scan_fixture(monkeypatch)
    r = ops.op_mentions()
    assert r["source"] == "scan"
    assert [(m["kind"], m["chat"], m["id"]) for m in r["mentions"]] == [
        ("mention", "alerts-prod", "4"),
        ("mention", "alerts-prod", "1"),
    ]
    assert r["mentions"][0]["link"] == message_link(PROD, "4")
    assert fake.read_messages == 4  # the chat quiet for a month is not read


def test_mentions_cap_at_the_limit(monkeypatch):
    scan_fixture(monkeypatch)
    r = ops.op_mentions(limit=1)
    assert [m["id"] for m in r["mentions"]] == ["4"]
    assert r["truncated"] is True


def test_my_own_mention_of_myself_is_left_out(monkeypatch):
    use(
        monkeypatch,
        conversations=[conversation(PROD, "alerts-prod", 1)],
        messages={PROD: [{**mentioning("1", ME, 1), "from": f"{CHAT}/v1/users/ME/contacts/{ME}"}]},
    )
    assert ops.op_mentions()["mentions"] == []


@pytest.mark.usefixtures("experimental")
def test_mentions_fall_back_to_the_scan_when_the_feed_fails(monkeypatch):
    fake = scan_fixture(monkeypatch)
    real_pages = fake.pages

    def pages(conv, since):
        if conv == ops.FEED:
            raise CotillaError("chatsvc GET … -> HTTP 403")
        return real_pages(conv, since)

    monkeypatch.setattr(fake, "pages", pages)
    r = ops.op_mentions()
    assert r["source"] == "scan"
    assert [m["id"] for m in r["mentions"]] == ["4", "1"]
    assert r["skipped"] == [{"chatId": ops.FEED, "chat": "activity feed", "error": "chatsvc GET … -> HTTP 403"}]


def test_mentions_name_a_chat_they_could_not_read(monkeypatch):
    fake = scan_fixture(monkeypatch)

    def pages(*_args):
        raise CotillaError("HTTP 403")

    monkeypatch.setattr(fake, "pages", pages)
    assert ops.op_mentions()["skipped"] == [{"chatId": PROD, "chat": "alerts-prod", "error": "HTTP 403"}]


def test_mentions_need_a_limit_of_one():
    with pytest.raises(CotillaError, match="limit must be at least 1"):
        ops.op_mentions(limit=0)


# catchup


def read_up_to(conv: dict, at: str) -> dict:
    """`conv` with its read mark at the time `at`."""
    ms = int(datetime.fromisoformat(at).timestamp() * 1000)
    return conv | {"properties": {"consumptionhorizon": f"{ms};{ms};x"}}


def catchup_fixture(monkeypatch) -> RecordingTeams:
    """Three unread chats, a read one and a muted read one; prod has 4 new messages and an old one."""
    old, mark = hours_ago(5), hours_ago(4)
    prod = [raw("1", "old", at=old), raw("m", "mine", sender=ME, at=hours_ago(3.5))]
    prod += [raw(str(i), f"new {i}", at=hours_ago(4 - i * 0.5)) for i in range(2, 6)]
    prod.insert(3, {**raw("e", at=hours_ago(3.1)), "messagetype": "ThreadActivity/AddMember"})
    return use(
        monkeypatch,
        conversations=[
            read_up_to(conversation(PROD, "alerts-prod", 1.5), mark),
            conversation("19:stage@thread.v2", "alerts-stage", 2) | {"properties": {}},
            conversation("19:people@thread.v2", "people", 3),
            read_up_to(conversation("19:quiet@thread.v2", "quiet", 6), mark),
        ],
        messages={
            PROD: prod,
            "19:stage@thread.v2": [raw("s", "stage down", at=hours_ago(2))],
            "19:people@thread.v2": [raw("p", "lunch?", at=hours_ago(3))],
        },
    )


def test_catchup_reads_each_unread_chat_after_its_mark(monkeypatch):
    catchup_fixture(monkeypatch)
    r = ops.op_catchup()
    assert r["skipped"] == []
    assert [(x["chat"], [m["id"] for m in x["messages"]], x["more"]) for x in r["chats"]] == [
        ("alerts-prod", ["2", "3", "4", "5"], False),
        ("alerts-stage", ["s"], False),
        ("people", ["p"], False),
    ]
    assert set(r["chats"][0]["messages"][0]) == set(ops.COMPACT)


def test_catchup_caps_each_chat(monkeypatch):
    catchup_fixture(monkeypatch)
    (prod, *_) = ops.op_catchup(per_chat=2)["chats"]
    assert [m["id"] for m in prod["messages"]] == ["4", "5"]
    assert prod["more"] is True


def test_catchup_full_rows(monkeypatch):
    catchup_fixture(monkeypatch)
    (prod, *_) = ops.op_catchup(compact=False)["chats"]
    assert "link" in prod["messages"][0]


def test_catchup_filters_by_section(monkeypatch):
    fake = catchup_fixture(monkeypatch)
    fake._folders = {
        "conversationFolders": [
            {"name": "Alerts", "conversationFolderItems": [{"conversationId": PROD}, {"conversationId": "19:x"}]},
            {"name": "People", "conversationFolderItems": [{"conversationId": "19:people@thread.v2"}]},
        ]
    }
    assert [x["chat"] for x in ops.op_catchup(section="alert")["chats"]] == ["alerts-prod"]
    with pytest.raises(CotillaError, match="no section matches 'nope'"):
        ops.op_catchup(section="nope")


def test_catchup_names_a_chat_it_could_not_read(monkeypatch):
    fake = catchup_fixture(monkeypatch)
    real_pages = fake.pages

    def pages(conv, since):
        if conv == PROD:
            raise CotillaError("HTTP 403")
        return real_pages(conv, since)

    monkeypatch.setattr(fake, "pages", pages)
    r = ops.op_catchup()
    assert [x["chat"] for x in r["chats"]] == ["alerts-stage", "people"]
    assert r["skipped"] == [{"chatId": PROD, "chat": "alerts-prod", "error": "HTTP 403"}]


def test_catchup_needs_one_message_per_chat():
    with pytest.raises(CotillaError, match="per_chat must be at least 1"):
        ops.op_catchup(per_chat=0)


# read up to a message, and unread


def horizons(fake: RecordingTeams) -> list[tuple[str, str]]:
    return [(c[1], c[3]) for c in fake.calls if c[:1] == ("set_property",) and c[2] == "consumptionhorizon"]


def read_fixture(monkeypatch) -> RecordingTeams:
    msgs = [raw("1", at="2026-11-22T10:00:00.000Z"), raw("2", at="2026-11-22T10:01:00.000Z")]
    msgs.append(raw("3", at="2026-11-22T10:02:00.000Z"))
    return use(
        monkeypatch,
        conversations=[conversation(PROD, "alerts-prod", 1) | {"lastMessage": msgs[-1]}],
        messages={PROD: msgs},
    )


@pytest.fixture
def now(monkeypatch) -> int:
    monkeypatch.setattr(ops.time, "time", lambda: 1_800_000_000.0)
    return 1_800_000_000_000


def test_read_marks_up_to_the_last_message(monkeypatch, now):
    fake = read_fixture(monkeypatch)
    r = ops.op_read(["alerts-prod"])
    assert r == {"read": [PROD], "upTo": {PROD: "3"}, "skipped": []}
    assert horizons(fake) == [(PROD, f"{ops.ms_of('2026-11-22T10:02:00.000Z')};{now};3")]


@pytest.mark.usefixtures("experimental", "now")
def test_read_until_a_message(monkeypatch):
    fake = read_fixture(monkeypatch)
    r = ops.op_read(["alerts-prod"], until="2")
    assert r["upTo"] == {PROD: "2"}
    assert horizons(fake) == [(PROD, "1795341660000;1795341660000;2")]


@pytest.mark.usefixtures("experimental", "now")
def test_read_until_leaves_the_later_messages_unread(monkeypatch):
    fake = read_fixture(monkeypatch)
    ops.op_read(["alerts-prod"], until="2")
    ((_, horizon),) = horizons(fake)
    conv = fake._conversations[0] | {"properties": {"consumptionhorizon": horizon}}
    assert summarise(conv, ME)["unread"] is True


@pytest.mark.usefixtures("experimental")
def test_read_until_an_unknown_message_raises(monkeypatch):
    fake = read_fixture(monkeypatch)
    with pytest.raises(CotillaError, match="no message 9"):
        ops.op_read(["alerts-prod"], until="9")
    assert horizons(fake) == []


@pytest.mark.usefixtures("experimental")
def test_unread_moves_the_mark_before_the_last_message(monkeypatch):
    fake = read_fixture(monkeypatch)
    r = ops.op_read(["alerts-prod"], unread=True)
    assert r["upTo"] == {PROD: "2"}
    assert horizons(fake) == [(PROD, "1795341660000;1795341660000;2")]


@pytest.mark.usefixtures("experimental")
def test_unread_of_a_chat_with_one_message(monkeypatch):
    only = raw("1")
    fake = use(monkeypatch, conversations=[conversation(PROD, "p") | {"lastMessage": only}], messages={PROD: [only]})
    assert ops.op_read([PROD], unread=True)["upTo"] == {PROD: None}
    assert horizons(fake) == [(PROD, "0;0;0")]


@pytest.mark.parametrize("kw", [{"until": "2"}, {"unread": True}])
def test_until_and_unread_are_experimental(kw):
    with pytest.raises(CotillaError, match="COTILLA_EXPERIMENTAL=1"):
        ops.op_read([PROD], **kw)


@pytest.mark.usefixtures("experimental")
def test_until_takes_one_chat_and_not_unread():
    with pytest.raises(CotillaError, match="exactly one chat"):
        ops.op_read([PROD, "19:b@thread.v2"], until="2")
    with pytest.raises(CotillaError, match="not both"):
        ops.op_read([PROD], until="2", unread=True)


# edit and delete


def mine_fixture(monkeypatch) -> RecordingTeams:
    msgs = [raw("1", "<p>teh disk</p>", sender=ME), raw("2", "<p>not mine</p>")]
    msgs.append(raw("3", "<p>gone</p>", sender=ME, properties={"deletetime": "1"}))
    return use(monkeypatch, conversations=[conversation(PROD, "alerts-prod")], messages={PROD: msgs})


def test_edit_is_a_dry_run_until_yes(monkeypatch):
    fake = mine_fixture(monkeypatch)
    r = ops.op_edit("alerts-prod", "1", "the disk")
    assert r["dryRun"] is True
    assert r["was"] == "teh disk"
    assert r["html"] == "<p>the disk</p>"
    assert (r["chat"], r["title"]) == (PROD, "alerts-prod")
    assert fake.calls == []
    ops.op_edit("alerts-prod", "1", "the disk", yes=True, confirm=r["confirm"])
    assert fake.calls == [("edit", PROD, "1", "<p>the disk</p>")]


def test_edit_keeps_the_quote_the_images_and_the_files(monkeypatch):
    quote = text.reply_quote({"id": "7", "fromId": "8:orgid:ada", "from": "Ada", "text": "which disk?"})
    img = text.img_tag("https://eu-api.asm.skype.com/v1/objects/0-weu-d1/views/imgo", 80, 40, "graph")
    files = json.dumps([{"fileName": "plan.pdf"}])
    quoted = [{"messageId": 7, "sender": "8:orgid:ada", "time": 7}]
    props = {"files": files, "qtdMsgs": json.dumps(quoted), "subject": "Disk", "edittime": "1", "emotions": []}
    msgs = [raw("1", quote + "<p>teh disk</p>" + img, sender=ME, properties=props)]
    fake = use(monkeypatch, conversations=[conversation(PROD, "alerts-prod")], messages={PROD: msgs})
    r = ops.op_edit("alerts-prod", "1", "the disk")
    assert r["keeps"] == {"quote": True, "images": 1, "files": ["plan.pdf"]}
    assert r["html"] == quote + "<p>the disk</p>" + img
    ops.op_edit("alerts-prod", "1", "the disk", yes=True, confirm=r["confirm"])
    kept = {"files": files, "qtdMsgs": quoted, "subject": "Disk"}
    assert fake.calls == [("edit", PROD, "1", r["html"], kept)]


def test_delete_is_a_dry_run_until_yes(monkeypatch):
    fake = mine_fixture(monkeypatch)
    r = ops.op_delete("alerts-prod", "1")
    assert r["dryRun"] is True
    assert r["text"] == "teh disk"
    assert fake.calls == []
    ops.op_delete("alerts-prod", "1", yes=True, confirm=r["confirm"])
    assert fake.calls == [("delete", PROD, "1")]


@pytest.mark.parametrize(
    "op",
    [lambda: ops.op_edit(PROD, "2", "x", yes=True), lambda: ops.op_delete(PROD, "2", yes=True)],
    ids=["edit", "delete"],
)
def test_edit_and_delete_refuse_a_message_that_is_not_mine(monkeypatch, op):
    fake = mine_fixture(monkeypatch)
    with pytest.raises(CotillaError, match=r"is from Ada Example: you can \w+ only your own messages"):
        op()
    assert fake.calls == []


def test_edit_refuses_a_deleted_message(monkeypatch):
    mine_fixture(monkeypatch)
    with pytest.raises(CotillaError, match="already deleted"):
        ops.op_edit(PROD, "3", "x")


def test_edit_confirm_binds_the_text_and_the_message(monkeypatch):
    fake = mine_fixture(monkeypatch)
    token = ops.op_edit(PROD, "1", "the disk")["confirm"]
    with pytest.raises(CotillaError, match="changed since the preview"):
        ops.op_edit(PROD, "1", "the disks", yes=True, confirm=token)
    delete = ops.op_delete(PROD, "1")["confirm"]
    assert delete != token
    with pytest.raises(CotillaError, match="changed since the preview"):
        ops.op_delete(PROD, "1", yes=True, confirm=token)
    assert fake.calls == []


def test_the_edit_request(teams, http):
    http.put(f"{MSGS}/1", status=200)
    teams.edit(PROD, "1", "<p>the disk</p>")
    body = json.loads(http.calls[0].request.body)
    assert body["content"] == "<p>the disk</p>"
    assert body["messagetype"] == "RichText/Html"
    assert body["skypeeditedid"] == "1"
    assert body["imdisplayname"] == "Me"
    assert body["clientmessageid"].isdigit()


def test_the_delete_request(teams, http):
    http.delete(f"{MSGS}/1", status=200)
    teams.delete(PROD, "1")
    assert http.calls[0].request.method == "DELETE"


# thread replies

CHANNEL = "19:general@thread.tacv2"


def channel_fixture(monkeypatch) -> RecordingTeams:
    raw_messages = json.loads((FIXTURES / "channel.json").read_text())["messages"]
    replies = [m for m in raw_messages if m["id"] in {"1700000000100", "1700000000300"}]
    return use(
        monkeypatch,
        messages={CHANNEL: raw_messages[::-1], f"{CHANNEL};messageid=1700000000000": replies[::-1]},
    )


def test_a_channel_history_counts_the_replies_of_each_post(monkeypatch):
    channel_fixture(monkeypatch)
    got = ops.op_history(CHANNEL)["messages"]
    assert [(m["id"], m["postId"], m.get("replyCount")) for m in got] == [
        ("1700000000000", None, 2),
        ("1700000000100", "1700000000000", None),
        ("1700000000200", None, 0),
        ("1700000000300", "1700000000000", None),
    ]
    assert got[1]["link"] == message_link(CHANNEL, "1700000000100", parent="1700000000000")


def test_a_compact_channel_history_keeps_the_thread_fields(monkeypatch):
    channel_fixture(monkeypatch)
    got = ops.op_history(CHANNEL, compact=True)["messages"]
    assert got[0] == {
        "id": "1700000000000",
        "from": "Ada Example",
        "created": "2026-11-30T10:00:00.000Z",
        "kind": "text",
        "text": "the post",
        "files": [],
        "reactions": [],
        "replyCount": 2,
    }
    assert got[1]["postId"] == "1700000000000"
    assert "replyCount" not in got[1]


def test_replies_read_the_thread_of_a_post(monkeypatch):
    channel_fixture(monkeypatch)
    got = ops.op_replies(CHANNEL, "1700000000000")
    assert [m["text"] for m in got["messages"]] == ["first reply", "second reply"]
    assert all("replyCount" not in m for m in got["messages"])


def test_a_chat_history_has_no_reply_counts(monkeypatch):
    use(monkeypatch, messages={PROD: [raw("1")]})
    (m,) = ops.op_history(PROD)["messages"]
    assert "replyCount" not in m
    assert m["postId"] is None
