"""The HTTP layer, cotilla.client.Teams, against faked chatsvc, AMS, CSA and NSS responses."""

import json
import re
import time
from pathlib import Path

import pytest
import requests
from conftest import NSS
from responses import matchers

from cotilla import auth, client, config
from cotilla.client import AMS
from cotilla.errors import CotillaError

CHAT = "https://emea.ng.msg.teams.microsoft.com"
CONVS = f"{CHAT}/v1/users/ME/conversations"
MSGS = f"{CONVS}/19%3Aalerts-prod%40thread.v2/messages"
FIXTURES = Path(__file__).parent / "fixtures"


@pytest.fixture
def authz(monkeypatch):
    """authsvc faked: each call hands out the next skype token, fresh-1, fresh-2 …"""
    calls: list[int] = []

    def fake() -> dict:
        calls.append(1)
        return {
            "tokens": {"skypeToken": f"fresh-{len(calls)}", "expiresIn": 86400},
            "region": "emea",
            "regionGtms": {"chatService": CHAT, "userIntelligenceService": "https://nss.example"},
            "_claims": {"oid": "me"},
        }

    monkeypatch.setattr(auth, "authz", fake)
    return calls


def test_request_refreshes_skype_on_401_once(teams, http, authz):
    http.get(CONVS, status=401, match=[matchers.header_matcher({"Authentication": "skypetoken=skype-token"})])
    http.get(
        CONVS, json={"conversations": []}, match=[matchers.header_matcher({"Authentication": "skypetoken=fresh-1"})]
    )
    assert teams.call("GET", "/v1/users/ME/conversations") == {"conversations": []}
    assert authz == [1]
    assert teams.sk["token"] == "fresh-1"
    assert json.loads(config.SKYPE.read_text())["token"] == "fresh-1"


def test_a_second_401_drops_the_cache_and_asks_for_a_login(teams, http, authz):
    http.get(CONVS, status=401)
    with pytest.raises(CotillaError, match=r"HTTP 401: .*refresh; run `cotilla login`$"):
        teams.call("GET", "/v1/users/ME/conversations")
    assert authz == [1]
    assert len(http.calls) == 2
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


@pytest.mark.parametrize(
    ("url", "host"),
    [
        ("https://evil.example/v1/threads/x", "evil.example"),
        ("https://emea.ng.msg.teams.microsoft.com.evil.example/x", "emea.ng.msg.teams.microsoft.com.evil.example"),
        ("http://emea.ng.msg.teams.microsoft.com/v1/threads/x", "emea.ng.msg.teams.microsoft.com"),
    ],
    ids=["foreign host", "lookalike host", "plain http"],
)
def test_request_refuses_foreign_absolute_url(teams, http, url, host):
    with pytest.raises(CotillaError, match=f"^refused to send the skype token to {re.escape(host)}$"):
        teams.call("GET", url)
    assert len(http.calls) == 0


# retries: a throttled or failing chat service is asked again; sleep is recorded by the `sleeps` fixture


@pytest.fixture
def no_jitter(monkeypatch):
    monkeypatch.setattr(client.random, "uniform", lambda _a, _b: 0.5)


def test_request_retries_429_with_retry_after(teams, http, sleeps):
    http.get(CONVS, status=429, headers={"Retry-After": "7"})
    http.get(CONVS, status=429, headers={"Retry-After": "120"})
    http.get(CONVS, json={"conversations": []})
    assert teams.call("GET", "/v1/users/ME/conversations") == {"conversations": []}
    assert sleeps == [7.0, client.MAX_WAIT]
    assert len(http.calls) == 3


def test_retry_after_as_a_date(teams, http, sleeps, monkeypatch):
    monkeypatch.setattr(client.time, "time", lambda: 1_700_000_000.0)
    http.get(CONVS, status=503, headers={"Retry-After": "Tue, 14 Nov 2023 22:13:25 GMT"})
    http.get(CONVS, json={})
    teams.call("GET", "/v1/users/ME/conversations")
    assert sleeps == [5.0]


@pytest.mark.usefixtures("no_jitter")
def test_request_backs_off_without_retry_after(teams, http, sleeps):
    for _ in range(3):
        http.get(CONVS, status=503, headers={"Retry-After": "soon"})
    http.get(CONVS, json={})
    teams.call("GET", "/v1/users/ME/conversations")
    assert sleeps == [1.5, 2.5, 4.5]


def test_request_gives_up_after_retries(teams, http, sleeps):
    http.get(CONVS, status=429, body="slow down")
    with pytest.raises(CotillaError, match=r"-> HTTP 429 slow down$"):
        teams.call("GET", "/v1/users/ME/conversations")
    assert len(http.calls) == 1 + client.THROTTLED
    assert len(sleeps) == client.THROTTLED


def test_a_post_is_retried_when_throttled(teams, http, sleeps):
    http.post(f"{CHAT}/v1/threads", status=429, headers={"Retry-After": "1"})
    http.post(f"{CHAT}/v1/threads", status=201, headers={"Location": f"{CHAT}/v1/threads/19:x@thread.v2"})
    assert teams.create_chat("8:orgid:other") == "19:x@thread.v2"
    assert sleeps == [1.0]


@pytest.mark.usefixtures("no_jitter")
def test_a_server_error_is_retried_once(teams, http, sleeps):
    http.get(CONVS, status=500, body="oops")
    with pytest.raises(CotillaError, match="HTTP 500 oops"):
        teams.call("GET", "/v1/users/ME/conversations")
    assert len(http.calls) == 2
    assert sleeps == [1.5]


def test_a_server_error_then_success(teams, http):
    http.get(CONVS, status=502)
    http.get(CONVS, json={"conversations": [{"id": "x"}]})
    assert teams.call("GET", "/v1/users/ME/conversations") == {"conversations": [{"id": "x"}]}


def test_a_timeout_is_retried_once(teams, http, sleeps):
    http.get(CONVS, body=requests.Timeout("read timed out"))
    http.get(CONVS, json={})
    assert teams.call("GET", "/v1/users/ME/conversations") == {}
    assert len(sleeps) == 1


@pytest.mark.parametrize("failure", [requests.Timeout("read timed out"), 500], ids=["timeout", "500"])
def test_a_post_is_not_repeated_after_a_timeout_or_a_server_error(teams, http, sleeps, failure):
    if isinstance(failure, int):
        http.post(MSGS, status=failure)
    else:
        http.post(MSGS, body=failure)
    with pytest.raises(CotillaError):
        teams.send("19:alerts-prod@thread.v2", "hi")
    assert len(http.calls) == 1
    assert sleeps == []


def test_a_client_error_is_not_retried(teams, http, sleeps):
    http.get(CONVS, status=404)
    with pytest.raises(CotillaError, match="HTTP 404"):
        teams.call("GET", "/v1/users/ME/conversations")
    assert len(http.calls) == 1
    assert sleeps == []


def fixture(name: str) -> dict:
    return json.loads((FIXTURES / name).read_text())


@pytest.fixture
def two_pages_of_conversations(http):
    first = http.get(
        CONVS,
        json=fixture("conversations-1.json"),
        match=[matchers.query_param_matcher({"view": "msnp24Equivalent", "pageSize": "200"})],
    )
    second = http.get(
        CONVS, json=fixture("conversations-2.json"), match=[matchers.query_param_matcher({"syncState": "page2"})]
    )
    return first, second


def test_conversations_follow_the_backward_link(teams, two_pages_of_conversations):
    first, second = two_pages_of_conversations
    got = teams.conversations(500)
    assert [c["threadProperties"]["topic"] for c in got] == ["alerts-prod", "acme-release", "acme-oncall"]
    assert (first.call_count, second.call_count) == (1, 1)
    assert "pageSize" not in second.calls[0].request.url


def test_conversations_stop_at_the_limit(teams, http):
    first = http.get(CONVS, json=fixture("conversations-1.json"))
    assert [c["id"] for c in teams.conversations(1)] == ["19:alerts-prod@thread.v2"]
    assert first.call_count == 1
    assert "pageSize=1" in first.calls[0].request.url


def test_conversations_stop_on_an_empty_page(teams, http):
    http.get(CONVS, json={"conversations": [], "_metadata": {"backwardLink": f"{CONVS}?syncState=loop"}})
    assert teams.conversations(10) == []
    assert len(http.calls) == 1


@pytest.fixture
def two_pages_of_messages(http):
    first = http.get(
        MSGS,
        json=fixture("messages-1.json"),
        match=[matchers.query_param_matcher({"startTime": "1"}, strict_match=False)],
    )
    second = http.get(
        MSGS, json=fixture("messages-2.json"), match=[matchers.query_param_matcher({"syncState": "page2"})]
    )
    return first, second


@pytest.mark.usefixtures("two_pages_of_messages")
def test_messages_come_oldest_first(teams):
    got = teams.messages("19:alerts-prod@thread.v2", 50, None)
    assert [m["content"] for m in got] == [f"<p>message {i}</p>" for i in range(1, 6)]


@pytest.mark.usefixtures("two_pages_of_messages")
def test_messages_stop_at_since(teams):
    got = teams.messages("19:alerts-prod@thread.v2", 50, "2026-11-30T10:03:00.000Z")
    assert [m["content"] for m in got] == ["<p>message 3</p>", "<p>message 4</p>", "<p>message 5</p>"]


@pytest.mark.usefixtures("two_pages_of_messages")
def test_messages_since_uses_instants(teams):
    """11:03+01:00 is 10:03Z: as text it sorts after every message, as an instant it does not."""
    got = teams.messages("19:alerts-prod@thread.v2", 50, "2026-11-30T11:03:00+01:00")
    assert [m["content"] for m in got] == ["<p>message 3</p>", "<p>message 4</p>", "<p>message 5</p>"]


def test_messages_stop_at_the_limit(teams, two_pages_of_messages):
    _, second = two_pages_of_messages
    got = teams.messages("19:alerts-prod@thread.v2", 2, None)
    assert [m["content"] for m in got] == ["<p>message 4</p>", "<p>message 5</p>"]
    assert second.call_count == 0


def test_create_chat_reads_the_location(teams, http):
    other = "8:orgid:00000000-0000-4000-8000-000000000001"
    loc = f"{CHAT}/v1/threads/19%3Ame_other%40unq.gbl.spaces?view=x"
    http.post(f"{CHAT}/v1/threads", status=201, headers={"Location": loc})
    assert teams.create_chat(other) == "19:me_other@unq.gbl.spaces"
    members = json.loads(http.calls[0].request.body)["members"]
    assert [m["id"] for m in members] == ["8:orgid:me", other]


def test_create_chat_without_a_location_raises(teams, http):
    http.post(f"{CHAT}/v1/threads", status=201)
    with pytest.raises(CotillaError, match="named none"):
        teams.create_chat("8:orgid:00000000-0000-4000-8000-000000000001")


def test_send_posts_rich_text_with_a_subject(teams, http):
    http.post(MSGS, json={"OriginalArrivalTime": 1})
    teams.send("19:alerts-prod@thread.v2", "<p>hi</p>", subject="Handover")
    body = json.loads(http.calls[0].request.body)
    assert body["content"] == "<p>hi</p>"
    assert body["messagetype"] == "RichText/Html"
    assert body["imdisplayname"] == "Me"
    assert body["properties"] == {"importance": "", "subject": "Handover"}


@pytest.mark.parametrize(("remove", "method"), [(False, "PUT"), (True, "DELETE")])
def test_react_puts_or_deletes_the_emotions_property(teams, http, remove, method):
    http.add(method, f"{MSGS}/1700000000005/properties", match=[matchers.query_param_matcher({"name": "emotions"})])
    teams.react("19:alerts-prod@thread.v2", "1700000000005", "like", remove=remove)
    emotions = json.loads(http.calls[0].request.body)["emotions"]
    assert emotions["key"] == "like"
    assert ("value" in emotions) is not remove


def test_set_property_names_the_property(teams, http):
    url = f"{CONVS}/19%3Aalerts-prod%40thread.v2/properties"
    http.put(url, match=[matchers.query_param_matcher({"name": "alerts"})])
    teams.set_property("19:alerts-prod@thread.v2", "alerts", "false")
    assert json.loads(http.calls[0].request.body) == {"alerts": "false"}


def ams_object(http):
    http.post(f"{AMS}/", json={"id": "0-weu-d1-abc"})
    http.put(f"{AMS}/0-weu-d1-abc/content/imgpsh")
    return f"{AMS}/0-weu-d1-abc/views/imgo/status"


def test_ams_upload_polls_until_the_view_is_ready(teams, http, sleeps):
    status = ams_object(http)
    http.get(status, json={"view_state": "processing"})
    http.get(status, json={"view_state": "ready"})
    url = teams.ams_upload("19:alerts-prod@thread.v2", b"png", "image/png", "pish/image", "imgpsh", "imgo")
    assert url == f"{AMS}/0-weu-d1-abc/views/imgo"
    assert sleeps == [1]
    create = http.calls[0].request
    assert json.loads(create.body)["permissions"] == {"19:alerts-prod@thread.v2": ["read"]}
    assert create.headers["Authorization"] == "skype_token skype-token"
    assert create.headers["User-Agent"].endswith("/49")
    assert http.calls[1].request.headers["Content-Type"] == "image/png"


def test_ams_upload_times_out(teams, http, sleeps):
    http.get(ams_object(http), json={"view_state": "processing"})
    with pytest.raises(CotillaError, match="not ready after 30 s"):
        teams.ams_upload("19:alerts-prod@thread.v2", b"png", "image/png", "pish/image", "imgpsh", "imgo")
    assert len(sleeps) == 30


def test_ams_create_failure(teams, http):
    http.post(f"{AMS}/", status=403, body="denied")
    with pytest.raises(CotillaError, match="ams create pish/image -> HTTP 403 denied"):
        teams.ams_upload("19:alerts-prod@thread.v2", b"png", "image/png", "pish/image", "imgpsh", "imgo")


def test_ams_upload_failure(teams, http):
    http.post(f"{AMS}/", json={"id": "0-weu-d1-abc"})
    http.put(f"{AMS}/0-weu-d1-abc/content/imgpsh", status=413)
    with pytest.raises(CotillaError, match="ams upload 0-weu-d1-abc -> HTTP 413"):
        teams.ams_upload("19:alerts-prod@thread.v2", b"png", "image/png", "pish/image", "imgpsh", "imgo")


CSA = "https://teams.microsoft.com/api/csa/emea/api"


@pytest.fixture
def scoped(monkeypatch):
    """Access tokens for CSA and NSS, without MSAL: the scope each call asked for."""
    asked: list[str] = []

    def token(scope):
        asked.append(scope)
        return {"access_token": f"aad-{scope.split('//')[1].split('.')[0]}"}

    monkeypatch.setattr(client, "token", token)
    return asked


@pytest.mark.parametrize(
    ("cached", "region"),
    [
        ({"region": "apac", "chat": "https://teams.microsoft.com/api/chatsvc/apac"}, "apac"),
        ({"chat": "https://amer.ng.msg.teams.microsoft.com"}, "amer"),
    ],
    ids=["from authz", "from the chat host"],
)
def test_the_csa_region(cached, region):
    config.STATE.mkdir(parents=True, exist_ok=True)
    config.SKYPE.write_text(json.dumps({"token": "t", "expires": time.time() + 3600, "nss": "", **cached}))
    assert client.Teams().region == region


def test_csa_sends_the_bearer_token_and_the_flags(teams, http, scoped):
    flags = matchers.query_param_matcher(client.CSA_Q)
    bearer = matchers.header_matcher({"Authorization": "Bearer aad-chatsvcagg"})
    http.get(f"{CSA}/v1/teams/users/me/conversationFolders", json={"conversationFolders": []}, match=[flags, bearer])
    assert teams.folders() == {"conversationFolders": []}
    assert scoped == [client.CSA_SCOPE]


@pytest.mark.usefixtures("scoped")
def test_folder_actions_carry_the_hierarchy_version(teams, http):
    url = f"{CSA}/v1/teams/users/me/conversationFolders"
    http.get(url, json={"folderHierarchyVersion": 7})
    http.post(url, json={})
    teams.folder_actions([{"action": "ReorderFolders"}], folderName="Acme")
    body = json.loads(http.calls[1].request.body)
    assert body["folderHierarchyVersion"] == 7
    assert body["folderName"] == "Acme"
    assert body["actions"] == [{"action": "ReorderFolders"}]


@pytest.mark.usefixtures("scoped")
def test_channels_flatten_the_teams(teams, http):
    team = {
        "id": "19:team@thread.tacv2",
        "tenantId": "00000000-0000-4000-8000-000000000002",
        "displayName": "Acme",
        "channels": [{"id": "19:general@thread.tacv2", "displayName": "General", "isMember": True}],
    }
    http.get(f"{CSA}/v2/teams/users/me", json={"teams": [team]})
    assert teams.channels() == {
        "19:general@thread.tacv2": {
            "team": "19:team@thread.tacv2",
            "tenant": "00000000-0000-4000-8000-000000000002",
            "teamName": "Acme",
            "channel": "General",
            "member": True,
        }
    }


@pytest.mark.parametrize(
    ("kwargs", "shown"),
    [
        ({"json": {"error": "folder not found"}}, "folder not found"),
        ({"json": {"message": "no error key"}}, '{"message": "no error key"}'),
        ({"body": "<html>bad gateway</html>"}, "<html>bad gateway</html>"),
        ({"json": ["not", "an", "object"]}, '["not", "an", "object"]'),
    ],
)
@pytest.mark.usefixtures("scoped")
def test_csa_errors(teams, http, kwargs, shown):
    http.get(f"{CSA}/v1/teams/users/me/conversationFolders", status=502, **kwargs)
    with pytest.raises(CotillaError) as e:
        teams.folders()
    assert str(e.value) == f"csa GET v1/teams/users/me/conversationFolders -> HTTP 502 {shown}"


NSS_CHANNEL = (
    "https://teams.microsoft.com/api/mt/part/emea-02/v1/me/notificationSettings"
    "/team/19%3Ateam%40thread.tacv2/channel/19%3Ageneral%40thread.tacv2"
)


def test_channel_notify_posts_to_nss(teams, http, scoped):
    tenant = "00000000-0000-4000-8000-000000000002"
    http.post(NSS_CHANNEL, match=[matchers.query_param_matcher({"threadTenantId": tenant})])
    teams.channel_notify("19:team@thread.tacv2", "19:general@thread.tacv2", tenant, {"level": "off"})
    request = http.calls[0].request
    assert request.headers["Authorization"] == "Bearer aad-uis"
    assert request.headers["X-Skypetoken"] == "skype-token"
    assert json.loads(request.body) == {"level": "off"}
    assert scoped == [client.UIS_SCOPE]


@pytest.mark.usefixtures("scoped")
def test_channel_notify_failure(teams, http):
    http.post(NSS_CHANNEL, status=400, body="bad level")
    with pytest.raises(CotillaError, match=re.escape("nss 19:general@thread.tacv2 -> HTTP 400 bad level")):
        teams.channel_notify("19:team@thread.tacv2", "19:general@thread.tacv2", "t", {})


def test_channel_notify_without_nss_raises(teams, http, scoped):
    teams.sk["nss"] = ""
    with pytest.raises(CotillaError, match="no notification service"):
        teams.channel_notify("19:team@thread.tacv2", "19:general@thread.tacv2", "t", {})
    assert len(http.calls) == 0
    assert scoped == []


def test_set_topic(teams, http):
    http.put(f"{CHAT}/v1/threads/19%3Aalerts-prod%40thread.v2/properties")
    teams.set_topic("19:alerts-prod@thread.v2", "Alerts")
    assert json.loads(http.calls[0].request.body) == {"topic": "Alerts"}


def test_set_picture_points_at_the_ams_url(teams, http):
    http.put(f"{CHAT}/v1/threads/19%3Aalerts-prod%40thread.v2/properties")
    teams.set_picture("19:alerts-prod@thread.v2", f"{AMS}/x/views/avatar_fullsize")
    assert json.loads(http.calls[0].request.body) == {"picture": f"URL@{AMS}/x/views/avatar_fullsize"}


# network failures: no answer at all becomes a CotillaError that names only the method and the host


def test_a_chatsvc_timeout_names_the_host(teams, http):
    http.get(CONVS, body=requests.Timeout("read timed out: skypetoken=secret"))
    with pytest.raises(CotillaError, match=r"^GET emea\.ng\.msg\.teams\.microsoft\.com: Timeout$"):
        teams.call("GET", "/v1/users/ME/conversations")


def test_an_unregistered_route_is_a_connection_error(teams):
    with pytest.raises(CotillaError, match=r"^GET emea\.ng\.msg\.teams\.microsoft\.com: ConnectionError$"):
        teams.call("GET", "/v1/users/ME/conversations")


@pytest.mark.usefixtures("scoped")
def test_a_csa_connection_error(teams, http):
    http.get(f"{CSA}/v1/teams/users/me/conversationFolders", body=requests.ConnectionError("reset"))
    with pytest.raises(CotillaError, match=r"^GET teams\.microsoft\.com: ConnectionError$"):
        teams.folders()


@pytest.mark.usefixtures("scoped")
def test_an_nss_connection_error(teams, http):
    http.post(NSS_CHANNEL, body=requests.ConnectionError("reset"))
    with pytest.raises(CotillaError, match=r"^POST teams\.microsoft\.com: ConnectionError$"):
        teams.channel_notify("19:team@thread.tacv2", "19:general@thread.tacv2", "t", {})


@pytest.mark.parametrize(("answered", "method"), [(0, "POST"), (1, "PUT"), (2, "GET")])
def test_an_ams_connection_error(teams, http, sleeps, answered, method):
    """AMS answers the first `answered` steps; the next one never gets a reply."""
    http.post(f"{AMS}/", json={"id": "0-weu-d1-abc"})
    http.put(f"{AMS}/0-weu-d1-abc/content/imgpsh")
    for call in http.registered()[answered:]:
        http.remove(call)
    with pytest.raises(CotillaError, match=rf"^{method} as-prod\.asyncgw\.teams\.microsoft\.com: ConnectionError$"):
        teams.ams_upload("19:alerts-prod@thread.v2", b"png", "image/png", "pish/image", "imgpsh", "imgo")
    assert sleeps == []


@pytest.mark.usefixtures("scoped", "sleeps")
def test_the_skype_token_goes_only_to_the_chat_service_the_media_store_and_the_notifications(teams, http):
    """The documented allow-list: the chat host, AMS and NSS see the skype token; CSA does not."""
    http.get(CONVS, json={"conversations": []})
    http.get(ams_object(http), json={"view_state": "ready"})
    http.get(f"{CSA}/v1/teams/users/me/conversationFolders", json={"folderHierarchyVersion": 1})
    http.post(NSS_CHANNEL)
    teams.call("GET", "/v1/users/ME/conversations")
    teams.ams_upload("19:alerts-prod@thread.v2", b"png", "image/png", "pish/image", "imgpsh", "imgo")
    teams.folders()
    teams.channel_notify("19:team@thread.tacv2", "19:general@thread.tacv2", "t", {})
    carried = [c.request.url for c in http.calls if any("skype-token" in v for v in c.request.headers.values())]
    services = {next((s for s in (CHAT, AMS, NSS, CSA) if url.startswith(s)), url) for url in carried}
    assert len(http.calls) == 6
    assert services == {CHAT, AMS, NSS}


# CSA, NSS and AMS are retried as the chat service is


@pytest.mark.usefixtures("scoped")
def test_csa_is_retried_when_throttled(teams, http, sleeps):
    url = f"{CSA}/v1/teams/users/me/conversationFolders"
    http.get(url, status=429, headers={"Retry-After": "2"})
    http.get(url, json={"conversationFolders": []})
    assert teams.folders() == {"conversationFolders": []}
    assert sleeps == [2.0]


@pytest.mark.usefixtures("scoped")
def test_nss_is_retried_when_unavailable(teams, http, sleeps):
    http.post(NSS_CHANNEL, status=503, headers={"Retry-After": "1"})
    http.post(NSS_CHANNEL)
    teams.channel_notify("19:team@thread.tacv2", "19:general@thread.tacv2", "t", {})
    assert len(http.calls) == 2
    assert sleeps == [1.0]


def test_ams_create_is_retried_when_throttled(teams, http, sleeps):
    http.post(f"{AMS}/", status=429, headers={"Retry-After": "3"})
    http.get(ams_object(http), json={"view_state": "ready"})
    url = teams.ams_upload("19:alerts-prod@thread.v2", b"png", "image/png", "pish/image", "imgpsh", "imgo")
    assert url == f"{AMS}/0-weu-d1-abc/views/imgo"
    assert sleeps[0] == 3.0  # then the next request waits out the same hold


def test_ams_create_is_not_repeated_after_a_server_error(teams, http, sleeps):
    http.post(f"{AMS}/", status=500, body="oops")
    with pytest.raises(CotillaError, match="ams create pish/image -> HTTP 500 oops"):
        teams.ams_upload("19:alerts-prod@thread.v2", b"png", "image/png", "pish/image", "imgpsh", "imgo")
    assert len(http.calls) == 1
    assert sleeps == []
