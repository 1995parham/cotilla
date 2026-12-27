"""Files attached to a message: the `files` property, the Graph upload and link, `send --file` and the tool."""

import asyncio
import json
from pathlib import Path
from typing import Any

import pytest
from mcp import Client
from mcp.types import CallToolResult, ElicitResult, TextContent
from responses import matchers

from cotilla import cli, client, config, ops, server, text
from cotilla.errors import CotillaError

PROD = "19:prod@thread.v2"
CHANNEL = "19:general@thread.tacv2"
DRIVE = "https://acme-my.sharepoint.com/personal/me_acme_example/Documents"
SITE = "https://acme-my.sharepoint.com/personal/me_acme_example"
UPLOAD = "https://acme-my.sharepoint.com/personal/me_acme_example/_api/v2.0/drive/uploadSession?guid=1"
GRAPH = client.GRAPH
SESSION = f"{GRAPH}/me/drive/root:/Microsoft%20Teams%20Chat%20Files/plan%20v2.pdf:/createUploadSession"
IDS = {"listItemUniqueId": "uid-1", "siteUrl": SITE, "siteId": "s", "webId": "w", "listId": "l"}
ITEM = {"id": "ITEM1", "name": "plan v2.pdf", "sharepointIds": IDS}
SHARE_URL = "https://acme-my.sharepoint.com/:b:/g/x"
LINK = {"id": "perm-1", "link": {"type": "view", "scope": "organization", "webUrl": SHARE_URL}}


@pytest.fixture
def chats(recording):
    recording._conversations = [
        {"id": PROD, "threadProperties": {"topic": "alerts-prod"}},
        {"id": CHANNEL, "threadProperties": {"topic": "General", "spaceType": "standard"}},
    ]
    recording._channels = {CHANNEL: {"team": "t", "teamName": "Acme", "channel": "General", "tenant": "x"}}
    return recording


@pytest.fixture
def pdf(tmp_path) -> Path:
    path = tmp_path / "plan v2.pdf"
    path.write_bytes(b"%PDF-1.7\n" + b"x" * 100)
    return path


@pytest.fixture
def graph_token(monkeypatch) -> list[str]:
    """A Graph access token without MSAL: the scopes asked for."""
    asked: list[str] = []

    def token(scope):
        asked.append(scope)
        return {"access_token": "aad-graph"}

    monkeypatch.setattr(client, "token", token)
    return asked


def test_the_print_covers_every_byte(tmp_path):
    path = tmp_path / "big.bin"
    path.write_bytes(b"x" * (2 * ops.IMAGE_HEAD) + b"a")
    head, dry = ops.load_local(str(path), whole=False, limit=ops.MAX_FILE, what="file")
    assert len(head) == ops.IMAGE_HEAD
    assert ops.load_local(str(path), limit=ops.MAX_FILE, what="file")[1] == dry
    path.write_bytes(b"x" * (2 * ops.IMAGE_HEAD) + b"b")
    assert ops.load_local(str(path), whole=False, limit=ops.MAX_FILE, what="file")[1] != dry


# the files property


def test_the_files_property_names_the_file_as_teams_does():
    entry = text.file_property(ITEM, DRIVE, LINK)
    url = f"{DRIVE}/Microsoft%20Teams%20Chat%20Files/plan%20v2.pdf"
    assert entry["@type"] == "http://schema.skype.com/File"
    assert (entry["fileName"], entry["title"], entry["fileType"], entry["type"]) == ("plan v2.pdf",) * 2 + ("pdf",) * 2
    assert entry["id"] == entry["itemid"] == "uid-1"
    assert entry["objectUrl"] == entry["fileInfo"]["fileUrl"] == url
    assert entry["baseUrl"] == entry["fileInfo"]["siteUrl"] == SITE + "/"
    assert entry["fileInfo"]["itemId"] == "ITEM1"
    assert entry["fileInfo"]["shareUrl"] == SHARE_URL
    assert entry["fileInfo"]["shareId"] == "perm-1"
    assert entry["permissionScope"] == "Organization"
    assert entry["sharepointIds"] == IDS


def test_a_file_without_an_extension_has_no_type():
    entry = text.file_property({**ITEM, "name": "README"}, DRIVE + "/", LINK)
    assert entry["fileType"] == entry["type"] == ""
    assert entry["objectUrl"] == f"{DRIVE}/Microsoft%20Teams%20Chat%20Files/README"


def test_a_sent_file_reads_back_as_a_file():
    raw = {
        "id": "9",
        "from": "https://emea.ng.msg.teams.microsoft.com/v1/users/ME/contacts/8:orgid:me",
        "originalarrivaltime": "2026-12-14T10:00:00.000Z",
        "messagetype": "RichText/Html",
        "content": "",
        "properties": {"files": json.dumps([text.file_property(ITEM, DRIVE, LINK)])},
    }
    m = text.simplify_msg(raw, "8:orgid:me", PROD)
    assert (m["kind"], m["text"]) == ("file", "[file: plan v2.pdf]")


# Graph: the upload and the link


def test_upload_file_puts_the_bytes_through_a_session_in_pieces(teams, http, graph_token, monkeypatch):
    monkeypatch.setattr(client, "CHUNK", 4)
    bearer = matchers.header_matcher({"Authorization": "Bearer aad-graph"})
    body = matchers.json_params_matcher({"item": {"@microsoft.graph.conflictBehavior": "rename"}})
    http.post(SESSION, json={"uploadUrl": UPLOAD}, match=[bearer, body])
    http.put(UPLOAD, status=202, json={"nextExpectedRanges": ["4-"]})
    http.put(UPLOAD, status=202, json={"nextExpectedRanges": ["8-"]})
    http.put(UPLOAD, status=201, json={"id": "ITEM1", "name": "plan v2.pdf"})
    assert teams.upload_file("plan v2.pdf", b"0123456789") == {"id": "ITEM1", "name": "plan v2.pdf"}
    puts = [c.request for c in http.calls if c.request.method == "PUT"]
    assert [p.headers["Content-Range"] for p in puts] == ["bytes 0-3/10", "bytes 4-7/10", "bytes 8-9/10"]
    assert [p.body for p in puts] == [b"0123", b"4567", b"89"]
    assert all("Authorization" not in p.headers for p in puts), "the session URL gets no token"
    assert all("Authentication" not in p.headers for p in puts), "nor the skype token"
    assert graph_token == [client.GRAPH_SCOPE]


@pytest.mark.usefixtures("graph_token")
def test_upload_file_refuses_an_upload_url_that_is_not_https(teams, http):
    http.post(SESSION, json={"uploadUrl": "http://acme-my.sharepoint.com/up"})
    with pytest.raises(CotillaError, match="no https upload URL"):
        teams.upload_file("plan v2.pdf", b"0123")


@pytest.mark.usefixtures("graph_token")
def test_upload_file_says_which_piece_failed(teams, http):
    http.post(SESSION, json={"uploadUrl": UPLOAD})
    http.put(UPLOAD, status=413, body="too large")
    with pytest.raises(CotillaError, match=r"graph upload of plan v2.pdf -> HTTP 413 too large"):
        teams.upload_file("plan v2.pdf", b"0123")


@pytest.mark.usefixtures("graph_token")
def test_upload_file_needs_the_last_piece_to_make_the_item(teams, http, monkeypatch):
    monkeypatch.setattr(client, "CHUNK", 4)
    http.post(SESSION, json={"uploadUrl": UPLOAD})
    http.put(UPLOAD, status=202, json={})
    with pytest.raises(CotillaError, match="did not finish"):
        teams.upload_file("plan v2.pdf", b"0123")


@pytest.mark.usefixtures("graph_token")
def test_a_graph_error_names_the_path_and_the_status(teams, http):
    http.post(SESSION, status=403, body="accessDenied")
    with pytest.raises(CotillaError, match=r"graph POST /v1.0/me/drive/root:.*createUploadSession -> HTTP 403"):
        teams.upload_file("plan v2.pdf", b"0123")


@pytest.mark.usefixtures("graph_token")
def test_share_file_uploads_links_for_the_organisation_and_builds_the_entry(teams, http):
    http.post(SESSION, json={"uploadUrl": UPLOAD})
    http.put(UPLOAD, status=201, json={"id": "ITEM1", "name": "plan v2.pdf"})
    view = matchers.json_params_matcher({"type": "view", "scope": "organization"})
    http.post(f"{GRAPH}/me/drive/items/ITEM1/createLink", json=LINK, match=[view])
    http.get(f"{GRAPH}/me/drive/items/ITEM1?$select=id,name,sharepointIds", json=ITEM)
    http.get(f"{GRAPH}/me/drive?$select=webUrl", json={"webUrl": DRIVE})
    assert teams.share_file("plan v2.pdf", b"0123") == text.file_property(ITEM, DRIVE, LINK)


# send with files


def test_a_dry_run_reads_the_file_and_uploads_nothing(chats, pdf):
    r = ops.op_send("alerts-prod", "the plan", files=[str(pdf)])
    assert r["dryRun"] is True
    assert r["files"] == [{"path": str(pdf), "name": "plan v2.pdf", "bytes": 109}]
    assert chats.calls == []


def test_send_shares_each_file_then_names_them_in_the_message(chats, pdf):
    r = ops.op_send("alerts-prod", "the plan", yes=True, files=[str(pdf)])
    assert r["dryRun"] is False
    assert chats.calls[0] == ("share_file", "plan v2.pdf", 109)
    kind, conv, content, _subject, props = chats.calls[1]
    assert (kind, conv, content) == ("send", PROD, "<p>the plan</p>")
    assert json.loads(props["files"]) == [{"@type": "http://schema.skype.com/File", "fileName": "plan v2.pdf"}]


def test_a_file_goes_only_to_a_chat(chats, pdf):
    with pytest.raises(CotillaError, match="files go only to a chat"):
        ops.op_send("General", "the plan", yes=True, files=[str(pdf)])
    assert chats.calls == []


def test_the_preview_token_covers_the_file(chats, pdf):
    token = ops.op_send("alerts-prod", "the plan", files=[str(pdf)])["confirm"]
    pdf.write_bytes(b"%PDF-1.7\n" + b"y" * 100)
    with pytest.raises(CotillaError, match="changed since the preview"):
        ops.op_send("alerts-prod", "the plan", yes=True, files=[str(pdf)], confirm=token)
    assert chats.calls == []


@pytest.mark.usefixtures("chats")
def test_a_file_over_the_limit_is_refused_before_it_is_read(pdf, monkeypatch):
    monkeypatch.setattr(ops, "MAX_FILE", 10)
    with pytest.raises(CotillaError, match="is over 0 MB"):
        ops.op_send("alerts-prod", "the plan", files=[str(pdf)])


@pytest.mark.usefixtures("chats")
def test_an_empty_file_is_refused(tmp_path):
    empty = tmp_path / "empty.txt"
    empty.touch()
    with pytest.raises(CotillaError, match="is empty"):
        ops.op_send("alerts-prod", "hi", files=[str(empty)])


@pytest.mark.usefixtures("chats")
def test_a_missing_file_says_only_that_it_cannot_be_read(tmp_path):
    with pytest.raises(CotillaError, match=r"^cannot read the file"):
        ops.op_send("alerts-prod", "hi", files=[str(tmp_path / "none.pdf")])


@pytest.mark.usefixtures("chats")
def test_a_file_outside_the_upload_folder_is_refused(pdf, tmp_path):
    inside = tmp_path / "uploads"
    inside.mkdir()
    with pytest.raises(CotillaError, match="a file must come from"):
        ops.op_send("alerts-prod", "hi", files=[str(pdf)], upload_dir=inside)


# the command line


@pytest.mark.usefixtures("chats")
def test_send_file_prints_the_file(pdf, capsys):
    cli.main(["send", "--chat", "alerts-prod", "--text", "the plan", "--file", str(pdf)])
    out = capsys.readouterr().out
    assert out.startswith("DRY RUN")
    assert f"📎 {pdf} (109 bytes)" in out


# the MCP tool


class Answers:
    def __init__(self) -> None:
        self.questions: list[str] = []

    async def __call__(self, _context: Any, params: Any) -> ElicitResult:
        self.questions.append(params.message)
        return ElicitResult(action="accept", content={})


def call(name: str, arguments: dict, answers: Answers | None = None) -> CallToolResult:
    async def go() -> CallToolResult:
        kwargs: dict[str, Any] = {"mode": "legacy"} if answers else {}
        if answers:
            kwargs["elicitation_callback"] = answers
        async with Client(server.build_server(), **kwargs) as c:
            return await c.call_tool(name, arguments)

    return asyncio.run(go())


def shown(result: CallToolResult) -> str:
    return "\n".join(c.text for c in result.content if isinstance(c, TextContent))


@pytest.mark.usefixtures("chats")
def test_files_over_mcp_are_off_without_an_upload_dir(pdf):
    result = call("send", {"chat": "alerts-prod", "text": "hi", "files": [str(pdf)]})
    assert result.is_error
    assert "set COTILLA_UPLOAD_DIR" in shown(result)


def test_the_tool_says_where_the_file_goes_before_it_sends(chats, pdf, monkeypatch):
    monkeypatch.setattr(config, "UPLOAD_DIR", pdf.parent)
    answers = Answers()
    result = call("send", {"chat": "alerts-prod", "text": "the plan", "files": [pdf.name], "yes": True}, answers)
    assert not result.is_error, shown(result)
    assert answers.questions == [
        f"Send this as you to alerts-prod ({PROD})?\n\nthe plan"
        f"\n  file: {pdf.name} (to your OneDrive, with a link anyone in your organisation can open)"
    ]
    assert [c[0] for c in chats.calls] == ["share_file", "send"]
