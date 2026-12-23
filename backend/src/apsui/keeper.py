"""Keeps a Running game hosted: starts MultiServer again after a crash, or after a restart of
the host or the server service, unless the admin turned that off (*Start again by itself*).

Only while the game is Running: Stop and ARCHIVE take it out of that state. A server that
stopped itself after its idle time stays down, since the admin asked for that.

One that keeps crashing isn't started for ever: after the first, the tries wait longer, and
after MAX_TRIES it stays down until the admin presses Start. Ten minutes up clears the count.
"""

from __future__ import annotations

import logging
import time
from datetime import UTC, datetime
from typing import Any, Literal

from apsui_server.protocol import ControlError
from sqlalchemy.orm import Session, sessionmaker

from apsui import audit, host_settings, hosting
from apsui.config import Settings
from apsui.lifecycle import GameState, current_game
from apsui.server_control import request

log = logging.getLogger(__name__)

DOWN = ("stopped", "crashed")
"""Server states to start again from. Not `idle`: see above."""
DELAYS = (0.0, 15.0, 60.0)
"""Seconds to wait before each try."""
MAX_TRIES = len(DELAYS)
HEALTHY_AFTER = 600.0

Resume = Literal["auto", "manual", "gave-up"]


class Keeper:
    def __init__(self) -> None:
        self.tries = 0
        self._down_since: float | None = None

    def reset(self) -> None:
        """The admin started the server, or it has been up for a while."""
        self.tries, self._down_since = 0, None

    def resume(self, enabled: bool) -> Resume:
        """What happens to a server that is down, for the Admin page."""
        if not enabled:
            return "manual"
        return "gave-up" if self.tries >= MAX_TRIES else "auto"

    async def check(self, sessions: sessionmaker[Session], settings: Settings) -> bool:
        """Start the server again if it should be up and isn't. True if it was started."""
        with sessions() as session:
            if current_game(session).state != GameState.RUNNING:
                self.reset()
                return False
        try:
            status = await request(settings.control_socket, {"op": "status"})
        except ControlError:  # the server service is starting, or down itself
            return False
        if status.get("state") not in DOWN:
            self._down_since = None
            if status.get("state") == "running" and _age(status) > HEALTHY_AFTER:
                self.tries = 0
            return False

        now = time.monotonic()
        if self._down_since is None:
            self._down_since = now
        with sessions() as session:
            enabled = host_settings.load(session, settings).auto_resume
            if self.resume(enabled) != "auto" or now - self._down_since < DELAYS[self.tries]:
                return False
            # Read again: Stop may have been pressed while the status was asked for.
            if current_game(session).state != GameState.RUNNING:
                return False
            return await self._start(session, settings, str(status.get("state")))

    async def _start(self, session: Session, settings: Settings, found: str) -> bool:
        self.tries += 1
        self._down_since = None
        detail: dict[str, Any] = {"server_was": found, "try": self.tries}
        try:
            await hosting.start(session, settings)
        except hosting.HostingError as exc:
            log.warning("Couldn't start the server again: %s", exc.message)
            code, detail["error"] = exc.status, exc.message
        else:
            log.warning("The server was %s: started it again (try %s)", found, self.tries)
            code = 200
        audit.record(session, actor="automatic", action="auto_resume", status=code, detail=detail)
        return code == 200


def _age(status: dict[str, Any]) -> float:
    try:
        started = datetime.fromisoformat(str(status.get("started_at")))
    except ValueError:
        return 0.0
    return (datetime.now(UTC) - started).total_seconds()
