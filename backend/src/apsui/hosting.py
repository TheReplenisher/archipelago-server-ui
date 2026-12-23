"""Start / Stop / Save for the live server (DESIGN.md §3 and §5, #24). The server service's
supervisor runs MultiServer; the web service asks it over the control socket and moves
the game between Generated and Running."""

from __future__ import annotations

import shutil
from typing import Any

from apsui_server.protocol import ControlError
from sqlalchemy.orm import Session

from apsui import host_settings
from apsui.apworlds import label, library_path
from apsui.config import Settings
from apsui.lifecycle import Action, GameState, TransitionError, apply, current_game
from apsui.models import Game
from apsui.server_control import STOP_TIMEOUT, TIMEOUT, request
from apsui.worlds import locks


class HostingError(Exception):
    def __init__(self, code: str, message: str, status: int = 409) -> None:
        super().__init__(message)
        self.code, self.message, self.status = code, message, status


def prepare_worlds(session: Session, settings: Settings, game: Game) -> None:
    """Put exactly the game's locked custom apworlds where the server's MultiServer loads
    custom worlds from (its XDG_DATA_HOME is game/ap). Nothing else from the library
    reaches the server service."""
    worlds = settings.game_dir / "ap" / "Archipelago" / "worlds"
    shutil.rmtree(worlds, ignore_errors=True)
    worlds.mkdir(parents=True)
    for lock in locks(session, game.id):
        if lock.apworld is None:
            continue
        source = library_path(settings, lock.apworld)
        try:
            shutil.copyfile(source, worlds / f"{lock.apworld.module}.apworld")
        except FileNotFoundError as exc:
            message = f"{label(lock.apworld)} is missing from the apworld library"
            raise HostingError("apworld-missing", message) from exc


async def _ask(
    settings: Settings, op: str, seconds: float = TIMEOUT, **fields: Any
) -> dict[str, Any]:
    try:
        response = await request(settings.control_socket, {"op": op, **fields}, seconds)
    except ControlError as exc:
        raise HostingError("server-unreachable", "The server service isn't answering", 503) from exc
    if not response.get("ok"):
        code = str(response.get("error", "server-error"))
        raise HostingError(code, str(response.get("message", "The server refused")))
    return response


RESUMABLE = ("stopped", "idle", "crashed")
"""Server states in which a Running game's MultiServer isn't up, so Start resumes it."""


async def start(session: Session, settings: Settings) -> Game:
    """Start the server on the generated game (Generated → Running). While the game is
    Running but MultiServer has stopped itself (idle) or crashed, Start resumes it from
    the save without leaving Running (#97)."""
    game = current_game(session)
    if game.state == GameState.RUNNING:
        status = await _ask(settings, "status")
        if status.get("state") not in RESUMABLE:
            raise HostingError("already-running", "The server is already running")
    elif game.state != GameState.GENERATED:
        raise HostingError("not-generated", "Generate the game before starting the server")
    prepare_worlds(session, settings, game)
    # MultiServer reads its defaults from host.yaml in its user folder (#25).
    user_dir = settings.game_dir / "ap" / "Archipelago"
    host_settings.write_host_yaml(host_settings.load(session, settings), user_dir)
    # The supervisor refuses a second start while one MultiServer is alive (#94).
    await _ask(settings, "start")
    if game.state == GameState.RUNNING:
        session.refresh(game)
        if game.state != GameState.RUNNING:  # stopped or archived while this was starting it
            await _ask(settings, "stop", STOP_TIMEOUT)
            raise HostingError("not-running", "The game was stopped meanwhile")
        return game
    try:
        return apply(session, game, Action.START)
    except TransitionError as exc:  # someone else moved the game meanwhile
        await _ask(settings, "stop", STOP_TIMEOUT)
        raise HostingError(exc.code, str(exc)) from exc


async def stop(session: Session, settings: Settings) -> Game:
    """Save and shut down; the game stays resumable (back to Generated)."""
    game = current_game(session)
    if game.state != GameState.RUNNING:
        raise HostingError("not-running", "The server isn't running")
    await _ask(settings, "stop", STOP_TIMEOUT)
    try:
        return apply(session, game, Action.STOP)
    except TransitionError as exc:
        raise HostingError(exc.code, str(exc)) from exc


async def save(session: Session, settings: Settings) -> dict[str, Any]:
    if current_game(session).state != GameState.RUNNING:
        raise HostingError("not-running", "The server isn't running")
    return await _ask(settings, "save")


async def command(session: Session, settings: Settings, text: str) -> dict[str, Any]:
    """One line for MultiServer's console; the supervisor checks it is a single line."""
    if current_game(session).state != GameState.RUNNING:
        raise HostingError("not-running", "The server isn't running")
    return await _ask(settings, "command", text=text)
