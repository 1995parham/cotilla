"""Broadcast: the groups file and the per-target results, with a fake Teams session."""

import json

import pytest

from cotilla import config, ops
from cotilla.errors import CotillaError


class FakeTeams:
    def __init__(self):
        self.sent = []

    def send(self, conv, content, subject=None, props=None):
        if conv == "19:broken@thread.v2":
            raise CotillaError("chatsvc -> HTTP 403")
        self.sent.append((conv, subject))


@pytest.fixture
def groups(tmp_path, monkeypatch):
    path = tmp_path / "groups.json"
    path.write_text(json.dumps({"on-call": ["handover", "19:broken@thread.v2", "nobody"]}))
    monkeypatch.setattr(config, "GROUPS", path)
    fake = FakeTeams()
    monkeypatch.setattr(ops, "Teams", lambda: fake)

    def resolve(_t, ref, write=False):
        assert write
        if ref == "nobody":
            raise CotillaError("no chat matches 'nobody'")
        return {"handover": "19:handover@thread.tacv2"}.get(ref, ref)

    monkeypatch.setattr(ops, "resolve", resolve)
    return fake


def test_load_groups_rejects_a_bad_shape(tmp_path):
    path = tmp_path / "g.json"
    path.write_text(json.dumps({"on-call": "not a list"}))
    with pytest.raises(CotillaError):
        config.load_groups(path)


def test_load_groups_missing_file_is_empty(tmp_path):
    assert config.load_groups(tmp_path / "none.json") == {}


@pytest.mark.usefixtures("groups")
def test_unknown_group():
    with pytest.raises(CotillaError, match="no group"):
        ops.op_broadcast("announcements", "hi")


def test_dry_run_sends_nothing(groups):
    r = ops.op_broadcast("on-call", "**hi**", subject="Handover")
    assert r["dryRun"] is True
    assert groups.sent == []
    assert "<strong>hi</strong>" in r["html"]
    assert [x["id"] for x in r["targets"]] == ["19:handover@thread.tacv2", "19:broken@thread.v2", None]


def test_one_failure_does_not_stop_the_others(groups):
    r = ops.op_broadcast("on-call", "hi", yes=True, subject="Handover")
    assert groups.sent == [("19:handover@thread.tacv2", "Handover")]
    by_ref = {x["ref"]: x for x in r["targets"]}
    assert by_ref["handover"]["sent"] is True
    assert by_ref["19:broken@thread.v2"]["sent"] is False
    assert "403" in by_ref["19:broken@thread.v2"]["error"]
    assert "sent" not in by_ref["nobody"]
    assert "no chat" in by_ref["nobody"]["error"]


def test_a_chat_named_twice_gets_the_message_once(groups):
    config.GROUPS.write_text(json.dumps({"on-call": ["handover", "19:handover@thread.tacv2"]}))
    r = ops.op_broadcast("on-call", "hi", yes=True)
    assert groups.sent == [("19:handover@thread.tacv2", None)]
    assert [x.get("sameAs") for x in r["targets"]] == [None, "handover"]


def test_confirm_binds_the_targets(groups):
    token = ops.op_broadcast("on-call", "hi")["confirm"]
    config.GROUPS.write_text(json.dumps({"on-call": ["handover", "19:elsewhere@thread.v2"]}))
    with pytest.raises(CotillaError, match="changed since the preview"):
        ops.op_broadcast("on-call", "hi", yes=True, confirm=token)
    assert groups.sent == []
