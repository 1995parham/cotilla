"""Reading the inline images of a message: the media store URL check, the download and the `image` command and tool."""

import asyncio
import json
import struct

import pytest
from mcp import Client
from mcp.types import CallToolResult, ImageContent, TextContent

from cotilla import cli, ops, server, text
from cotilla.errors import CotillaError

PROD = "19:prod@thread.v2"
OBJECT = "0-ea-d1-00000000000000000000000000000001"
SRC = f"https://as-api.asm.skype.com/v1/objects/{OBJECT}/views/imgo"
FULL = f"https://as-api.asm.skype.com/v1/objects/{OBJECT}/views/imgpsh_fullsize_anim"
SMALL = SRC
SECOND = SRC.replace(OBJECT, OBJECT[:-1] + "2")
PNG = b"\x89PNG\r\n\x1a\n" + struct.pack(">I", 13) + b"IHDR" + struct.pack(">II", 2, 1) + b"\x08\x06\x00\x00\x00"
JPEG = b"\xff\xd8\xff\xe0" + b"\x00" * 16


def img(src: str = SRC) -> str:
    kind = 'itemtype="http://schema.skype.com/AMSImage" itemscope="png"'
    return f'<img src="{src}" {kind} width="2" height="1" alt="image">'


def message(mid: str, content: str, **props: object) -> dict:
    return {
        "id": mid,
        "from": "https://emea.ng.msg.teams.microsoft.com/v1/users/ME/contacts/8:orgid:ada",
        "imdisplayname": "Ada Example",
        "originalarrivaltime": "2026-11-30T10:00:00.000Z",
        "messagetype": "RichText/Html",
        "content": content,
        "properties": props,
    }


@pytest.fixture
def shots(recording):
    recording._conversations = [{"id": PROD, "threadProperties": {"topic": "alerts-prod"}}]
    recording._messages = {
        PROD: [
            message("1", f"<p>the graph:</p><p>{img()}</p><p>{img(SECOND)}</p>"),
            message("2", "<p>no picture</p>", files=json.dumps([{"fileName": "plan.pdf"}])),
            message("3", f"<p>{img('https://evil.example/v1/objects/x/views/imgo')}</p>"),
        ]
    }
    recording.images = {FULL: (PNG, "image/png"), SMALL: (JPEG, "image/jpeg"), SECOND: (JPEG, "image/jpeg")}
    return recording


# the media store URL check


@pytest.mark.parametrize(
    "url",
    [
        SRC,
        f"https://as-prod.asyncgw.teams.microsoft.com/v1/objects/{OBJECT}/views/imgo",
        f"https://eu-api.asm.skype.com/v1/objects/{OBJECT}",
    ],
)
def test_ams_view_takes_a_media_store_image(url):
    host = url.split("/")[2]
    assert text.ams_view(url, "imgo") == f"https://{host}/v1/objects/{OBJECT}/views/imgo"


@pytest.mark.parametrize(
    "url",
    [
        f"http://as-api.asm.skype.com/v1/objects/{OBJECT}/views/imgo",
        f"https://as-api.asm.skype.com.evil.example/v1/objects/{OBJECT}/views/imgo",
        f"https://evil.example/v1/objects/{OBJECT}/views/imgo",
        f"https://as-api.asm.skype.com:8443/v1/objects/{OBJECT}/views/imgo",
        "https://as-api.asm.skype.com/v1/users/ME",
        f"https://as-api.asm.skype.com/v1/objects/{OBJECT}/../../users",
    ],
)
def test_ams_view_refuses_anything_else(url):
    with pytest.raises(CotillaError, match="not a Teams media store image"):
        text.ams_view(url, "imgo")


@pytest.mark.parametrize(
    ("data", "declared", "found"),
    [
        (b"anything", "image/jpeg", "image/jpeg"),
        (PNG, "", "image/png"),
        (JPEG, "application/octet-stream", "image/jpeg"),
        (b"GIF89a....", "", "image/gif"),
        (b"RIFF\x00\x00\x00\x00WEBPVP8 ", "", "image/webp"),
    ],
)
def test_image_type(data, declared, found):
    assert text.image_type(data, declared) == found


def test_image_type_refuses_what_is_not_an_image():
    with pytest.raises(CotillaError, match="gave text/html, not a PNG"):
        text.image_type(b"<html>", "text/html")


# the download


def test_ams_get_sends_the_skype_token_and_returns_the_type(teams, http):
    http.get(FULL, body=PNG, content_type="image/png; charset=binary")
    assert teams.ams_get(FULL) == (PNG, "image/png")
    assert http.calls[0].request.headers["Authorization"] == "skype_token skype-token"


def test_ams_get_refuses_another_host_before_any_request(teams, http):
    with pytest.raises(CotillaError, match=r"refused to send the skype token to evil\.example"):
        teams.ams_get("https://evil.example/v1/objects/x/views/imgo")
    assert len(http.calls) == 0


def test_ams_get_names_a_failure(teams, http):
    http.get(FULL, status=404, body="gone")
    with pytest.raises(CotillaError, match=f"ams GET /v1/objects/{OBJECT}/views/imgpsh_fullsize_anim -> HTTP 404 gone"):
        teams.ams_get(FULL)


def test_ams_get_refuses_a_huge_image(teams, http, monkeypatch):
    monkeypatch.setattr("cotilla.client.MAX_DOWNLOAD", 4)
    http.get(FULL, body=PNG)
    with pytest.raises(CotillaError, match="over 0 MB"):
        teams.ams_get(FULL)


# the operation


@pytest.mark.usefixtures("shots")
def test_image_returns_every_image_at_full_size():
    r = ops.op_image("alerts-prod", "1")
    assert r["count"] == 2
    assert [(x["index"], x["type"], x["view"], x["data"]) for x in r["images"]] == [
        (1, "image/png", "imgpsh_fullsize_anim", PNG),
        (2, "image/jpeg", "imgo", JPEG),  # the second has no full size here: its preview is used
    ]
    assert r["from"] == "Ada Example"
    assert r["link"].startswith("https://teams.microsoft.com/l/message/")


def test_image_takes_one_index_and_the_small_view(shots):
    r = ops.op_image("alerts-prod", "1", index=1, small=True)
    assert [(x["index"], x["view"], x["data"]) for x in r["images"]] == [(1, "imgo", JPEG)]
    assert shots.downloaded == [SMALL]


def test_image_falls_back_to_the_preview_over_max_bytes(shots):
    r = ops.op_image("alerts-prod", "1", index=1, max_bytes=len(PNG) - 1)
    assert r["images"][0]["view"] == "imgo"
    assert shots.downloaded == [FULL, SMALL]


@pytest.mark.usefixtures("shots")
def test_image_by_link():
    link = text.message_link(PROD, "1")
    assert ops.op_image(link, index=1)["message"] == "1"


@pytest.mark.parametrize("index", [0, 3])
@pytest.mark.usefixtures("shots")
def test_image_refuses_an_index_out_of_range(index):
    with pytest.raises(CotillaError, match="index must be between 1 and 2"):
        ops.op_image("alerts-prod", "1", index=index)


@pytest.mark.usefixtures("shots")
def test_image_says_a_file_is_not_an_inline_image():
    with pytest.raises(CotillaError, match=r"no inline image; its files \(plan\.pdf\) are in SharePoint"):
        ops.op_image("alerts-prod", "2")


@pytest.mark.usefixtures("shots")
def test_image_needs_a_message():
    with pytest.raises(CotillaError, match="give a message id"):
        ops.op_image("alerts-prod")


def test_image_refuses_a_url_off_the_media_store_without_a_download(shots):
    with pytest.raises(CotillaError, match="not a Teams media store image"):
        ops.op_image("alerts-prod", "3")
    assert shots.downloaded == []


def test_image_raises_when_no_view_can_be_read(shots):
    shots.images = {}
    with pytest.raises(CotillaError, match="HTTP 404"):
        ops.op_image("alerts-prod", "1", index=1)


# the command line and the tool


@pytest.mark.usefixtures("shots")
def test_cli_image_saves_each_image(tmp_path, capsys):
    cli.main(["image", "--chat", "alerts-prod", "--message", "1", "--out", str(tmp_path / "shots")])
    assert (tmp_path / "shots" / "1-1.png").read_bytes() == PNG
    assert (tmp_path / "shots" / "1-2.jpg").read_bytes() == JPEG
    assert "1-1.png  image/png" in capsys.readouterr().out


@pytest.mark.usefixtures("shots")
def test_cli_image_json_has_the_paths_not_the_bytes(tmp_path, capsys):
    cli.main(["image", "--chat", "alerts-prod", "--message", "1", "--index", "2", "--out", str(tmp_path), "--json"])
    out = json.loads(capsys.readouterr().out)
    assert [x["path"] for x in out["images"]] == [str(tmp_path / "1-2.jpg")]
    assert "data" not in out["images"][0]


def call(name: str, arguments: dict) -> CallToolResult:
    async def go() -> CallToolResult:
        async with Client(server.build_server()) as client:
            return await client.call_tool(name, arguments)

    return asyncio.run(go())


@pytest.mark.usefixtures("shots")
def test_the_tool_returns_the_images_after_a_summary():
    result = call("image", {"chat": "alerts-prod", "message": "1"})
    assert not result.is_error
    first, *pictures = result.content
    assert isinstance(first, TextContent)
    summary = json.loads(first.text)
    assert [x["view"] for x in summary["images"]] == ["imgpsh_fullsize_anim", "imgo"]
    assert all("data" not in x for x in summary["images"])
    assert all(isinstance(p, ImageContent) for p in pictures)
    assert [p.mime_type for p in pictures if isinstance(p, ImageContent)] == ["image/png", "image/jpeg"]
