"""The one error type cotilla raises for a person to read, and the guard that turns network failures into it."""

from collections.abc import Generator
from contextlib import contextmanager
from urllib.parse import urlsplit

import requests


class CotillaError(Exception):
    """A failure to show the person: the CLI prints it, the MCP server returns it."""


@contextmanager
def network(method: str, url: str) -> Generator[None]:
    """Raise a request that never got an answer (no route, a timeout, TLS) as a CotillaError.

    The message names the method, the host and the kind of failure, never the full URL or a body,
    so a token in a query string or a response cannot leak into it.
    """
    try:
        yield
    except requests.RequestException as e:
        raise CotillaError(f"{method} {urlsplit(url).netloc}: {e.__class__.__name__}") from e
