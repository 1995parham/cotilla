"""The HTTP layer, cotilla.client.Teams, against faked chatsvc, AMS, CSA and NSS responses."""

import pytest
from responses import matchers

from cotilla import config
from cotilla.errors import CotillaError

CHAT = "https://emea.ng.msg.teams.microsoft.com"
CONVS = f"{CHAT}/v1/users/ME/conversations"


def test_401_drops_the_skype_cache(teams, http):
    http.get(CONVS, status=401)
    with pytest.raises(CotillaError, match="401"):
        teams.call("GET", "/v1/users/ME/conversations")
    assert not config.SKYPE.exists()


def test_an_error_status_names_the_route(teams, http):
    http.get(CONVS, status=403, body="Forbidden: not a member")
    with pytest.raises(CotillaError, match=r"^chatsvc GET .*/conversations -> HTTP 403 Forbidden: not a member$"):
        teams.call("GET", "/v1/users/ME/conversations")
    assert config.SKYPE.exists()


@pytest.mark.parametrize("body", ["", "<html>busy</html>"])
def test_call_returns_empty_on_an_empty_or_html_body(teams, http, body):
    http.get(CONVS, body=body, content_type="text/html")
    assert teams.call("GET", "/v1/users/ME/conversations") == {}


def test_call_sends_the_skype_token(teams, http):
    auth = matchers.header_matcher({"Authentication": "skypetoken=skype-token"})
    http.get(CONVS, json={"conversations": []}, match=[auth])
    assert teams.call("GET", "/v1/users/ME/conversations") == {"conversations": []}


def test_a_full_url_is_used_as_given(teams, http):
    http.get(f"{CHAT}/v1/threads/x", json={"id": "x"})
    assert teams.call("GET", f"{CHAT}/v1/threads/x") == {"id": "x"}
