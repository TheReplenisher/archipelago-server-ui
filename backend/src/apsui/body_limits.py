"""How large a request body each API route takes, checked on its headers before any of it is
read.

FastAPI reads and parses the body before it runs a route's dependencies, the admin login
included, and Starlette spools uploads to disk. Without this, anyone who can reach the
page could fill the web service's memory or disk, logged in or not.
"""

from __future__ import annotations

from collections.abc import Mapping

from apsui.apworld_inspect import MAX_APWORLD_BYTES
from apsui.backups import MAX_CHUNK

MB = 1024 * 1024
DEFAULT = MB
"""Enough for a YAML (512 KB at most) and any JSON the page sends."""
LARGER = {
    "/api/apworlds": MAX_APWORLD_BYTES + MB,
    "/api/player/apworld": MAX_APWORLD_BYTES + MB,
}
BACKUP_PIECES = "/api/backups/incoming/"
"""An uploaded backup comes in pieces of up to MAX_CHUNK."""


def refusal(path: str, headers: Mapping[str, str]) -> tuple[int, str, str] | None:
    """(status, code, message) for a request whose body won't be read, or None."""
    if "transfer-encoding" in headers:  # of no known size, whatever else it says
        return 411, "length-required", "Send the size of the upload with it"
    length = headers.get("content-length")
    if length is None:
        return None  # no body
    limit = LARGER.get(path, DEFAULT)
    if path.startswith(BACKUP_PIECES):
        limit = MAX_CHUNK + MB
    if not length.isdigit() or int(length) > limit:
        return 413, "too-large", "That upload is too large"
    return None
