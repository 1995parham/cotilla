"""The aliases file: short names for conversations, kept private."""

import json
import os
import stat

import pytest

from cotilla import config
from cotilla.ops import op_alias

ALERTS = "19:alerts@thread.v2"
CHAT = "19:00000000-0000-4000-8000-000000000001_00000000-0000-4000-8000-000000000002@unq.gbl.spaces"


def test_alias_set_unset_roundtrip():
    assert op_alias() == {}
    assert op_alias(set_=("équipe", CHAT)) == {"équipe": CHAT}
    assert op_alias(set_=("alerts-prod", ALERTS)) == {"équipe": CHAT, "alerts-prod": ALERTS}
    text = config.ALIASES.read_text(encoding="utf-8")
    assert '"équipe"' in text
    assert json.loads(text) == {"équipe": CHAT, "alerts-prod": ALERTS}
    assert op_alias(unset="équipe") == {"alerts-prod": ALERTS}
    assert json.loads(config.ALIASES.read_text()) == {"alerts-prod": ALERTS}


def test_alias_unset_of_an_unknown_name_is_a_no_op():
    op_alias(set_=("alerts-prod", ALERTS))
    assert op_alias(unset="nobody") == {"alerts-prod": ALERTS}


def test_alias_listing_does_not_write():
    op_alias()
    assert not config.ALIASES.exists()


@pytest.mark.skipif(os.name != "posix", reason="file modes are POSIX")
def test_alias_file_is_private():
    op_alias(set_=("alerts-prod", ALERTS))
    assert stat.S_IMODE(config.ALIASES.stat().st_mode) == 0o600
