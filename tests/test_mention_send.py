"""Real @mentions in what cotilla sends: @[Name] in the markdown, resolved to one person, as Teams writes them."""

import json

import pytest
from conftest import ME

from cotilla import cli, config, ops, text
from cotilla.errors import CotillaError

GROUP = "19:team@thread.v2"
CHANNEL = "19:general@thread.tacv2"
ADA = "8:orgid:00000000-0000-4000-8000-000000000011"
BO = "8:orgid:00000000-0000-4000-8000-000000000013"
CY = "8:orgid:00000000-0000-4000-8000-000000000014"
TWIN = "8:orgid:00000000-0000-4000-8000-000000000015"
SPAN = '<span itemtype="http://schema.skype.com/Mention" itemscope="" itemid="{}">{}</span>'


def said(mid: str, who: str, name: str) -> dict:
    return {
        "id": mid,
        "from": f"https://emea.ng.msg.teams.microsoft.com/v1/users/ME/contacts/{who}",
        "imdisplayname": name,
        "originalarrivaltime": "2026-11-30T10:00:00.000Z",
        "messagetype": "RichText/Html",
        "content": "<p>hello</p>",
    }


@pytest.fixture
def team(recording):
    recording._conversations = [
        {"id": GROUP, "threadProperties": {"topic": "team"}},
        {"id": CHANNEL, "threadProperties": {"topic": "general"}},
    ]
    recording._messages = {GROUP: [said("1", BO, "Bo Sample")], CHANNEL: [said("2", BO, "Bo Sample")]}
    recording.rosters = {GROUP: [ME, ADA, BO]}
    config.remember_names({ADA: "Ada Example", CY: "Cy Outsider"})
    return recording


# the markdown


def test_mention_refs_outside_code_only():
    oid = "00000000-0000-4000-8000-000000000013"
    md = f"@[Ada Example] and @[Bo]({oid}), not `@[code]`, not @\\[escaped]\n```\n@[fenced]\n```\n"
    assert text.mention_refs(md) == [("Ada Example", None), ("Bo", oid)]


def test_body_html_writes_a_span_for_each_mention():
    mentions = [{"name": "Ada <Example>", "mri": ADA}, {"name": "Bo", "mri": BO}]
    got = text.body_html("@[ada <example>] and **@[Bo]**: `@[code]`", mentions=mentions)
    assert got == (
        f"<p>{SPAN.format(0, 'Ada &lt;Example&gt;')} and <strong>{SPAN.format(1, 'Bo')}</strong>: "
        "<code>@[code]</code></p>"
    )


@pytest.mark.parametrize("code", ["see:\n\n    @[Bo] <x>", "`a\n@[Bo] <x>`", "```\n@[Bo] <x>\n```"])
def test_a_mention_in_any_code_stays_code(code):
    md = f"{code}\n\n@[Ada]"
    assert text.mention_refs(md) == [("Ada", None)]
    got = text.body_html(md, mentions=[{"name": "Ada", "mri": ADA}])
    assert "@[Bo] &lt;x&gt;" in got
    assert got.count("<span") == 1


def test_a_mention_in_an_attribute_stays_text():
    got = text.body_html("![@[Bo]](https://x.example/a.png) @[Ada]", mentions=[{"name": "Ada", "mri": ADA}])
    assert 'alt="@[Bo]"' in got


def test_body_html_without_mentions_keeps_the_text():
    assert text.body_html("@[Ada]") == "<p>@[Ada]</p>"


def test_body_html_refuses_a_count_that_does_not_match():
    with pytest.raises(CotillaError, match="2 mention"):
        text.body_html("@[Ada] @[Bo]", mentions=[{"name": "Ada", "mri": ADA}])


def test_the_mentions_property_is_what_teams_writes():
    assert json.loads(text.mentions_property([{"name": "Ada Example", "mri": ADA}])) == [
        {
            "@type": "http://schema.skype.com/Mention",
            "itemid": 0,
            "mri": ADA,
            "mentionType": "person",
            "displayName": "Ada Example",
        }
    ]


def test_a_sent_mention_reads_back_as_a_mention():
    mentions = [{"name": "Me", "mri": ME}]
    raw = {
        "id": "3",
        "messagetype": "RichText/Html",
        "content": text.body_html("@[Me] look", mentions=mentions),
        "properties": {"mentions": text.mentions_property(mentions)},
    }
    row = text.simplify_msg(raw, ME)
    assert row["text"] == "Me look"
    assert row["mentions"] == [{"name": "Me", "mri": ME, "type": "person"}]
    assert row["mentionsMe"] is True


# who a name is


@pytest.mark.usefixtures("team")
def test_send_mentions_a_member_by_name_in_any_case():
    r = ops.op_send("team", "@[ada example] please")
    assert r["mentions"] == [{"name": "Ada Example", "mri": ADA}]
    assert SPAN.format(0, "Ada Example") in r["html"]


@pytest.mark.usefixtures("team")
def test_a_name_is_learned_from_the_chat_itself():
    assert ops.op_send("team", "@[Bo Sample]")["mentions"] == [{"name": "Bo Sample", "mri": BO}]
    assert config.load_names()[BO] == "Bo Sample"


@pytest.mark.usefixtures("team")
def test_a_known_name_outside_the_chat_is_refused():
    with pytest.raises(CotillaError, match="no member of the chat is named 'Cy Outsider'"):
        ops.op_send("team", "@[Cy Outsider]")


@pytest.mark.usefixtures("team")
def test_a_part_of_a_name_is_refused():
    with pytest.raises(CotillaError, match=r"write @\[Ada\]\(<object id>\)"):
        ops.op_send("team", "@[Ada]")


def test_a_name_two_members_share_is_ambiguous(team):
    team.rosters[GROUP].append(TWIN)
    config.remember_names({TWIN: "Ada Example"})
    with pytest.raises(CotillaError, match="is ambiguous") as e:
        ops.op_send("team", "@[Ada Example]")
    assert ADA in str(e.value)
    assert TWIN in str(e.value)


@pytest.mark.usefixtures("team")
def test_an_id_names_anyone_and_keeps_the_label():
    r = ops.op_send("team", "@[Cy](00000000-0000-4000-8000-000000000014) fyi")
    assert r["mentions"] == [{"name": "Cy", "mri": CY}]


def test_mentions_by_id_read_no_roster_and_no_messages(team):
    team.rosters = {}
    ops.op_send("team", "@[Cy](00000000-0000-4000-8000-000000000014)")
    assert team.read_messages == 0


@pytest.mark.usefixtures("team")
def test_a_bad_id_is_refused():
    with pytest.raises(CotillaError, match="not an Entra object id"):
        ops.op_send("team", "@[Cy](cy)")


def test_a_channel_takes_a_name_without_its_roster(team):
    r = ops.op_send("general", "@[Ada Example] and @[Bo Sample]")
    assert [m["mri"] for m in r["mentions"]] == [ADA, BO]
    assert CHANNEL not in team.rosters


@pytest.mark.usefixtures("team")
def test_html_is_sent_as_given_with_no_mention():
    r = ops.op_send("team", "@[Nobody At All]", raw_html=True)
    assert r["mentions"] == []
    assert r["html"] == "@[Nobody At All]"


# what goes out


def test_a_confirmed_send_carries_the_mentions_property(team):
    preview = ops.op_send("team", "@[Ada Example] ping")
    ops.op_send("team", "@[Ada Example] ping", True, confirm=preview["confirm"])
    [(_, conv, content, subject, props)] = team.calls
    assert (conv, content, subject) == (GROUP, preview["html"], None)
    assert json.loads(props["mentions"])[0]["mri"] == ADA


def test_the_token_binds_who_is_mentioned(team):
    preview = ops.op_send("team", "@[Ada Example] ping")
    team.rosters[GROUP] = [ME, TWIN]  # the same name, another person, the same text
    config.remember_names({TWIN: "Ada Example"})
    with pytest.raises(CotillaError, match="changed since the preview"):
        ops.op_send("team", "@[Ada Example] ping", True, confirm=preview["confirm"])
    assert team.calls == []


def test_a_send_without_mentions_reads_no_roster(team):
    team.rosters = {}
    ops.op_send("team", "no one", True)
    assert team.calls[0][4:] == ()


def test_edit_mentions_too(team):
    team._messages[GROUP].append(said("9", ME, "Me"))
    preview = ops.op_edit("team", "9", "@[Ada Example] fixed")
    assert preview["mentions"] == [{"name": "Ada Example", "mri": ADA}]
    ops.op_edit("team", "9", "@[Ada Example] fixed", True, confirm=preview["confirm"])
    [(_, _, _, content, props)] = team.calls
    assert SPAN.format(0, "Ada Example") in content
    assert json.loads(props["mentions"])[0]["mri"] == ADA


def test_broadcast_mentions_by_the_name_cache(team):
    config.GROUPS.parent.mkdir(parents=True, exist_ok=True)
    config.GROUPS.write_text(json.dumps({"on-call": ["team"]}))
    preview = ops.op_broadcast("on-call", "next: @[Cy Outsider]")
    assert preview["mentions"] == [{"name": "Cy Outsider", "mri": CY}]
    ops.op_broadcast("on-call", "next: @[Cy Outsider]", True, confirm=preview["confirm"])
    [(_, conv, _, _, props)] = team.calls
    assert conv == GROUP
    assert json.loads(props["mentions"])[0]["mri"] == CY


@pytest.mark.usefixtures("team")
def test_cli_send_names_who_gets_a_notification(capsys):
    cli.main(["send", "--chat", "team", "--text", "@[Ada Example] ping"])
    assert f"mentions, who get a notification: Ada Example ({ADA})" in capsys.readouterr().out


def test_teams_members_lists_the_mris(teams, http):
    url = f"{teams.sk['chat']}/v1/threads/19%3Ateam%40thread.v2"
    http.get(url, json={"members": [{"id": ME, "role": "Admin"}, {"id": ADA}, {"role": "User"}, "junk"]})
    assert teams.members(GROUP) == [ME, ADA]
