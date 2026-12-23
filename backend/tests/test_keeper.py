"""A Running game's server starts again by itself, through a real supervisor, with the
stand-in MultiServer of test_hosting."""

import asyncio
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient
from game_flow import generated_game
from test_hosting import client, server, until

from apsui import keeper as keeper_module
from apsui.config import Settings
from apsui.keeper import Keeper

__all__ = ["client"]  # the fixture

BROKEN = "import sys; print('Failed to load', flush=True); sys.exit(1)"


def check(client: TestClient) -> bool:
    state = client.app.state  # type: ignore[attr-defined]
    return asyncio.run(state.keeper.check(state.sessionmaker, state.settings))


def crash(client: TestClient) -> None:
    client.post("/api/server/command", json={"text": "crash"})
    until(client, "crashed")


@pytest.fixture
def running(client: TestClient) -> TestClient:
    generated_game(client, "Knight")
    client.post("/api/game/start")
    until(client, "running")
    return client


def turn_off(client: TestClient) -> None:
    values = client.get("/api/settings").json()["values"]
    assert values["auto_resume"] is True  # on by default
    assert client.put("/api/settings", json=values | {"auto_resume": False}).status_code == 200


def test_a_crashed_server_starts_again(running: TestClient) -> None:
    assert check(running) is False  # nothing to do while it is up
    crash(running)
    assert server(running)["resume"] == "auto"
    assert check(running) is True
    until(running, "running")
    [entry] = running.get("/api/audit?action=auto_resume").json()["entries"]
    assert (entry["actor"], entry["ok"]) == ("automatic", True)
    assert entry["detail"] == {"server_was": "crashed", "try": 1}


def test_not_when_the_setting_is_off(running: TestClient) -> None:
    turn_off(running)
    crash(running)
    assert server(running)["resume"] == "manual"
    assert check(running) is False
    assert server(running)["state"] == "crashed"


def test_not_after_an_idle_stop(running: TestClient) -> None:
    running.post("/api/server/command", json={"text": "idle"})
    until(running, "idle")
    assert check(running) is False
    assert server(running)["state"] == "idle"


def test_not_after_stop(running: TestClient) -> None:
    running.post("/api/game/stop")
    assert check(running) is False
    assert server(running)["state"] == "stopped"


def test_a_server_that_keeps_crashing_is_left_down_until_start(
    running: TestClient, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(keeper_module, "DELAYS", (0.0, 0.0, 0.0))
    script = tmp_path / "archipelago" / "MultiServer.py"
    working = script.read_text()
    crash(running)
    script.write_text(BROKEN)
    for _ in range(3):
        assert check(running) is True
        until(running, "crashed")
    assert check(running) is False
    assert server(running)["resume"] == "gave-up"
    assert running.get("/api/game").json()["state"] == "running"

    script.write_text(working)
    assert running.post("/api/game/start").status_code == 200
    until(running, "running")
    crash(running)
    assert check(running) is True  # the admin's Start gave it its tries back


def test_later_tries_wait(running: TestClient) -> None:
    crash(running)
    assert check(running) is True
    until(running, "running")
    crash(running)
    assert check(running) is False  # 15 seconds first
    assert server(running)["resume"] == "auto"


def test_ten_minutes_up_clears_the_count(
    running: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    kept: Keeper = running.app.state.keeper  # type: ignore[attr-defined]
    kept.tries = 2
    check(running)
    assert kept.tries == 2
    monkeypatch.setattr(keeper_module, "HEALTHY_AFTER", 0.0)
    check(running)
    assert kept.tries == 0


def test_stop_pressed_while_it_was_starting_wins(
    running: TestClient, settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The server must not end up running for a game that has been stopped."""
    crash(running)
    from apsui import hosting

    real = hosting.prepare_worlds

    def stopped_meanwhile(*args: Any) -> None:
        real(*args)
        monkeypatch.setattr(hosting, "prepare_worlds", real)
        assert running.post("/api/game/stop").status_code == 200

    monkeypatch.setattr(hosting, "prepare_worlds", stopped_meanwhile)
    check(running)
    assert running.get("/api/game").json()["state"] == "generated"
    assert server(running)["state"] == "stopped"
