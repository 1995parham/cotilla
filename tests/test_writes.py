"""The writes, on a RecordingTeams: a dry run sends nothing, and a confirmed write sends exactly this."""

import os
import struct
from pathlib import Path

import pytest

from cotilla import ops
from cotilla.errors import CotillaError

PROD = "19:prod@thread.v2"
MESSAGE = {
    "id": "1",
    "from": "https://emea.ng.msg.teams.microsoft.com/v1/users/ME/contacts/8:orgid:ada",
    "imdisplayname": "Ada Example",
    "originalarrivaltime": "2026-11-22T10:00:00Z",
    "content": "disk full",
    "messagetype": "Text",
}


def png(w: int = 800, h: int = 400) -> bytes:
    return b"\x89PNG\r\n\x1a\n" + struct.pack(">I", 13) + b"IHDR" + struct.pack(">II", w, h) + b"\x08\x06\x00\x00\x00"


@pytest.fixture
def chats(recording):
    recording._conversations = [{"id": PROD, "threadProperties": {"topic": "alerts-prod"}}]
    recording._messages = {PROD: [MESSAGE]}
    return recording


@pytest.fixture
def image(tmp_path):
    path = tmp_path / "graph.png"
    path.write_bytes(png())
    return str(path)


WRITES = {
    "send": lambda image: ops.op_send("alerts-prod", "hi", images=[image]),
    "react": lambda _image: ops.op_react("alerts-prod", "1"),
    "picture": lambda image: ops.op_picture("alerts-prod", image),
    "rename": lambda _image: ops.op_rename("alerts-prod", "Alerts"),
}


@pytest.mark.parametrize("name", sorted(WRITES))
def test_a_dry_run_sends_nothing(chats, image, name):
    assert WRITES[name](image)["dryRun"] is True
    assert chats.calls == []


def test_send_uploads_each_image_before_sending(chats, image):
    r = ops.op_send("alerts-prod", "hi", yes=True, images=[image])
    assert r["images"] == [{"path": image, "type": "image/png", "width": 800, "height": 400}]
    assert [c[0] for c in chats.calls] == ["ams_upload", "send"]
    assert chats.calls[0] == ("ams_upload", PROD, "image/png", "pish/image")
    assert 'src="https://ams.example/pish/image/imgo"' in chats.calls[1][2]


def test_picture_uploads_then_sets(chats, image):
    ops.op_picture("alerts-prod", image, yes=True)
    assert chats.calls == [
        ("ams_upload", PROD, "image/png", "avatar/group"),
        ("set_picture", PROD, "https://ams.example/avatar/group/avatar_fullsize"),
    ]


def test_rename_sets_the_topic(chats):
    r = ops.op_rename("alerts-prod", " Alerts \n Prod ", yes=True)
    assert (r["title"], r["name"]) == ("alerts-prod", "Alerts Prod")
    assert chats.calls == [("set_topic", PROD, "Alerts Prod")]


def test_rename_refuses_an_empty_name_and_a_channel(chats):
    with pytest.raises(CotillaError, match="empty"):
        ops.op_rename("alerts-prod", "  ", yes=True)
    chats._conversations = [{"id": "19:c@thread.tacv2", "threadProperties": {"topic": "General"}}]
    with pytest.raises(CotillaError, match="not a channel"):
        ops.op_rename("General", "Alerts", yes=True)
    assert chats.calls == []


def test_confirm_binds_the_new_name(chats):
    token = ops.op_rename("alerts-prod", "Alerts")["confirm"]
    with pytest.raises(CotillaError, match="changed since the preview"):
        ops.op_rename("alerts-prod", "Other", yes=True, confirm=token)
    assert chats.calls == []


def test_react_sends_the_reaction(chats):
    ops.op_react("alerts-prod", "1", "❤️", yes=True)
    assert chats.calls == [("react", PROD, "1", "heart", False)]


def test_send_rejects_gif_before_any_call(chats, tmp_path):
    gif = tmp_path / "a.gif"
    gif.write_bytes(b"GIF89a" + b"\x00" * 20)
    with pytest.raises(CotillaError, match="only PNG and JPEG"):
        ops.op_send("alerts-prod", "hi", yes=True, images=[str(gif)])
    assert chats.calls == []


def test_upload_too_large_refused(chats, tmp_path):
    big = tmp_path / "big.png"
    with big.open("wb") as f:
        f.write(png())
        f.truncate(ops.MAX_IMAGE + 1)
    with pytest.raises(CotillaError, match="is over 10 MB"):
        ops.op_send("alerts-prod", "hi", images=[str(big)])
    assert chats.calls == []


def test_upload_not_a_regular_file_refused(chats, tmp_path):
    with pytest.raises(CotillaError, match="is not a regular file"):
        ops.op_picture("alerts-prod", str(tmp_path))
    assert chats.calls == []


@pytest.mark.usefixtures("chats")
def test_a_missing_image_says_only_that_it_cannot_be_read(tmp_path):
    with pytest.raises(CotillaError, match=r"^cannot read the image") as e:
        ops.op_send("alerts-prod", "hi", images=[str(tmp_path / "none.png")])
    assert "No such file" not in str(e.value)


@pytest.mark.skipif(os.geteuid() == 0, reason="root reads any file")
@pytest.mark.usefixtures("chats")
def test_an_unreadable_image_says_only_that_it_cannot_be_read(image):
    Path(image).chmod(0)
    with pytest.raises(CotillaError, match=r"^cannot read the image") as e:
        ops.op_send("alerts-prod", "hi", images=[image])
    assert "Permission" not in str(e.value)


def test_a_dry_run_reads_only_the_head(tmp_path, monkeypatch):
    path = tmp_path / "a.png"
    path.write_bytes(png() + b"\x00" * 100)
    monkeypatch.setattr(ops, "IMAGE_HEAD", 64)
    head, mark = ops.load_image(str(path), whole=False)
    whole, same = ops.load_image(str(path))
    assert len(head) == 64
    assert len(whole) == len(png()) + 100
    assert mark == same


@pytest.mark.usefixtures("chats")
def test_a_dry_run_names_its_target():
    r = ops.op_send(PROD, "hi")
    assert (r["to"], r["title"], r["kind"]) == (PROD, "alerts-prod", "group")
    assert len(r["confirm"]) == 12


def test_the_confirm_token_passes_when_nothing_changed(chats, image):
    token = ops.op_send("alerts-prod", "hi", images=[image])["confirm"]
    ops.op_send("alerts-prod", "hi", yes=True, images=[image], confirm=token)
    assert [c[0] for c in chats.calls] == ["ams_upload", "send"]


def test_confirm_mismatch_refuses(chats):
    token = ops.op_send("alerts-prod", "hi")["confirm"]
    with pytest.raises(CotillaError, match="changed since the preview"):
        ops.op_send("alerts-prod", "something else", yes=True, confirm=token)
    assert chats.calls == []


def test_confirm_binds_the_target(chats):
    token = ops.op_send("alerts-prod", "hi")["confirm"]
    chats._conversations = [{"id": "19:other@thread.v2", "threadProperties": {"topic": "alerts-prod"}}]
    with pytest.raises(CotillaError, match="changed since the preview"):
        ops.op_send("alerts-prod", "hi", yes=True, confirm=token)
    assert chats.calls == []


def test_confirm_binds_the_image(chats, image):
    token = ops.op_send("alerts-prod", "hi", images=[image])["confirm"]
    Path(image).write_bytes(png(10, 10))
    with pytest.raises(CotillaError, match="changed since the preview"):
        ops.op_send("alerts-prod", "hi", yes=True, images=[image], confirm=token)
    assert chats.calls == []


def test_confirm_binds_the_reaction(chats):
    token = ops.op_react("alerts-prod", "1", "like")["confirm"]
    with pytest.raises(CotillaError, match="changed since the preview"):
        ops.op_react("alerts-prod", "1", "angry", yes=True, confirm=token)
    ops.op_react("alerts-prod", "1", "like", yes=True, confirm=token)
    assert chats.calls == [("react", PROD, "1", "like", False)]


def test_confirm_binds_the_picture(chats, image, tmp_path):
    token = ops.op_picture("alerts-prod", image)["confirm"]
    other = tmp_path / "other.png"
    other.write_bytes(png())
    with pytest.raises(CotillaError, match="changed since the preview"):
        ops.op_picture("alerts-prod", str(other), yes=True, confirm=token)
    assert chats.calls == []


@pytest.mark.usefixtures("chats")
def test_tokens_differ_between_operations(image):
    assert ops.op_send("alerts-prod", "hi")["confirm"] != ops.op_picture("alerts-prod", image)["confirm"]


def test_open_chat_is_a_dry_run_until_yes(recording):
    oid = "00000000-0000-4000-8000-000000000002"
    r = ops.op_open_chat(oid)
    assert (r["dryRun"], r["user"]) == (True, f"8:orgid:{oid}")
    assert recording.calls == []
    done = ops.op_open_chat(oid, yes=True, confirm=r["confirm"])
    assert done["id"] == f"19:me_{oid}@unq.gbl.spaces"
    assert recording.calls == [("create_chat", f"8:orgid:{oid}")]


HIDDEN = "19:hidden@thread.tacv2"


@pytest.fixture
def hidden(recording):
    recording._channels = {HIDDEN: {"team": "t", "teamName": "Acme", "channel": "Hidden", "tenant": "x"}}
    return recording


def test_show_channel_is_a_dry_run_until_yes(hidden):
    r = ops.op_show_channel([HIDDEN])
    assert r["channels"] == [{"id": HIDDEN, "team": "Acme", "channel": "Hidden"}]
    assert hidden.calls == []
    ops.op_show_channel([HIDDEN], yes=True, confirm=r["confirm"])
    assert [c[:2] for c in hidden.calls] == [("call", "PUT"), ("set_property", HIDDEN)]


def test_show_channel_refuses_what_is_not_a_channel(hidden):
    with pytest.raises(CotillaError, match="is not a channel of any of your teams"):
        ops.op_show_channel(["19:prod@thread.v2"], yes=True)
    assert hidden.calls == []


GENERAL = "19:general@thread.tacv2"


@pytest.fixture
def team(chats):
    chats._channels = {
        GENERAL: {"team": GENERAL, "teamName": "Acme", "channel": "Support", "tenant": "x"},
        HIDDEN: {"team": GENERAL, "teamName": "Acme", "channel": "Announcements", "tenant": "x"},
    }
    return chats


def test_leave_is_a_dry_run_until_yes(team):
    r = ops.op_leave(["alerts-prod", "Acme / Support"])
    assert r["left"] == [
        {"id": PROD, "kind": "group", "title": "alerts-prod"},
        {"id": GENERAL, "kind": "team", "title": "Acme", "channels": ["Announcements", "Support"]},
    ]
    assert team.calls == []
    ops.op_leave(["alerts-prod", "Acme / Support"], yes=True, confirm=r["confirm"])
    assert team.calls == [("leave", PROD), ("leave", GENERAL)]


def test_leave_takes_any_channel_as_its_team_once(team):
    r = ops.op_leave([GENERAL, HIDDEN], yes=True)
    assert [x["id"] for x in r["left"]] == [GENERAL]
    assert team.calls == [("leave", GENERAL)]


def test_leave_reports_each_chat_when_one_fails(team, monkeypatch):
    def leave(conv):
        if conv == PROD:
            raise CotillaError("HTTP 403")
        team.calls.append(("leave", conv))

    monkeypatch.setattr(team, "leave", leave)
    r = ops.op_leave(["alerts-prod", GENERAL], yes=True)
    assert [x.get("error") for x in r["left"]] == ["HTTP 403", None]
    assert team.calls == [("leave", GENERAL)]


def test_show_channel_reports_each_channel_when_one_fails(team, monkeypatch):
    def call(_method, path, **_kw):
        if "hidden" in path:
            raise CotillaError("HTTP 403")
        return {}

    monkeypatch.setattr(team, "call", call)
    r = ops.op_show_channel([HIDDEN, GENERAL], yes=True)
    assert [x.get("error") for x in r["channels"]] == ["HTTP 403", None]


def test_leave_refuses_a_one_on_one(team):
    with pytest.raises(CotillaError, match="oneOnOne conversation, which cannot be left"):
        ops.op_leave(["19:me_x@unq.gbl.spaces"], yes=True)
    assert team.calls == []


def test_leave_refuses_a_changed_target(team):
    r = ops.op_leave(["alerts-prod"])
    with pytest.raises(CotillaError):
        ops.op_leave([GENERAL], yes=True, confirm=r["confirm"])
    assert team.calls == []


@pytest.fixture
def uploads(tmp_path):
    folder = tmp_path / "uploads"
    folder.mkdir()
    (folder / "graph.png").write_bytes(png())
    return folder


def test_upload_inside_dir_by_relative_path(chats, uploads):
    r = ops.op_send("alerts-prod", "hi", images=["graph.png"], upload_dir=uploads)
    assert r["images"][0]["width"] == 800
    assert chats.calls == []


def test_upload_outside_dir_refused(chats, uploads, image):
    for path in (image, "../graph.png", str(uploads / ".." / Path(image).name)):
        with pytest.raises(CotillaError, match="an image must come from"):
            ops.op_send("alerts-prod", "hi", images=[path], upload_dir=uploads)
    assert chats.calls == []


def test_upload_symlink_out_of_dir_refused(chats, uploads, image):
    (uploads / "link.png").symlink_to(image)
    with pytest.raises(CotillaError, match="an image must come from"):
        ops.op_picture("alerts-prod", "link.png", upload_dir=uploads)
    assert chats.calls == []


@pytest.mark.usefixtures("chats")
def test_upload_outside_dir_says_the_same_whether_it_exists(uploads, tmp_path):
    errors = []
    for path in (str(tmp_path / "missing.png"), str(tmp_path / "graph.png")):
        with pytest.raises(CotillaError) as e:
            ops.op_send("alerts-prod", "hi", images=[path], upload_dir=uploads)
        errors.append(str(e.value).split(":", 1)[1])
    assert errors[0] == errors[1]
