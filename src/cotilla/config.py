"""Where cotilla keeps its files, and the settings that come from the environment.

    COTILLA_TOKEN    MSAL token cache: the login (default ~/.config/cotilla/token.json)
    COTILLA_ALIASES  JSON map of short names to conversation ids (default ~/.config/cotilla/aliases.json)
    COTILLA_GROUPS   JSON map of group names to lists of chats, for broadcast (default ~/.config/cotilla/groups.json)
    COTILLA_TENANT   tenant id or domain to sign in to (default "organizations")

The short-lived skype token is cached under XDG_STATE_HOME. Other modules read these names as
`config.TOKEN` and so on, at call time, so that a test can point them somewhere else.
"""

import json
import os
import tempfile
from pathlib import Path

from cotilla.errors import CotillaError

CONFIG = Path(os.environ.get("XDG_CONFIG_HOME", Path.home() / ".config")) / "cotilla"
STATE = Path(os.environ.get("XDG_STATE_HOME", Path.home() / ".local" / "state")) / "cotilla"
TOKEN = Path(os.environ.get("COTILLA_TOKEN", CONFIG / "token.json")).expanduser()
ALIASES = Path(os.environ.get("COTILLA_ALIASES", CONFIG / "aliases.json")).expanduser()
GROUPS = Path(os.environ.get("COTILLA_GROUPS", CONFIG / "groups.json")).expanduser()
TENANT = os.environ.get("COTILLA_TENANT", "organizations")
SKYPE = STATE / "skype.json"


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


def load_aliases() -> dict:
    return json.loads(ALIASES.read_text()) if ALIASES.exists() else {}


def load_groups(path: Path | None = None) -> dict[str, list[str]]:
    """{group: [chat reference, ...]}; a reference is an id, an alias or a title, as for --chat."""
    path = path or GROUPS
    if not path.exists():
        return {}
    data = json.loads(path.read_text())
    if not isinstance(data, dict) or not all(isinstance(v, list) for v in data.values()):
        raise CotillaError(f"{path}: expected an object of group name -> list of chats")
    return data
