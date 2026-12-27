"""The export of a conversation, the search index on disk, and who is in a chat."""

import json
import stat
from datetime import UTC, datetime, timedelta

import pytest

from cotilla import archive, cli
from cotilla.errors import CotillaError
from cotilla.ops import op_members

ALERTS, TEAM = "19:alerts@thread.v2", "19:team@thread.v2"


def raw(days_ago: float, text: str, who: str = "ada", **props) -> dict:
    at = datetime.now(UTC) - timedelta(days=days_ago)
    return {
        "id": str(int(at.timestamp() * 1000)),
        "from": f"https://emea.ng.msg.teams.microsoft.com/v1/users/ME/contacts/8:orgid:{who}",
        "imdisplayname": who.title(),
        "originalarrivaltime": at.strftime("%Y-%m-%dT%H:%M:%S.%f0Z"),
        "content": text,
        "messagetype": "Text",
        "properties": props,
    }


@pytest.fixture
def chats(recording):
    recording._conversations = [
        {"id": ALERTS, "threadProperties": {"topic": "alerts-prod"}},
        {"id": TEAM, "threadProperties": {"topic": "Team"}},
    ]
    recording._messages = {
        ALERTS: [raw(500, "disk ancient"), raw(100, "Disk old"), raw(3, "cpu"), raw(0.5, "disk new")],
        TEAM: [raw(2, "the disk of the team", "grace")],
    }
    return recording


def found(query: str, **kw) -> list[str]:
    return [h["snippet"] for h in archive.op_search_index(query, **kw)["hits"]]


@pytest.mark.usefixtures("chats")
def test_export_writes_every_message_privately(tmp_path):
    out = tmp_path / "alerts.jsonl"
    done = archive.op_export("alerts-prod", out)
    assert (done["messages"], done["chat"]) == (4, "alerts-prod")
    assert json.loads(out.read_text().splitlines()[0])["text"] == "disk ancient"
    assert stat.S_IMODE(out.stat().st_mode) == 0o600


@pytest.mark.usefixtures("chats")
def test_export_replaces_a_file_only_when_told(tmp_path):
    out = tmp_path / "alerts.md"
    out.write_text("mine")
    with pytest.raises(CotillaError, match="exists"):
        archive.op_export("alerts-prod", out, "md")
    assert out.read_text() == "mine"
    archive.op_export("alerts-prod", out, "md", force=True)
    assert out.read_text().startswith("# alerts-prod\n\n**Ada** — ")


@pytest.mark.usefixtures("chats")
def test_export_keeps_to_its_window(tmp_path, capsys):
    day = (datetime.now(UTC) - timedelta(days=200)).date().isoformat()
    until = (datetime.now(UTC) - timedelta(days=1)).date().isoformat()
    out = tmp_path / "x.jsonl"
    cli.main(["export", "--chat", "alerts-prod", "--out", str(out), "--since", day, "--until", until])
    assert "exported 2 messages of alerts-prod" in capsys.readouterr().out
    with pytest.raises(CotillaError, match="not an ISO date"):
        archive.op_export("alerts-prod", tmp_path / "y", since="last week")


@pytest.mark.usefixtures("chats")
def test_search_needs_an_index():
    with pytest.raises(CotillaError, match="nothing is indexed"):
        archive.op_search_index("disk")
    with pytest.raises(CotillaError, match="nothing is indexed"):
        archive.op_index()
    assert not archive.index_path().exists()


@pytest.mark.usefixtures("chats")
def test_the_index_holds_only_the_named_chats():
    done = archive.op_index(["alerts-prod"])
    assert done == {
        "chats": [{"chatId": ALERTS, "chat": "alerts-prod", "messages": 3, "new": 3}],
        "skipped": [],
    }
    assert found("DISK") == ["disk new", "Disk old"]
    assert stat.S_IMODE(archive.index_path().stat().st_mode) == 0o600


def test_an_update_adds_edits_and_deletes_and_reads_only_the_last_day(chats):
    archive.op_index(["alerts-prod"])
    new = chats._messages[ALERTS][-1]
    chats._messages[ALERTS][-1] = {**new, "content": "disk fixed"}
    gone = raw(0.2, "disk gone")
    chats._messages[ALERTS] += [gone, raw(0.1, "disk again")]
    chats.read_messages = 0
    assert archive.op_index()["chats"][0]["new"] == 2
    assert chats.read_messages == 3
    assert found("disk") == ["disk again", "disk gone", "disk fixed", "Disk old"]
    chats._messages[ALERTS][-2] = {**gone, "properties": {"deletetime": "1"}}
    archive.op_index()
    assert "disk gone" not in found("disk")


@pytest.mark.usefixtures("chats")
def test_more_days_read_an_indexed_chat_further_back():
    archive.op_index(["alerts-prod"], days=10)
    assert found("disk") == ["disk new"]
    archive.op_index(days=600)
    assert found("disk") == ["disk new", "Disk old", "disk ancient"]
    assert found("disk", days=200) == ["disk new", "Disk old"]
    with pytest.raises(CotillaError, match="at least 1"):
        archive.op_index(days=0)


def test_a_chat_that_cannot_be_read_keeps_what_it_had(chats, monkeypatch):
    archive.op_index(["alerts-prod", "Team"])
    read = chats.pages

    def pages(conv, since):
        if conv == ALERTS:
            raise CotillaError("HTTP 403")
        return read(conv, since)

    monkeypatch.setattr(chats, "pages", pages)
    done = archive.op_index()
    assert [x["chat"] for x in done["chats"]] == ["Team"]
    assert done["skipped"][0]["error"] == "HTTP 403"
    assert len(found("disk")) == 3


def test_persian_is_found_whatever_the_keyboard(chats):
    chats._messages[TEAM].append(raw(1, "گزارش كاري می\u200cرسد"))
    archive.op_index(["Team"])
    assert archive.op_search_index("کاری میرسد")["total"] == 1


def test_a_percent_sign_is_only_a_character(chats):
    chats._messages[TEAM].append(raw(1, "cpu at 90%"))
    archive.op_index(["Team"])
    assert found("90%") == ["cpu at 90%"]
    assert found("%") == ["cpu at 90%"]


@pytest.mark.usefixtures("chats")
def test_the_limit_says_that_more_exist():
    archive.op_index(["alerts-prod", "Team"])
    got = archive.op_search_index("disk", limit=1, full=True)
    assert (got["total"], got["truncated"], got["hits"][0]["text"]) == (3, True, "disk new")
    with pytest.raises(CotillaError, match="at least 1"):
        archive.op_search_index("disk", limit=0)


@pytest.mark.usefixtures("chats")
def test_a_dropped_chat_leaves_no_text_in_the_file(capsys):
    archive.op_index(["alerts-prod", "Team"])
    with pytest.raises(CotillaError, match="not in the index"):
        archive.op_unindex(["nobody"])
    cli.main(["index", "--drop", "Team"])
    assert "removed Team" in capsys.readouterr().out
    assert b"the disk of the team" not in archive.index_path().read_bytes()
    assert len(found("disk")) == 2


@pytest.mark.usefixtures("chats")
def test_a_damaged_index_is_named():
    path = archive.index_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("not a database, but long enough to have a header " * 10)
    with pytest.raises(CotillaError, match="index --delete"):
        archive.op_search_index("disk")


@pytest.mark.usefixtures("chats")
def test_the_commands(capsys):
    cli.main(["index", "--chat", "alerts-prod"])
    cli.main(["search", "--local", "--query", "cpu"])
    out = capsys.readouterr().out
    assert "alerts-prod: 3 messages, 3 new" in out
    assert "in alerts-prod" in out
    cli.main(["index", "--delete"])
    cli.main(["index", "--delete"])
    assert capsys.readouterr().out == "deleted the search index\nthere is no search index\n"


def test_members_are_named_from_the_messages(chats, capsys):
    chats.rosters = {TEAM: ["8:orgid:me", "8:orgid:grace", "8:orgid:silent"]}
    assert op_members("Team") == {
        "id": TEAM,
        "title": "Team",
        "partial": False,
        "members": [
            {"name": "Grace", "mri": "8:orgid:grace", "me": False},
            {"name": "Me", "mri": "8:orgid:me", "me": True},
            {"name": None, "mri": "8:orgid:silent", "me": False},
        ],
    }
    cli.main(["members", "--chat", "Team"])
    assert "Me (you)" in capsys.readouterr().out


def test_a_channel_says_that_its_members_are_partial(chats, capsys):
    channel = "19:general@thread.tacv2"
    chats.rosters = {channel: ["8:orgid:me"]}
    cli.main(["members", "--chat", channel])
    assert "only some" in capsys.readouterr().err
