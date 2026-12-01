"""Who a message @mentions: from its `mentions` property, else from the Mention spans of its HTML."""

import json

from cotilla import text

ME = "8:orgid:me"
SPAN = '<span itemtype="http://schema.skype.com/Mention" itemscope="" itemid="{i}">{name}</span>'


def message(content: str, mentions: object = None) -> dict:
    props = {} if mentions is None else {"mentions": mentions}
    return {"id": "1", "messagetype": "RichText/Html", "content": content, "properties": props}


def prop(*people: tuple[str, str], kind: str = "person") -> str:
    return json.dumps(
        [
            {
                "@type": "http://schema.skype.com/Mention",
                "itemid": str(i),
                "mri": mri,
                "mentionType": kind,
                "displayName": name,
            }
            for i, (name, mri) in enumerate(people)
        ]
    )


def test_mentions_come_from_the_property():
    content = f"<p>{SPAN.format(i=0, name='Me')} can you look?</p>"
    row = text.simplify_msg(message(content, prop(("Me", ME), ("Ada", "8:orgid:ada"))), ME)
    assert row["mentions"] == [
        {"name": "Me", "mri": ME, "type": "person"},
        {"name": "Ada", "mri": "8:orgid:ada", "type": "person"},
    ]
    assert row["mentionsMe"] is True
    assert row["text"] == "Me can you look?"


def test_the_property_may_be_a_list():
    mentions = json.loads(prop(("Me", ME)))
    assert text.simplify_msg(message("<p>hi</p>", mentions), ME)["mentionsMe"] is True


def test_a_mention_of_someone_else_is_not_mine():
    row = text.simplify_msg(message("<p>hi</p>", prop(("Ada", "8:orgid:ada"))), ME)
    assert row["mentionsMe"] is False


def test_a_channel_mention_keeps_its_type():
    row = text.simplify_msg(message("<p>hi</p>", prop(("General", "19:general@thread.tacv2"), kind="channel")), ME)
    assert row["mentions"] == [{"name": "General", "mri": "19:general@thread.tacv2", "type": "channel"}]


def test_the_spans_are_the_fallback():
    content = f"<p>{SPAN.format(i=0, name='Ada &amp; Co')} and {SPAN.format(i=1, name='<b>Bo</b>')}</p>"
    row = text.simplify_msg(message(content, "not json"), ME)
    assert row["mentions"] == [
        {"name": "Ada & Co", "mri": None, "type": "person"},
        {"name": "Bo", "mri": None, "type": "person"},
    ]
    assert row["mentionsMe"] is False


def test_a_message_without_mentions():
    row = text.simplify_msg(message("<p>hi</p>"), ME)
    assert row["mentions"] == []
    assert row["mentionsMe"] is False
