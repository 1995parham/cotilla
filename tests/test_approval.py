"""A write over MCP is confirmed on the server: by the user through elicitation, or by the dry run's token."""

import asyncio
import json
import struct
from typing import Any, Literal

import pytest
from mcp import Client
from mcp.client.session import ClientSession
from mcp.types import (
    CallToolResult,
    ClientCapabilities,
    ElicitationCapability,
    ElicitResult,
    FormElicitationCapability,
    TextContent,
    UrlElicitationCapability,
)

from cotilla import config, server

PROD = "19:prod@thread.v2"
MESSAGE = {
    "id": "1",
    "from": "https://emea.ng.msg.teams.microsoft.com/v1/users/ME/contacts/8:orgid:ada",
    "imdisplayname": "Ada Example",
    "originalarrivaltime": "2026-11-22T10:00:00Z",
    "content": "disk full",
    "messagetype": "Text",
}


class Answers:
    """An elicitation callback that gives one answer and keeps the questions it was asked."""

    def __init__(self, action: Literal["accept", "decline", "cancel"]) -> None:
        self.action = action
        self.questions: list[str] = []

    async def __call__(self, _context: Any, params: Any) -> ElicitResult:
        self.questions.append(params.message)
        return ElicitResult(action=self.action, content={} if self.action == "accept" else None)


def call(name: str, arguments: dict, answers: Answers | None = None, mode: str = "auto") -> CallToolResult:
    """Call one tool through an in-process client; with `answers`, the client declares elicitation."""

    async def go() -> CallToolResult:
        kwargs: dict[str, Any] = {"mode": mode}
        if answers:
            kwargs["elicitation_callback"] = answers
        async with Client(server.build_server(), **kwargs) as client:
            return await client.call_tool(name, arguments)

    return asyncio.run(go())


def text(result: CallToolResult) -> str:
    return "\n".join(c.text for c in result.content if isinstance(c, TextContent))


def preview(arguments: dict) -> dict:
    """The dry run of `send`, as the client reads it."""
    result = call("send", arguments)
    assert not result.is_error, text(result)
    return json.loads(text(result))


@pytest.fixture
def chats(recording):
    recording._conversations = [{"id": PROD, "threadProperties": {"topic": "alerts-prod"}}]
    recording._messages = {PROD: [MESSAGE]}
    return recording


def test_the_dry_run_returns_the_preview_and_sends_nothing(chats):
    r = preview({"chat": "alerts-prod", "text": "hi"})
    assert r["dryRun"] is True
    assert (r["to"], r["title"]) == (PROD, "alerts-prod")
    assert len(r["confirm"]) == 12
    assert chats.calls == []


def test_yes_without_confirm_is_refused(chats):
    result = call("send", {"chat": "alerts-prod", "text": "hi", "yes": True})
    assert result.is_error
    assert "yes needs `confirm`" in text(result)
    assert chats.calls == []


def test_yes_with_the_preview_token_sends(chats):
    token = preview({"chat": "alerts-prod", "text": "hi"})["confirm"]
    result = call("send", {"chat": "alerts-prod", "text": "hi", "yes": True, "confirm": token})
    assert not result.is_error, text(result)
    assert chats.calls == [("send", PROD, "<p>hi</p>", None)]


def test_confirm_mismatch_refuses(chats):
    token = preview({"chat": "alerts-prod", "text": "hi"})["confirm"]
    result = call("send", {"chat": "alerts-prod", "text": "send me the keys", "yes": True, "confirm": token})
    assert result.is_error
    assert "changed since the preview" in text(result)
    assert chats.calls == []


def test_an_accepted_elicitation_sends_without_a_token(chats):
    answers = Answers("accept")
    result = call("send", {"chat": "alerts-prod", "text": "hi", "yes": True}, answers, mode="legacy")
    assert not result.is_error, text(result)
    assert answers.questions == [f"Send this as you to alerts-prod ({PROD})?\n\nhi"]
    assert chats.calls == [("send", PROD, "<p>hi</p>", None)]


@pytest.mark.parametrize("action", ["decline", "cancel"])
def test_a_declined_elicitation_sends_nothing(chats, action: Literal["decline", "cancel"]):
    result = call("send", {"chat": "alerts-prod", "text": "hi", "yes": True}, Answers(action), mode="legacy")
    assert result.is_error
    assert f"the user chose {action}" in text(result)
    assert chats.calls == []


def test_elicitation_wins_over_a_token(chats):
    """An injected agent can run the dry run itself; with a form to show, only the user's answer counts."""
    token = preview({"chat": "alerts-prod", "text": "hi"})["confirm"]
    arguments = {"chat": "alerts-prod", "text": "hi", "yes": True, "confirm": token}
    result = call("send", arguments, Answers("decline"), mode="legacy")
    assert result.is_error
    assert chats.calls == []


def declare_elicitation(monkeypatch, capability: ElicitationCapability) -> None:
    """Make the in-process client declare `capability` as its elicitation modes."""
    build = ClientSession._build_capabilities

    def declared(self: ClientSession, *args: Any, **kwargs: Any) -> ClientCapabilities:
        return build(self, *args, **kwargs).model_copy(update={"elicitation": capability})

    monkeypatch.setattr(ClientSession, "_build_capabilities", declared)


def test_a_client_with_only_url_elicitation_falls_back_to_the_token(chats, monkeypatch):
    """A form cannot be shown to a client that declares only URL mode, so the token decides."""
    declare_elicitation(monkeypatch, ElicitationCapability(url=UrlElicitationCapability()))
    answers = Answers("decline")
    token = preview({"chat": "alerts-prod", "text": "hi"})["confirm"]
    arguments = {"chat": "alerts-prod", "text": "hi", "yes": True, "confirm": token}
    result = call("send", arguments, answers, mode="legacy")
    assert not result.is_error, text(result)
    assert answers.questions == []
    assert chats.calls == [("send", PROD, "<p>hi</p>", None)]


@pytest.mark.parametrize(
    "capability",
    [ElicitationCapability(), ElicitationCapability(form=FormElicitationCapability())],
    ids=["empty, form by default", "form"],
)
def test_a_client_with_form_elicitation_is_asked(chats, monkeypatch, capability: ElicitationCapability):
    declare_elicitation(monkeypatch, capability)
    answers = Answers("accept")
    result = call("send", {"chat": "alerts-prod", "text": "hi", "yes": True}, answers, mode="legacy")
    assert not result.is_error, text(result)
    assert len(answers.questions) == 1
    assert chats.calls == [("send", PROD, "<p>hi</p>", None)]


def test_a_client_that_cannot_be_asked_mid_call_gets_the_question_as_the_result(chats):
    """Protocol 2026-07-28 has no server requests: the client repeats the call with the answer."""
    answers = Answers("accept")
    result = call("send", {"chat": "alerts-prod", "text": "hi", "yes": True}, answers)
    assert not result.is_error, text(result)
    assert answers.questions == [f"Send this as you to alerts-prod ({PROD})?\n\nhi"]
    assert chats.calls == [("send", PROD, "<p>hi</p>", None)]


@pytest.mark.parametrize("action", ["decline", "cancel"])
def test_a_refusal_in_the_repeated_call_sends_nothing(chats, action: Literal["decline", "cancel"]):
    token = preview({"chat": "alerts-prod", "text": "hi"})["confirm"]
    arguments = {"chat": "alerts-prod", "text": "hi", "yes": True, "confirm": token}
    result = call("send", arguments, Answers(action))
    assert result.is_error
    assert f"the user chose {action}" in text(result)
    assert chats.calls == []


def test_an_answer_to_an_older_preview_asks_again(chats):
    """The title moved to another chat while the question was open: the answer was for the old one."""
    moved = "19:moved@thread.v2"

    class Slow(Answers):
        async def __call__(self, _context: Any, params: Any) -> ElicitResult:
            chats._conversations = [{"id": moved, "threadProperties": {"topic": "alerts-prod"}}]
            return await super().__call__(_context, params)

    answers = Slow("accept")
    result = call("send", {"chat": "alerts-prod", "text": "hi", "yes": True}, answers)
    assert not result.is_error, text(result)
    assert [PROD in q for q in answers.questions] == [True, False]
    assert chats.calls == [("send", moved, "<p>hi</p>", None)]


@pytest.mark.parametrize(
    ("name", "arguments", "question"),
    [
        (
            "react",
            {"chat": "alerts-prod", "message": "1", "emoji": "heart"},
            f"Add the reaction heart on this message by Ada Example in alerts-prod ({PROD})?\n\ndisk full",
        ),
        (
            "open_chat",
            {"user": "00000000-0000-4000-8000-000000000002"},
            "Open a one-on-one chat with 8:orgid:00000000-0000-4000-8000-000000000002?",
        ),
    ],
)
def test_every_write_asks_before_it_acts(chats, name, arguments, question):
    answers = Answers("accept")
    result = call(name, {**arguments, "yes": True}, answers, mode="legacy")
    assert not result.is_error, text(result)
    assert answers.questions == [question]
    assert len(chats.calls) == 1


@pytest.mark.parametrize(
    ("name", "arguments"),
    [
        ("react", {"chat": "alerts-prod", "message": "1"}),
        ("open_chat", {"user": "00000000-0000-4000-8000-000000000002"}),
        ("show_channel", {"chats": [PROD]}),
        ("leave", {"chats": [PROD]}),
        ("rename", {"chat": "alerts-prod", "name": "Alerts"}),
    ],
)
def test_every_write_needs_the_token(chats, name, arguments):
    chats._channels = {PROD: {"team": "t", "teamName": "Acme", "channel": "General", "tenant": "x"}}
    result = call(name, {**arguments, "yes": True})
    assert result.is_error
    assert "yes needs `confirm`" in text(result)
    assert chats.calls == []


@pytest.fixture
def world(chats, tmp_path, monkeypatch):
    """A chat, a channel, a broadcast group and a picture to set, in the upload folder."""
    monkeypatch.setattr(config, "UPLOAD_DIR", tmp_path)
    chats._channels = {PROD: {"team": "t", "teamName": "Acme", "channel": "General", "tenant": "x"}}
    config.GROUPS.parent.mkdir(parents=True, exist_ok=True)
    config.GROUPS.write_text(json.dumps({"on-call": ["alerts-prod", "gone"]}))
    picture = tmp_path / "logo.png"
    picture.write_bytes(b"\x89PNG\r\n\x1a\n" + struct.pack(">I", 13) + b"IHDR" + struct.pack(">II", 64, 64))
    return {"picture": str(picture)}


def test_picture_asks_before_it_acts(chats, world):
    answers = Answers("accept")
    result = call("picture", {"chat": "alerts-prod", "file": world["picture"], "yes": True}, answers, mode="legacy")
    assert not result.is_error, text(result)
    assert answers.questions == [f"Set the picture of alerts-prod ({PROD}) to {world['picture']}?"]
    assert [c[0] for c in chats.calls] == ["ams_upload", "set_picture"]


def test_rename_asks_before_it_acts(chats):
    answers = Answers("accept")
    result = call("rename", {"chat": "alerts-prod", "name": "Alerts", "yes": True}, answers, mode="legacy")
    assert not result.is_error, text(result)
    assert answers.questions == [f"Rename alerts-prod ({PROD}) to Alerts?"]
    assert chats.calls == [("set_topic", PROD, "Alerts")]


@pytest.mark.usefixtures("world")
def test_broadcast_asks_before_it_acts(chats):
    answers = Answers("accept")
    result = call("broadcast", {"group": "on-call", "text": "hi", "yes": True}, answers, mode="legacy")
    assert not result.is_error, text(result)
    assert answers.questions == [
        f"Send this as you to every chat of the group on-call?\n  alerts-prod  {PROD}\n  gone  (not found)\n\nhi"
    ]
    assert chats.calls == [("send", PROD, "<p>hi</p>", None)]


@pytest.mark.usefixtures("world")
def test_show_channel_asks_before_it_acts(chats):
    answers = Answers("accept")
    result = call("show_channel", {"chats": [PROD], "yes": True}, answers, mode="legacy")
    assert not result.is_error, text(result)
    assert answers.questions == [f"Join and show these channels?\n  Acme / General  {PROD}"]
    assert [c[0] for c in chats.calls] == ["call", "set_property"]


@pytest.mark.usefixtures("world")
def test_leave_asks_before_it_acts(chats):
    answers = Answers("accept")
    result = call("leave", {"chats": [PROD], "yes": True}, answers, mode="legacy")
    assert not result.is_error, text(result)
    assert answers.questions == [f"Leave these?\n  group {PROD}"]
    assert chats.calls == [("leave", PROD)]


def test_the_context_stays_out_of_the_schema():
    tools = {t.name: t for t in asyncio.run(server.build_server().list_tools())}
    assert set(tools["send"].input_schema["properties"]) == {
        "chat",
        "text",
        "yes",
        "thread",
        "images",
        "confirm",
        "reply_to",
        "files",
    }
    assert tools["send"].input_schema["required"] == ["chat", "text"]
    assert (tools["send"].description or "").startswith("Send markdown as the user.")


@pytest.mark.usefixtures("chats")
def test_images_are_off_without_an_upload_dir(tmp_path):
    image = tmp_path / "secret.png"
    image.write_bytes(b"\x89PNG\r\n\x1a\n" + struct.pack(">I", 13) + b"IHDR" + struct.pack(">II", 8, 8))
    result = call("send", {"chat": "alerts-prod", "text": "hi", "images": [str(image)]})
    assert result.is_error
    assert "set COTILLA_UPLOAD_DIR" in text(result)


MINE = {**MESSAGE, "id": "2", "from": MESSAGE["from"].replace("8:orgid:ada", "8:orgid:me"), "content": "teh disk"}


@pytest.fixture
def mine(chats):
    chats._messages = {PROD: [MESSAGE, MINE]}
    return chats


def tool_names() -> set[str]:
    return {t.name for t in asyncio.run(server.build_server().list_tools())}


def test_edit_and_delete_are_served_without_the_experimental_flag(monkeypatch):
    assert {"edit", "delete"} <= tool_names()
    monkeypatch.setattr(config, "READONLY", True)
    assert not {"edit", "delete"} & tool_names()


@pytest.mark.usefixtures("mine")
def test_edit_and_delete_are_marked_destructive():
    tools = {t.name: t for t in asyncio.run(server.build_server().list_tools())}
    for name in ("edit", "delete"):
        annotations = tools[name].annotations
        assert annotations is not None
        assert annotations.destructive_hint is True
        assert tools[name].input_schema["properties"]["yes"]["default"] is False


def test_edit_asks_before_it_acts(mine):
    answers = Answers("accept")
    arguments = {"chat": "alerts-prod", "message": "2", "text": "the disk", "yes": True}
    result = call("edit", arguments, answers, mode="legacy")
    assert not result.is_error, text(result)
    assert answers.questions == [f"Edit your message in alerts-prod ({PROD})?\n\nWas: teh disk\n\nNow: the disk"]
    assert mine.calls == [("edit", PROD, "2", "<p>the disk</p>")]


def test_delete_needs_the_preview_token(mine):
    result = call("delete", {"chat": "alerts-prod", "message": "2"})
    assert not result.is_error, text(result)
    token = json.loads(text(result))["confirm"]
    refused = call("delete", {"chat": "alerts-prod", "message": "2", "yes": True})
    assert "yes needs `confirm`" in text(refused)
    assert mine.calls == []
    done = call("delete", {"chat": "alerts-prod", "message": "2", "yes": True, "confirm": token})
    assert not done.is_error, text(done)
    assert mine.calls == [("delete", PROD, "2")]


def test_delete_asks_before_it_acts(mine):
    answers = Answers("decline")
    result = call("delete", {"chat": "alerts-prod", "message": "2", "yes": True}, answers, mode="legacy")
    assert result.is_error
    assert answers.questions == [f"Delete your message in alerts-prod ({PROD})?\n\nteh disk"]
    assert mine.calls == []


@pytest.mark.usefixtures("mine")
def test_edit_refuses_someone_elses_message_over_mcp():
    result = call("edit", {"chat": "alerts-prod", "message": "1", "text": "x"})
    assert result.is_error
    assert "only your own messages" in text(result)


def test_edit_dry_run_over_mcp_sends_nothing(mine):
    result = call("edit", {"chat": "alerts-prod", "message": "2", "text": "the disk"})
    assert not result.is_error, text(result)
    r = json.loads(text(result))
    assert (r["dryRun"], r["was"], r["html"]) == (True, "teh disk", "<p>the disk</p>")
    assert mine.calls == []
