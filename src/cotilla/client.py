"""One HTTP session against the Teams web client's services: chatsvc, CSA, NSS and AMS."""

import json
import random
import threading
import time
from collections.abc import Iterator
from email.utils import parsedate_to_datetime
from itertools import islice
from typing import Any
from urllib.parse import quote, unquote, urlsplit

import requests

from cotilla.auth import CSA_SCOPE, SKYPE_SCOPE, UIS_SCOPE, forget_skype, skype, token
from cotilla.errors import CotillaError, network
from cotilla.text import AMS_HOSTS, CHAT_FILES, before, file_property, instant

# How a request is retried, to the chat service and to CSA, NSS and AMS alike: a throttled (429) or
# unavailable (503) answer up to THROTTLED times, waiting what Retry-After asks for, at most MAX_WAIT
# seconds; any other 5xx or a timeout once, and only for a method that is safe to repeat. A POST that
# timed out may have been delivered already.
THROTTLED = 3
MAX_WAIT = 30.0
IDEMPOTENT = frozenset({"GET", "HEAD", "PUT", "DELETE", "OPTIONS"})

CSA_Q = {"supportsAdditionalSystemGeneratedFolders": "true", "supportsSliceItems": "true"}

# AMS, the store behind inline images and group pictures. It parses a platform id out of the
# User-Agent: a Teams desktop one with the trailing "/49" works; python-requests' default gets 400.
AMS = "https://as-prod.asyncgw.teams.microsoft.com/v1/objects"
MAX_DOWNLOAD = 20 * 2**20  # bytes: the largest image `ams_get` returns

# Microsoft Graph, for the files of a chat, which live in the sender's OneDrive. It takes the Teams
# client's token for Graph; the upload URL of a session is pre-authorised and gets no token.
GRAPH = "https://graph.microsoft.com/v1.0"
GRAPH_SCOPE = "https://graph.microsoft.com/.default"
CHUNK = 32 * 320 * 2**10  # bytes of one upload request: 10 MiB, a multiple of 320 KiB as Graph asks
AMS_UA = (
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) "
    "Chrome/130.0.0.0 Safari/537.36 Edg/130.0.0.0 Teams/25060.205.3499.6849/49"
)


def retry_after(r: requests.Response) -> float | None:
    """The wait a Retry-After header asks for, in seconds or as a date, capped at MAX_WAIT."""
    value = r.headers.get("Retry-After", "").strip()
    if not value:
        return None
    try:
        wait = float(value)
    except ValueError:
        try:
            wait = parsedate_to_datetime(value).timestamp() - time.time()
        except (TypeError, ValueError):
            return None
    return min(max(wait, 0.0), MAX_WAIT)


def backoff(attempt: int) -> float:
    """1, 2, 4 … seconds for attempt 0, 1, 2 …, with up to a second of jitter, capped at MAX_WAIT."""
    return min(2.0**attempt + random.uniform(0, 1), MAX_WAIT)  # noqa: S311 - jitter, not a secret


class Teams:
    """One session against the chat service, CSA and NSS."""

    def __init__(self) -> None:
        self.s = requests.Session()
        # CSA, NSS and AMS each take their own credentials: their session never carries the skype header
        self.plain = requests.Session()
        # Several threads may read through one session (see ops.each_chat). A throttled answer holds
        # all of them until `_resume`, a time.time(), so the pool slows down instead of retrying at once.
        self._gate = threading.Lock()
        self._resume = 0.0
        self._use(skype())

    def _use(self, sk: dict) -> None:
        """Take `sk` (from `skype()`) as this session's token and services."""
        self.sk = sk
        self.s.headers["Authentication"] = f"skypetoken={sk['token']}"
        # the CSA region: authsvc's own, or for a cache written before it was kept, the chat host's first label
        self.region = sk.get("region") or urlsplit(sk["chat"]).netloc.split(".")[0]

    def refresh(self) -> None:
        """Drop the cached skype token and get a new one from authsvc."""
        forget_skype()
        self._use(skype())

    # chat service

    def url(self, path: str) -> str:
        """The chat-service URL of `path`; a full URL, such as a backward link, only on the same host.

        The session sends the skype token with every request, so a URL on any other host is refused.
        """
        if not path.startswith(("https://", "http://")):
            return self.sk["chat"] + path
        parts = urlsplit(path)
        if parts.scheme != "https" or parts.netloc != urlsplit(self.sk["chat"]).netloc:
            raise CotillaError(f"refused to send the skype token to {parts.netloc}")
        return path

    def request(self, method: str, path: str, **kw: Any) -> requests.Response:
        url = self.url(path)
        with network(method, url):
            r = self._send(method, url, **kw)
        if r.status_code == 401:
            # the cached token was revoked or expired early: a 401 means nothing was done, so ask once more
            self.refresh()
            url = self.url(path)
            with network(method, url):
                r = self._send(method, url, **kw)
        if r.status_code == 401:
            forget_skype()
            raise CotillaError("chatsvc -> HTTP 401: skype token refused after a refresh; run `cotilla login`")
        if r.status_code >= 400:
            raise CotillaError(f"chatsvc {method} {url} -> HTTP {r.status_code} {r.text[:300]}")
        return r

    def hold(self, seconds: float) -> None:
        """Make every request of this session, in any thread, wait `seconds` from now before it is sent."""
        with self._gate:
            self._resume = max(self._resume, time.time() + seconds)

    def _wait_turn(self) -> None:
        """Wait until a throttled answer's hold (see `hold`) is over."""
        with self._gate:
            wait = self._resume - time.time()
        if wait > 0:
            time.sleep(wait)

    def _send(self, method: str, url: str, session: requests.Session | None = None, **kw: Any) -> requests.Response:
        """One request, retried as THROTTLED, MAX_WAIT and IDEMPOTENT say.

        It goes through `session`, by default the chat service's, which carries the skype token.
        A throttled answer (429 or 503) holds the whole session for its wait, so the other threads
        reading through it wait too; another failure waits in its own thread only.
        """
        attempt, held = 0, False
        kw.setdefault("timeout", 60)
        while True:
            if not held:
                self._wait_turn()
            held = False
            try:
                r = (session or self.s).request(method, url, **kw)
            except requests.Timeout:
                if attempt or method not in IDEMPOTENT:
                    raise
                wait = None
            else:
                throttled = r.status_code in {429, 503} and attempt < THROTTLED
                failed = r.status_code >= 500 and not attempt and method in IDEMPOTENT
                if not (throttled or failed):
                    return r
                wait = retry_after(r)
                if throttled:  # hold the other threads for as long as this one waits
                    wait = backoff(attempt) if wait is None else wait
                    self.hold(wait)
                    held = True
            time.sleep(backoff(attempt) if wait is None else wait)
            attempt += 1

    def call(self, method: str, path: str, **kw: Any) -> dict:
        r = self.request(method, path, **kw)
        try:
            return r.json() if r.content else {}
        except ValueError:
            return {}

    def conversations(self, limit: int) -> list[dict]:
        out: list[dict] = []
        url: str | None = "/v1/users/ME/conversations"
        params: dict | None = {"view": "msnp24Equivalent", "pageSize": min(limit, 200)}
        while url and len(out) < limit:
            data = self.call("GET", url, params=params)
            batch = data.get("conversations", [])
            if not batch:
                break
            out += batch
            url, params = (data.get("_metadata") or {}).get("backwardLink"), None
        return out[:limit]

    def pages(self, conv: str, since: str | None) -> Iterator[dict]:
        """The messages of a conversation, newest first, a page fetched only when the last is used up.

        With `since` (an ISO time), it stops at the first message that arrived before it, compared
        as instants.
        """
        start = instant(since)
        url: str | None = f"/v1/users/ME/conversations/{quote(conv, safe='')}/messages"
        params: dict | None = {"view": "msnp24Equivalent|supportsMessageProperties", "pageSize": 200, "startTime": 1}
        while url:
            data = self.call("GET", url, params=params)
            batch = data.get("messages", [])
            if not batch:
                return
            for m in batch:
                if start and before(m.get("originalarrivaltime"), start):
                    return
                yield m
            url = (data.get("_metadata") or {}).get("backwardLink")
            params = None

    def messages(self, conv: str, limit: int, since: str | None) -> list[dict]:
        """The last `limit` messages of a conversation since `since`, oldest first; see `pages`."""
        return list(reversed(list(islice(self.pages(conv, since), limit))))

    def message(self, conv: str, message: str) -> dict:
        """One message by its id. Experimental: nobody has checked this route against a live account."""
        m = self.call("GET", f"/v1/users/ME/conversations/{quote(conv, safe='')}/messages/{quote(message, safe='')}")
        if m.get("id") != message:
            raise CotillaError(f"chatsvc gave no message {message} in {conv}")
        return m

    def _body(self, content: str, props: dict) -> dict:
        """A message as the chat service takes it, from the user, as HTML."""
        return {
            "content": content,
            "messagetype": "RichText/Html",
            "contenttype": "text",
            "clientmessageid": str(random.randrange(10**18, 10**19)),  # noqa: S311 - a message id, not a secret
            "imdisplayname": self.sk.get("name") or "",
            "properties": props,
        }

    def send(self, conv: str, content: str, subject: str | None = None, props: dict | None = None) -> dict:
        """Post to a chat, a channel (a new post) or a channel thread (`<channel>;messageid=<post>`).

        `props` are more message properties, such as the `mentions` or the quoted `qtdMsgs` of a reply.
        """
        props = {"importance": "", **({"subject": subject} if subject else {}), **(props or {})}
        return self.call(
            "POST", f"/v1/users/ME/conversations/{quote(conv, safe='')}/messages", json=self._body(content, props)
        )

    def edit(self, conv: str, message: str, content: str, props: dict | None = None) -> None:
        """Replace the text of one of the user's messages; Teams marks it as edited."""
        path = f"/v1/users/ME/conversations/{quote(conv, safe='')}/messages/{quote(message, safe='')}"
        self.call("PUT", path, json={**self._body(content, props or {}), "skypeeditedid": message})

    def members(self, conv: str) -> list[str]:
        """The MRIs of a thread's members. A channel's thread lists only a few, not its team's members."""
        thread = self.call("GET", f"/v1/threads/{quote(conv, safe='')}", params={"view": "msnp24Equivalent"})
        return [m["id"] for m in thread.get("members") or [] if isinstance(m, dict) and m.get("id")]

    def leave(self, conv: str) -> None:
        """Take the user off a thread's member list: a group chat, or a team by its id (its General channel's)."""
        self.call("DELETE", f"/v1/threads/{quote(conv, safe='')}/members/{self.sk['me']}")

    def delete(self, conv: str, message: str) -> None:
        """Delete one of the user's messages; it stays in the history as deleted."""
        self.call("DELETE", f"/v1/users/ME/conversations/{quote(conv, safe='')}/messages/{quote(message, safe='')}")

    def set_property(
        self, conv: str, name: str, value: str, params: dict | None = None, headers: dict | None = None
    ) -> None:
        self.call(
            "PUT",
            f"/v1/users/ME/conversations/{quote(conv, safe='')}/properties",
            params={"name": name, **(params or {})},
            json={name: value},
            headers=headers or {},
        )

    def react(self, conv: str, message: str, key: str, remove: bool = False) -> None:
        """Add or take back the user's reaction: the message property `emotions`."""
        path = f"/v1/users/ME/conversations/{quote(conv, safe='')}/messages/{quote(message, safe='')}/properties"
        body = {"emotions": {"key": key} if remove else {"key": key, "value": int(time.time() * 1000)}}
        self.call("DELETE" if remove else "PUT", path, params={"name": "emotions"}, json=body)

    def create_chat(self, other: str) -> str:
        """The one-on-one thread with `other` (an MRI), created when it does not exist yet."""
        body = {
            "members": [{"id": self.sk["me"], "role": "Admin"}, {"id": other, "role": "Admin"}],
            "properties": {
                "threadType": "chat",
                "chatFilesIndexId": "2",
                "fixedRoster": "true",
                "uniquerosterthread": "true",
            },
        }
        r = self.request("POST", "/v1/threads", json=body)
        location = r.headers.get("Location") or ""
        if "/threads/" not in location:
            raise CotillaError(f"chatsvc created a thread but named none (Location: {location!r})")
        return unquote(location.rsplit("/threads/", 1)[1].split("?")[0])

    def set_picture(self, conv: str, url: str) -> None:
        self.call(
            "PUT",
            f"/v1/threads/{quote(conv, safe='')}/properties",
            params={"name": "picture"},
            json={"picture": f"URL@{url}"},
        )

    def set_topic(self, conv: str, name: str) -> None:
        self.call(
            "PUT",
            f"/v1/threads/{quote(conv, safe='')}/properties",
            params={"name": "topic"},
            json={"topic": name},
        )

    # AMS: inline images and group pictures

    def ams_upload(self, conv: str, data: bytes, ctype: str, kind: str, content: str, view: str) -> str:
        """Upload `data` readable by `conv`'s members; the URL of `view` once AMS has made it."""
        h = {"Authorization": f"skype_token {self.sk['token']}", "User-Agent": AMS_UA}
        body = {"type": kind, "permissions": {conv: ["read"]}}
        with network("POST", AMS):
            r = self._send("POST", AMS + "/", self.plain, headers=h, json=body)
        if r.status_code >= 300:
            raise CotillaError(f"ams create {kind} -> HTTP {r.status_code} {r.text[:300]}")
        oid = r.json()["id"]
        with network("PUT", AMS):
            r = self._send(
                "PUT",
                f"{AMS}/{oid}/content/{content}",
                self.plain,
                headers={**h, "Content-Type": ctype},
                data=data,
                timeout=120,
            )
        if r.status_code >= 300:
            raise CotillaError(f"ams upload {oid} -> HTTP {r.status_code} {r.text[:300]}")
        for _ in range(30):
            with network("GET", AMS):
                st = self._send("GET", f"{AMS}/{oid}/views/{view}/status", self.plain, headers=h, timeout=30)
            if st.ok and st.json().get("view_state") == "ready":
                return f"{AMS}/{oid}/views/{view}"
            time.sleep(1)
        raise CotillaError(f"ams {oid}: view {view} not ready after 30 s")

    def ams_get(self, url: str) -> tuple[bytes, str]:
        """(the bytes, the content type) of one AMS view, such as an inline image; at most MAX_DOWNLOAD bytes.

        `url` must be a view on a media store host (see `text.ams_view`), as the skype token goes with it.
        """
        host = urlsplit(url).hostname or ""
        if not url.startswith("https://") or not host.endswith(AMS_HOSTS):
            raise CotillaError(f"refused to send the skype token to {host}")
        h = {"Authorization": f"skype_token {self.sk['token']}", "User-Agent": AMS_UA}
        with network("GET", url):
            r = self._send("GET", url, self.plain, headers=h)
        if r.status_code >= 300:
            raise CotillaError(f"ams GET {urlsplit(url).path} -> HTTP {r.status_code} {r.text[:300]}")
        if len(r.content) > MAX_DOWNLOAD:
            raise CotillaError(f"ams {urlsplit(url).path}: over {MAX_DOWNLOAD // 2**20} MB")
        return r.content, (r.headers.get("Content-Type") or "").split(";")[0].strip().lower()

    # Graph: the files of a chat, in the user's OneDrive

    def graph(self, method: str, path: str, **kw: Any) -> dict:
        """One Graph request on `path` (under GRAPH) with the Teams client's Graph token; its JSON."""
        url = GRAPH + path
        h = {"Authorization": f"Bearer {token(GRAPH_SCOPE)['access_token']}"}
        with network(method, url):
            r = self._send(method, url, self.plain, headers=h, **kw)
        if r.status_code >= 300:
            raise CotillaError(f"graph {method} {urlsplit(url).path} -> HTTP {r.status_code} {r.text[:300]}")
        return r.json() if r.content else {}

    def upload_file(self, name: str, data: bytes) -> dict:
        """Put `data` in the user's OneDrive, in CHAT_FILES, as `name` (renamed when it is taken); the driveItem.

        It goes through an upload session in CHUNK pieces, so its size is not limited to Graph's 4 MB
        simple upload. The session URL is on the tenant's SharePoint host and gets no token.
        """
        path = f"/me/drive/root:/{quote(CHAT_FILES)}/{quote(name)}:/createUploadSession"
        session = self.graph("POST", path, json={"item": {"@microsoft.graph.conflictBehavior": "rename"}})
        url = session.get("uploadUrl") or ""
        if urlsplit(url).scheme != "https":
            raise CotillaError("graph gave no https upload URL for the file")
        total, r = len(data), None
        for start in range(0, total, CHUNK):
            part = data[start : start + CHUNK]
            span = f"bytes {start}-{start + len(part) - 1}/{total}"
            with network("PUT", url):
                r = self._send("PUT", url, self.plain, headers={"Content-Range": span}, data=part, timeout=300)
            if r.status_code >= 300:
                raise CotillaError(f"graph upload of {name} -> HTTP {r.status_code} {r.text[:300]}")
        if r is None or r.status_code not in {200, 201}:
            raise CotillaError(f"graph upload of {name} did not finish")
        return r.json()

    def share_file(self, name: str, data: bytes) -> dict:
        """Upload a file for a chat and share it with a view link for the organisation, as the Teams
        client does; the entry of the message's `files` property (see `text.file_property`)."""
        item = self.upload_file(name, data)
        view = {"type": "view", "scope": "organization"}
        link = self.graph("POST", f"/me/drive/items/{item['id']}/createLink", json=view)
        item = self.graph("GET", f"/me/drive/items/{item['id']}?$select=id,name,sharepointIds")
        drive = self.graph("GET", "/me/drive?$select=webUrl")
        return file_property(item, drive["webUrl"], link)

    # CSA: sidebar sections and the teams list

    def csa(self, method: str, api: str, body: dict | None = None) -> dict:
        url = f"https://teams.microsoft.com/api/csa/{self.region}/api/{api}"
        h = {"Authorization": f"Bearer {token(CSA_SCOPE)['access_token']}", "Content-Type": "application/json"}
        with network(method, url):
            r = self._send(
                method, url, self.plain, params=CSA_Q, headers=h, data=None if body is None else json.dumps(body)
            )
        if r.status_code >= 300:
            try:
                data = r.json()
            except ValueError:
                data = None
            err = (data.get("error") if isinstance(data, dict) else None) or r.text[:300]
            raise CotillaError(f"csa {method} {api} -> HTTP {r.status_code} {err}")
        return r.json() if r.content else {}

    def folders(self) -> dict:
        return self.csa("GET", "v1/teams/users/me/conversationFolders")

    def folder_actions(self, actions: list[dict], **extra: Any) -> dict:
        version = self.folders()["folderHierarchyVersion"]
        body = {"folderHierarchyVersion": version, **dict.fromkeys(CSA_Q, True), **extra, "actions": actions}
        return self.csa("POST", "v1/teams/users/me/conversationFolders", body)

    def teams(self) -> list[dict]:
        """The user's teams as the team list has them, each with its `channels`."""
        return self.csa("GET", "v2/teams/users/me?isPrefetch=false&enableMembershipSummary=true").get("teams", [])

    def channels(self) -> dict[str, dict]:
        """Each channel of the user's teams by its id; a shared channel under the last team that lists it."""
        out = {}
        for t in self.teams():
            for c in t.get("channels", []):
                out[c["id"]] = {
                    "team": t["id"],
                    "tenant": t.get("tenantId"),
                    "teamName": t["displayName"],
                    "channel": c["displayName"],
                    "member": bool(c.get("isMember")),
                }
        return out

    # the middle tier: the calendar

    def calendar(self, start: str, end: str) -> list[dict]:
        """The user's calendar events that overlap [start, end), two UTC times, as the Teams calendar lists them.

        The Teams middle tier answers with the Outlook calendar of the account, each occurrence of a
        series as its own event, on the same Bearer token that authsvc takes.
        """
        url = f"https://teams.microsoft.com/api/mt/{self.region}/beta/me/calendarEvents"
        h = {"Authorization": f"Bearer {token(SKYPE_SCOPE)['access_token']}"}
        with network("GET", url):
            r = self._send("GET", url, self.plain, params={"StartDate": start, "EndDate": end}, headers=h)
        if r.status_code >= 300:
            raise CotillaError(f"calendar GET -> HTTP {r.status_code} {r.text[:300]}")
        try:
            value = r.json().get("value") if r.content else []
        except ValueError as e:
            raise CotillaError("calendar GET gave no JSON") from e
        return [ev for ev in value or [] if isinstance(ev, dict)]

    # NSS: channel notifications

    def channel_notify(self, team: str, channel: str, tenant: str, body: dict) -> None:
        if not self.sk.get("nss"):
            raise CotillaError("no notification service in this tenant's region list")
        url = (
            f"{self.sk['nss']}/v1/me/notificationSettings/team/{quote(team, safe='')}/channel/{quote(channel, safe='')}"
        )
        h = {
            "Authorization": f"Bearer {token(UIS_SCOPE)['access_token']}",
            "X-Skypetoken": self.sk["token"],
            "Content-Type": "application/json;charset=UTF-8",
        }
        with network("POST", url):
            r = self._send("POST", url, self.plain, params={"threadTenantId": tenant}, headers=h, data=json.dumps(body))
        if r.status_code >= 300:
            raise CotillaError(f"nss {channel} -> HTTP {r.status_code} {r.text[:300]}")
