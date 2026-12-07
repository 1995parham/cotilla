"""Ring a person in Teams through the Teams web client, in a browser that Playwright drives.

No route of the chat service places a call: a call is WebRTC media between the Teams client and
Microsoft's media servers. So cotilla opens the one-on-one chat in Teams web, in a browser profile
of its own that `cotilla call-login` signed in once, and clicks "Audio call", as a person does.

The microphone is never the computer's. The browser gets a fake device, and the page's request
for a microphone gets a silent track from Web Audio instead. When the person answers, that track
plays the audio file the caller chose; without one the call stays silent. The call ends when the
file ends, when the ring time runs out with no answer, or after the talk time.

Playwright is an optional dependency (`cotilla[call]`): it is imported only here, only when a
call or the browser login runs.
"""

import base64
import hashlib
import json
import re
import time
import wave
from collections.abc import Callable, Generator
from contextlib import contextmanager, suppress
from pathlib import Path
from typing import TYPE_CHECKING, Any
from urllib.parse import quote, urlsplit

from cotilla import config
from cotilla.errors import CotillaError

if TYPE_CHECKING:
    from playwright.sync_api import BrowserContext, Page, Request

TEAMS = "https://teams.microsoft.com/v2/"
LOGIN_WAIT = 300  # seconds `call-login` waits for the person to sign in
LOAD_WAIT = 60  # seconds a call waits for Teams web to load the chat and show who is signed in
UI_WAIT = 30  # seconds a call waits for the call window after the click
MAX_AUDIO = 10 * 60  # seconds: a longer audio file is refused
MAX_AUDIO_BYTES = 50 * 2**20  # bytes: a larger audio file is refused before it is read

# Run in every page before Teams' own code. getUserMedia hands Teams a Web Audio track in place of a
# microphone: silent until window.__cotillaPlay(base64 audio) plays a file into it. A camera request
# is refused, so the call stays audio only.
INIT_SCRIPT = """
(() => {
  if (window.__cotillaPlay) return;
  let ctx, dest;
  const graph = () => {
    if (!ctx) {
      ctx = new AudioContext();
      dest = ctx.createMediaStreamDestination();
    }
    return { ctx, dest };
  };
  const md = navigator.mediaDevices;
  if (md && md.getUserMedia) {
    md.getUserMedia = async (constraints) => {
      if (constraints && constraints.video) throw new DOMException("no camera", "NotAllowedError");
      const { dest } = graph();
      window.__cotillaUsed = true;
      return new MediaStream(dest.stream.getAudioTracks().map((t) => t.clone()));
    };
  }
  window.__cotillaPlay = async (b64) => {
    const { ctx, dest } = graph();
    await ctx.resume();
    const bytes = Uint8Array.from(atob(b64), (c) => c.charCodeAt(0));
    const buffer = await ctx.decodeAudioData(bytes.buffer);
    const source = ctx.createBufferSource();
    source.buffer = buffer;
    source.connect(dest);
    source.start();
    return buffer.duration;
  };
})();
"""


def audio_info(path: str, root: Path | None = None) -> dict:
    """The length, rate and channels of a WAV file, and its print (size and a hash), without its data.

    A missing file, one over MAX_AUDIO_BYTES or MAX_AUDIO seconds, or one that is not PCM WAV is a
    CotillaError. With `root`, the file must lie under that folder once symlinks are followed, and a
    relative path is taken from it.
    """
    p = Path(path).expanduser()
    if root is not None:
        base = root.expanduser().resolve()
        p = (base / p).resolve()
        if not p.is_relative_to(base):
            raise CotillaError(f"{path}: an audio file must come from {root}")
    try:
        size = p.stat().st_size
        if size > MAX_AUDIO_BYTES:
            raise CotillaError(f"{path} is over {MAX_AUDIO_BYTES // 2**20} MB")
        digest = hashlib.sha256(p.read_bytes()).hexdigest()
        with wave.open(str(p), "rb") as w:
            frames, rate, channels = w.getnframes(), w.getframerate(), w.getnchannels()
    except OSError:
        raise CotillaError(f"cannot read the audio file {path}") from None
    except (wave.Error, EOFError) as e:
        raise CotillaError(f"{path} is not a PCM WAV file: {e}") from None
    seconds = frames / rate if rate else 0
    if not 0 < seconds <= MAX_AUDIO:
        raise CotillaError(f"{path} has {seconds:.1f} s of audio; a call plays more than 0 and at most {MAX_AUDIO} s")
    return {
        "file": str(p),
        "seconds": round(seconds, 2),
        "rate": rate,
        "channels": channels,
        "print": f"{size}:{digest}",
    }


def skype_id(headers: dict[str, str]) -> str | None:
    """The account ("8:orgid:<oid>") of the skype token a Teams web request carries, if it carries one."""
    h = {k.lower(): v for k, v in headers.items()}
    auth = h.get("authentication", "")
    token = h.get("x-skypetoken") or (auth[len("skypetoken=") :] if auth.startswith("skypetoken=") else None)
    if not token or token.count(".") != 2:
        return None
    payload = token.split(".")[1]
    try:
        claims = json.loads(base64.urlsafe_b64decode(payload + "=" * (-len(payload) % 4)))
    except ValueError:
        return None
    sid = claims.get("skypeid") if isinstance(claims, dict) else None
    return f"8:{sid}" if isinstance(sid, str) and sid else None


def _teams_host(url: str) -> bool:
    host = urlsplit(url).hostname or ""
    return host in {"teams.microsoft.com", "teams.cloud.microsoft"} or host.endswith(".teams.microsoft.com")


@contextmanager
def browser(headless: bool) -> Generator["BrowserContext"]:
    """The signed-in browser profile of the current login, closed on the way out."""
    try:
        from playwright.sync_api import Error, sync_playwright  # noqa: PLC0415 - an optional dependency
    except ImportError as e:
        raise CotillaError("calls need Playwright: install cotilla with the extra, `cotilla[call]`") from e
    profile = config.browser_path()
    profile.mkdir(mode=0o700, parents=True, exist_ok=True)
    with sync_playwright() as pw:
        try:
            ctx = pw.chromium.launch_persistent_context(
                str(profile),
                channel=config.BROWSER,
                headless=headless,
                args=[
                    "--use-fake-ui-for-media-stream",
                    "--use-fake-device-for-media-stream",
                    "--autoplay-policy=no-user-gesture-required",
                ],
                permissions=["microphone"],
                no_viewport=not headless,
            )
        except Error as e:
            raise CotillaError(f"the browser {config.BROWSER!r} did not start: {e.message.splitlines()[0]}") from e
        try:
            yield ctx
        finally:
            with suppress(Error):
                ctx.close()


def _watch_account(ctx: "BrowserContext") -> dict[str, str]:
    """A dict that gets "me", the account of the first skype token a Teams request of `ctx` carries."""
    seen: dict[str, str] = {}

    def on_request(r: "Request") -> None:
        if "me" in seen or not _teams_host(r.url):
            return
        with suppress(Exception):  # a request that ends before its headers are read
            if me := skype_id(r.headers):
                seen["me"] = me

    ctx.on("request", on_request)
    return seen


def _wait(until: Callable[[], Any], page: "Page", seconds: float, step_ms: int = 500) -> Any:
    """Poll `until` while the page runs, at most `seconds`; its first true value, or None."""
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        if value := until():
            return value
        page.wait_for_timeout(step_ms)
    return None


def signed_in_as() -> str | None:
    """The account Teams web is signed in to in cotilla's browser profile, read headless; None when signed out."""
    with browser(headless=True) as ctx:
        seen = _watch_account(ctx)
        page = ctx.pages[0] if ctx.pages else ctx.new_page()
        page.goto(TEAMS, wait_until="domcontentloaded")
        return _wait(lambda: seen.get("me"), page, LOAD_WAIT)


def browser_login(expected: str | None) -> dict:
    """Open Teams web in cotilla's browser profile for the person to sign in, and keep the sign-in.

    The window closes once Teams shows whose account is signed in, or when the person closes it.
    The account is then read again without a window, because Teams can take a while to show it
    after the sign-in. It must be `expected`, the one of cotilla's own login, so a call never goes
    out as somebody else.
    """
    with browser(headless=False) as ctx:
        seen = _watch_account(ctx)
        page = ctx.pages[0] if ctx.pages else ctx.new_page()
        page.goto(TEAMS, wait_until="domcontentloaded")
        with suppress(Exception):  # the person closed the window
            _wait(lambda: seen.get("me"), page, LOGIN_WAIT, step_ms=1000)
    me = seen.get("me") or signed_in_as()
    if not me:
        raise CotillaError("Teams web is not signed in: run `cotilla call-login` again and sign in")
    if expected and me != expected:
        raise CotillaError(f"the browser signed in as {me}, but cotilla's login is {expected}: sign in as that account")
    return {"me": me, "profile": str(config.browser_path())}


def chat_url(chat: str) -> str:
    """The chat in the Teams web app itself; the /l/chat deep link stops at a page that offers the desktop app."""
    return f"https://teams.cloud.microsoft/_#/l/chat/{quote(chat, safe='')}/conversations"


HANG_UP = re.compile(r"^(hang up|end call|leave|cancel call)\b", re.IGNORECASE)
RINGING = re.compile(r"^(calling|ringing|connecting)\b", re.IGNORECASE)
TIMER = re.compile(r"^\d{1,2}:\d{2}(:\d{2})?$")


def _call_page(ctx: "BrowserContext") -> "Page | None":
    """The page that shows the hang-up button of a call, once the call window is up."""
    for p in ctx.pages:
        with suppress(Exception):  # a page that closes while it is read
            controls = p.get_by_role("button", name=HANG_UP)
            if any(controls.nth(i).is_visible() for i in range(controls.count())):
                return p
    return None


def _connected(page: "Page") -> bool:
    """Whether the call is answered: the call window shows its timer (such as 00:05) and no "Calling…".

    The timer shows 00:00 while the call still rings, so the timer alone is not an answer.
    """
    with suppress(Exception):
        return page.get_by_text(TIMER).count() > 0 and not page.get_by_text(RINGING).first.is_visible()
    return False


def _play(page: "Page", data: str) -> float:
    """Play the audio into every frame of `page` that took a microphone; the length played, in seconds."""
    played = 0.0
    for frame in page.frames:
        with suppress(Exception):
            if frame.evaluate("() => !!window.__cotillaUsed"):
                played = max(played, float(frame.evaluate("b64 => window.__cotillaPlay(b64)", data)))
    return played


def _hang_up(ctx: "BrowserContext") -> bool:
    for p in ctx.pages:
        with suppress(Exception):
            button = p.get_by_role("button", name=HANG_UP)
            if button.count():
                button.first.click(timeout=3000)
                return True
    return False


def ring(
    chat: str,
    title: str | None,
    expected: str,
    audio: str | None,
    ring_s: int,
    talk_s: int,
    headless: bool = True,
) -> dict:
    """Call the one-on-one `chat` as `expected`, and play `audio` once it is answered; what happened.

    Before the click it checks that the browser is signed in as `expected` and that the chat open
    in Teams web is titled `title` (a "1:1 with" title cannot be checked). The `phase` it returns
    is the last thing it saw: `call-window-not-seen`, `not-answered` or `answered`. `answered`
    means the call window showed its timer.
    """
    data = base64.b64encode(Path(audio).expanduser().read_bytes()).decode() if audio else None
    out: dict[str, Any] = {"phase": "failed-before-call", "clicked": False, "answered": False}
    with browser(headless=headless) as ctx:
        ctx.add_init_script(INIT_SCRIPT)
        seen = _watch_account(ctx)
        page = ctx.pages[0] if ctx.pages else ctx.new_page()
        for p in ctx.pages[1:]:
            p.close()
        page.goto(chat_url(chat), wait_until="domcontentloaded")
        me = _wait(lambda: seen.get("me"), page, LOAD_WAIT)
        if not me:
            raise CotillaError("Teams web did not show who is signed in: run `cotilla call-login`")
        if me != expected:
            raise CotillaError(f"the browser is signed in as {me}, not {expected}: run `cotilla call-login`")
        button = page.locator('[data-tid="default-chat-call-audio-button"]')
        try:
            button.click(trial=True, timeout=LOAD_WAIT * 1000)
        except Exception as e:
            raise CotillaError(f"Teams web shows no 'Audio call' button in {chat}; nothing was called") from e
        if title and not title.startswith("1:1 with"):
            heading = page.locator('[data-tid="chat-title"]')
            if not _wait(lambda: title in [t.strip() for t in heading.all_text_contents()], page, 30):
                raise CotillaError(f"Teams web opened a chat that is not titled {title!r}; nothing was called")
        button.click(timeout=15000)
        out |= {"phase": "clicked", "clicked": True}
        call_page = _wait(lambda: _call_page(ctx), page, UI_WAIT)
        if not call_page:
            out["phase"] = "call-window-not-seen"
            out["hungUp"] = _hang_up(ctx)
            return out
        started = time.monotonic()
        if _wait(lambda: _connected(call_page), call_page, ring_s):
            out |= {"phase": "answered", "answered": True, "rang": round(time.monotonic() - started, 1)}
            if data:
                out["played"] = round(_play(call_page, data), 2)
                call_page.wait_for_timeout(int((out["played"] + 1) * 1000))
            else:
                _wait(lambda: not _call_page(ctx), call_page, talk_s)
        else:
            out["phase"] = "not-answered"
        out["hungUp"] = _hang_up(ctx)
    return out
