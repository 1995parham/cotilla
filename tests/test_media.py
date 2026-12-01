"""Reactions, one-on-one ids and images: the pure parts of react, open-chat, picture and send --image."""

import json
import struct

import pytest

from cotilla import text
from cotilla.errors import CotillaError

ME = "8:orgid:me"


def emotions(**keys):
    return [{"key": k, "users": [{"mri": m, "time": 1, "value": "1"} for m in mris]} for k, mris in keys.items()]


def test_reactions_of_counts_and_marks_mine():
    got = text.reactions_of(emotions(like=[ME, "8:orgid:x"], heart=["8:orgid:y"]), ME)
    assert got == [{"key": "like", "count": 2, "mine": True}, {"key": "heart", "count": 1, "mine": False}]


def test_reactions_of_drops_taken_back_reactions():
    # a reaction everybody took back stays as a key with no users
    assert text.reactions_of(emotions(like=[]), ME) == []


def test_reactions_of_json_string_and_junk():
    assert text.reactions_of(json.dumps(emotions(sad=[ME])), ME) == [{"key": "sad", "count": 1, "mine": True}]
    assert text.reactions_of("not json", ME) == []
    assert text.reactions_of(None, ME) == []


def test_simplify_msg_has_sender_mri():
    m = {
        "id": "1",
        "messagetype": "Text",
        "content": "hi",
        "from": "https://emea.ng.msg/v1/users/ME/contacts/8:orgid:x",
    }
    assert text.simplify_msg(m, ME)["fromId"] == "8:orgid:x"


def test_simplify_msg_has_reactions():
    m = {"id": "1", "messagetype": "Text", "content": "hi", "properties": {"emotions": emotions(laugh=[ME])}}
    assert text.simplify_msg(m, ME)["reactions"] == [{"key": "laugh", "count": 1, "mine": True}]


@pytest.mark.parametrize(
    ("given", "key"),
    [
        ("like", "like"),
        ("👍", "like"),
        ("❤️", "heart"),
        ("❤", "heart"),
        ("😂", "laugh"),
        (" Sad ", "sad"),
        ("1f440_eyes", "1f440_eyes"),
    ],
)
def test_reaction_key(given, key):
    assert text.reaction_key(given) == key


@pytest.mark.parametrize("bad", ["", "👀", "thumbs up", "<like>"])
def test_reaction_key_refuses_unknown(bad):
    with pytest.raises(CotillaError):
        text.reaction_key(bad)


def test_mri_of():
    oid = "00000000-0000-4000-8000-000000000001"
    assert text.mri_of(oid) == f"8:orgid:{oid}"
    assert text.mri_of(f"8:orgid:{oid.upper()}") == f"8:orgid:{oid}"
    with pytest.raises(CotillaError):
        text.mri_of("parham")


def png(w, h):
    return b"\x89PNG\r\n\x1a\n" + struct.pack(">I", 13) + b"IHDR" + struct.pack(">II", w, h) + b"\x08\x06\x00\x00\x00"


def jpeg(w, h):
    app0 = b"\xff\xe0" + struct.pack(">H", 16) + b"JFIF\x00" + b"\x00" * 9
    sof = b"\xff\xc0" + struct.pack(">HBHH", 17, 8, h, w) + b"\x00" * 10
    return b"\xff\xd8" + app0 + sof + b"\xff\xd9"


def test_image_info():
    assert text.image_info(png(1200, 600)) == ("image/png", 1200, 600)
    assert text.image_info(jpeg(640, 480)) == ("image/jpeg", 640, 480)
    with pytest.raises(CotillaError):
        text.image_info(b"GIF89a....")


def test_img_tag_scales_down_wide_images():
    tag = text.img_tag("https://ams/x", 2400, 1200, "a & b")
    assert 'width="800" height="400"' in tag
    assert 'alt="a &amp; b"' in tag
    assert 'itemtype="http://schema.skype.com/AMSImage"' in tag


def test_img_tag_keeps_small_images():
    assert 'width="300" height="200"' in text.img_tag("https://ams/x", 300, 200)
