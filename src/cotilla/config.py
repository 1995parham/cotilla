"""Where cotilla keeps its files, and the settings that come from the environment.

    COTILLA_PROFILE  name of one account's login and caches, for running several (default: none)
    COTILLA_TOKEN    MSAL token cache: the login (default ~/.config/cotilla/token.json, or
                     token-<profile>.json with a profile)
    COTILLA_KEYCHAIN 1 keeps the MSAL token cache and the skype token in the macOS Keychain (service
                     "cotilla", accounts `keychain_account()` and `keychain_account("skype")`) instead of
                     in files; the path of COTILLA_TOKEN then only names the login (default: off)
    COTILLA_ALIASES  JSON map of short names to conversation ids (default ~/.config/cotilla/aliases.json)
    COTILLA_GROUPS   JSON map of group names to lists of chats, for broadcast (default ~/.config/cotilla/groups.json)
    COTILLA_TENANT   tenant id or domain to sign in to (default "organizations")
    COTILLA_READONLY  1 serves only the MCP tools that read (default: all tools)
    COTILLA_UPLOAD_DIR  the folder the MCP server may send images, files and call audio from
                     (default: none, so no images or files over MCP, and call audio from anywhere);
                     the command line takes them from anywhere
    COTILLA_WORKERS  how many chats a command that reads many (search, mentions, catchup, calls)
                     reads at once (default 8; 1 reads them one at a time)
    COTILLA_BROWSER  the browser `call` drives: a Playwright channel such as chrome, msedge or
                     chromium (default chrome, the installed Google Chrome)
    COTILLA_EXPERIMENTAL  1 turns on the chat-service routes nobody has checked against a live
                     account yet: getting one message by its id, the activity feed,
                     and reading up to a message or marking a chat unread (default: off)

The short-lived skype token is cached under XDG_STATE_HOME, in a file of its own per login (see
`skype_path`), so two servers signed in to different accounts never overwrite each other's. The
names of the people whose messages cotilla read are kept beside it, also per login (`names_path`),
to name a one-on-one after the other person when the user wrote its last message. Other
modules read these names as `config.TOKEN` and so on, at call time, so that a test can point them
somewhere else.
"""

import contextlib
import hashlib
import json
import os
import re
import tempfile
import threading
from pathlib import Path

from cotilla.errors import CotillaError

CONFIG = Path(os.environ.get("XDG_CONFIG_HOME", Path.home() / ".config")) / "cotilla"
STATE = Path(os.environ.get("XDG_STATE_HOME", Path.home() / ".local" / "state")) / "cotilla"
PROFILE = re.sub(r"[^A-Za-z0-9_.-]", "-", os.environ.get("COTILLA_PROFILE", ""))
TOKEN = Path(
    os.environ.get("COTILLA_TOKEN", CONFIG / (f"token-{PROFILE}.json" if PROFILE else "token.json"))
).expanduser()
ALIASES = Path(os.environ.get("COTILLA_ALIASES", CONFIG / "aliases.json")).expanduser()
GROUPS = Path(os.environ.get("COTILLA_GROUPS", CONFIG / "groups.json")).expanduser()
TENANT = os.environ.get("COTILLA_TENANT", "organizations")
READONLY = os.environ.get("COTILLA_READONLY", "").strip().lower() in {"1", "true", "yes"}
EXPERIMENTAL = os.environ.get("COTILLA_EXPERIMENTAL", "").strip().lower() in {"1", "true", "yes"}
KEYCHAIN = os.environ.get("COTILLA_KEYCHAIN", "").strip().lower() in {"1", "true", "yes"}
KEYCHAIN_SERVICE = "cotilla"
DEFAULT_WORKERS = 8


def workers_from(value: str | None) -> int:
    """The number of chats read at once from COTILLA_WORKERS: at least 1, DEFAULT_WORKERS when unset or not a number."""
    try:
        return max(1, int((value or "").strip() or DEFAULT_WORKERS))
    except ValueError:
        return DEFAULT_WORKERS


WORKERS = workers_from(os.environ.get("COTILLA_WORKERS"))
BROWSER = os.environ.get("COTILLA_BROWSER", "").strip() or "chrome"
UPLOAD_DIR = Path(os.environ["COTILLA_UPLOAD_DIR"]).expanduser() if os.environ.get("COTILLA_UPLOAD_DIR") else None


def login_name(token: Path, profile: str = "") -> str:
    """The name of one login's state files: the profile, or a hash of the token cache's path."""
    return profile or hashlib.sha256(str(token.absolute()).encode()).hexdigest()[:8]


def skype_path(token: Path, profile: str = "") -> Path:
    """The skype token cache of one login."""
    return STATE / f"skype-{login_name(token, profile)}.json"


def keychain_account(kind: str = "token") -> str:
    """The Keychain account of the current login's token cache, or of its `skype` token, read at call time."""
    return f"{kind}-{login_name(TOKEN, PROFILE)}"


def browser_path() -> Path:
    """The browser profile of the current login, which keeps the Teams web sign-in that `call` uses."""
    return STATE / f"browser-{login_name(TOKEN, PROFILE)}"


def names_path() -> Path:
    """The name cache of the current login ({MRI: display name}), read from STATE, TOKEN and PROFILE at call time."""
    return STATE / f"names-{login_name(TOKEN, PROFILE)}.json"


SKYPE = skype_path(TOKEN, PROFILE)
# the one skype cache every login shared before there was one per login; logout removes it
LEGACY_SKYPE = STATE / "skype.json"


def write_private(path: Path, text: str) -> None:
    """Replace `path` with `text` atomically, readable by the owner only.

    The folder is created 0700 and the file never exists with a wider mode: the text goes to a
    0600 temporary file in the same folder, is flushed to disk, then renamed onto the target. A
    reader sees the old file or the new one, never a half-written one.
    """
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    fd, name = tempfile.mkstemp(dir=path.parent, prefix=f".{path.name}.", suffix=".tmp")
    tmp = Path(name)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            f.write(text)
            f.flush()
            os.fsync(f.fileno())
        tmp.replace(path)
    except BaseException:
        tmp.unlink(missing_ok=True)
        raise


def require_experimental(what: str) -> None:
    """Refuse `what`, a feature on a route nobody has checked live, unless COTILLA_EXPERIMENTAL is set."""
    if not EXPERIMENTAL:
        raise CotillaError(f"{what} is experimental: set COTILLA_EXPERIMENTAL=1 to use it")


def read_object(path: Path) -> dict:
    """The JSON object a file the user edits holds; {} when there is none, a CotillaError when it is damaged.

    Read as empty, a damaged aliases file would be saved over by the next `alias --set`.
    """
    if not path.exists():
        return {}
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as e:
        raise CotillaError(f"cannot read {path}: {e}; repair it or move it aside") from None
    if not isinstance(data, dict):
        raise CotillaError(f"{path}: expected a JSON object")
    return data


def load_aliases() -> dict:
    return read_object(ALIASES)


def load_groups(path: Path | None = None) -> dict[str, list[str]]:
    """{group: [chat reference, ...]}; a reference is an id, an alias or a title, as for --chat."""
    path = path or GROUPS
    data = read_object(path)
    if not all(isinstance(v, list) for v in data.values()):
        raise CotillaError(f"{path}: expected an object of group name -> list of chats")
    return data


_NAMES_LOCK = threading.Lock()  # the threads of one MCP server take turns to update the name cache


def load_names() -> dict[str, str]:
    """{MRI: display name} of the people cotilla has seen write; {} when the cache is missing or unreadable."""
    try:
        data = json.loads(names_path().read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    if not isinstance(data, dict):
        return {}
    return {k: v for k, v in data.items() if isinstance(k, str) and isinstance(v, str) and k and v}


def remember_names(seen: dict[str, str]) -> None:
    """Add `seen` ({MRI: display name}) to the name cache, a newer name over an older one.

    The file is written (0600, atomically) only when it would change. It is a cache: a cache that
    cannot be read is started again, and one that cannot be written is left as it was.
    """
    seen = {k: v for k, v in seen.items() if k and v}
    with _NAMES_LOCK:
        names = load_names()
        if all(names.get(k) == v for k, v in seen.items()):
            return
        with contextlib.suppress(OSError):
            write_private(names_path(), json.dumps(names | seen, ensure_ascii=False, indent=1, sort_keys=True) + "\n")
