"""Nothing stays "checking" or Generating for ever: a job that can't be queued settles at
once, and one lost while the web service was down settles when it starts again."""

import shutil
import sqlite3
from collections.abc import Iterator
from typing import Any

import pytest
from apsui_worker.protocol import State
from apworld_files import make_apworld
from fastapi.testclient import TestClient
from game_flow import accept_yaml, finish_with_zip
from sqlalchemy import event, update
from worker_sim import worker_finishes

from apsui.config import Settings
from apsui.jobs import JobQueue
from apsui.main import create_app
from apsui.models import Game

YAML = {"file": ("a.yaml", b"name: Knight\ngame: APQuest\nAPQuest: {}\n")}


@pytest.fixture
def client(settings: Settings) -> Iterator[TestClient]:
    settings.job_poll_interval = 3600  # tests collect by hand
    with TestClient(create_app(settings)) as c:
        yield c


def queue(client: TestClient) -> JobQueue:
    jobs: JobQueue = client.app.state.jobs  # type: ignore[attr-defined]
    return jobs


def break_the_queue(client: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:
    def full(*_args: object, **_kwargs: object) -> None:
        raise OSError(28, "No space left on device")

    monkeypatch.setattr("apsui.jobs.write_json_atomic", full)


def lose_the_queue(client: TestClient) -> None:
    dirs = queue(client).dirs
    for job_id in dirs.ids(State.QUEUE):
        shutil.rmtree(dirs.path(State.QUEUE, job_id))


def first(client: TestClient, path: str) -> dict[str, Any]:
    found: dict[str, Any] = client.get(path).json()[0]
    return found


def test_an_upload_whose_check_cannot_start_does_not_block_locking(
    client: TestClient, settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    accept_yaml(client, "Hornet")
    with monkeypatch.context() as patch:
        break_the_queue(client, patch)
        response = client.post("/api/uploads/yaml", files=YAML)
        assert (response.status_code, response.json()["detail"]["code"]) == (503, "submit-failed")
    upload = first(client, "/api/uploads")
    assert (upload["status"], upload["error_code"]) == ("rejected", "submit-failed")
    assert not list(settings.uploads_dir.glob("*.yaml"))
    assert client.post("/api/game/lock").status_code == 200


def test_an_apworld_whose_test_cannot_start_can_be_uploaded_again(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    files = {"file": ("sample_game.apworld", make_apworld())}
    with monkeypatch.context() as patch:
        break_the_queue(client, patch)
        assert client.post("/api/apworlds", files=files).status_code == 503
    assert first(client, "/api/apworlds")["error_code"] == "submit-failed"
    assert client.post("/api/apworlds", files=files).status_code == 202


def test_a_failure_while_storing_the_result_rejects_the_upload(
    client: TestClient, settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    def broken(*_args: object, **_kwargs: object) -> None:
        raise OSError("disk trouble")

    monkeypatch.setattr("apsui.uploads.lock", broken)
    accept_yaml(client, "Knight")
    upload = first(client, "/api/uploads")
    assert (upload["status"], upload["error_code"], upload["slots"]) == (
        "rejected",
        "store-failed",
        [],
    )
    assert not list(settings.game_dir.glob("yamls/*"))


def test_a_restart_settles_checks_whose_job_is_gone(client: TestClient, settings: Settings) -> None:
    client.post("/api/uploads/yaml", files=YAML)
    client.post("/api/apworlds", files={"file": ("sample_game.apworld", make_apworld())})
    lose_the_queue(client)
    with TestClient(create_app(settings)) as again:
        for path in ("/api/uploads", "/api/apworlds"):
            found = first(again, path)
            assert (found["status"], found["error_code"]) == ("rejected", "interrupted"), path
        assert again.post("/api/game/lock").status_code == 200


def test_a_restart_settles_a_generation_whose_job_is_gone(
    client: TestClient, settings: Settings
) -> None:
    accept_yaml(client, "Knight")
    client.post("/api/game/lock")
    client.post("/api/game/generate")
    lose_the_queue(client)
    with TestClient(create_app(settings)) as again:
        assert again.get("/api/game").json()["state"] == "locked"
        run = first(again, "/api/game/generations")
        assert (run["status"], run["error_code"]) == ("failed", "interrupted")


def test_a_restart_leaves_jobs_still_on_their_way_alone(
    client: TestClient, settings: Settings
) -> None:
    accept_yaml(client, "Knight")
    client.post("/api/game/lock")
    client.post("/api/game/generate")
    with TestClient(create_app(settings)) as again:
        assert again.get("/api/game").json()["state"] == "generating"
        finish_with_zip(again, ["Knight"])
        assert again.get("/api/game").json()["state"] == "generated"


def test_a_job_that_finishes_at_once_finds_its_upload(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The worker can be done before submit() returns."""
    doc = {"index": 0, "empty": False, "name": "Knight", "name_raw": "Knight", "games": ["APQuest"]}
    real = JobQueue.submit

    def submit(self: JobQueue, *args: Any, **kwargs: Any) -> Any:
        job = real(self, *args, **kwargs)
        worker_finishes(client, {"validate-yaml": {"error": None, "documents": [doc]}})
        return job

    monkeypatch.setattr(JobQueue, "submit", submit)
    client.post("/api/uploads/yaml", files=YAML)
    assert first(client, "/api/uploads")["status"] == "accepted"


# ---- The database itself failing: a flush error leaves the session unusable until rollback


def fail_on_job_insert(engine: Any) -> Any:
    """Make storing a new job fail as a locked or full database does."""

    def refuse(_c: Any, _cur: Any, statement: str, *_rest: Any) -> None:
        if statement.startswith("INSERT INTO jobs"):
            raise sqlite3.OperationalError("database is locked")

    event.listen(engine, "before_cursor_execute", refuse)
    return refuse


@pytest.fixture
def no_new_jobs(client: TestClient) -> Iterator[None]:
    engine = client.app.state.engine  # type: ignore[attr-defined]
    refuse = fail_on_job_insert(engine)
    yield
    event.remove(engine, "before_cursor_execute", refuse)


@pytest.mark.usefixtures("no_new_jobs")
def test_a_database_error_settles_an_upload_and_an_apworld_too(client: TestClient) -> None:
    assert client.post("/api/uploads/yaml", files=YAML).status_code == 503
    files = {"file": ("sample_game.apworld", make_apworld())}
    assert client.post("/api/apworlds", files=files).status_code == 503
    for path in ("/api/uploads", "/api/apworlds"):
        found = first(client, path)
        assert (found["status"], found["error_code"]) == ("rejected", "submit-failed"), path


def test_a_database_error_returns_the_game_to_locked(client: TestClient) -> None:
    accept_yaml(client, "Knight")
    client.post("/api/game/lock")
    engine = client.app.state.engine  # type: ignore[attr-defined]
    refuse = fail_on_job_insert(engine)
    assert client.post("/api/game/generate").status_code == 503
    event.remove(engine, "before_cursor_execute", refuse)
    assert client.get("/api/game").json()["state"] == "locked"
    assert client.post("/api/game/generate").status_code == 202


def test_a_result_that_cannot_be_recorded_is_tried_again(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    client.post("/api/uploads/yaml", files=YAML)
    jobs = queue(client)
    real, calls = jobs.on_finished["validate-yaml"], []

    def flaky(*args: Any, **kwargs: Any) -> None:
        calls.append(1)
        if len(calls) < 3:
            raise sqlite3.OperationalError("database is locked")
        real(*args, **kwargs)

    jobs.on_finished["validate-yaml"] = flaky
    doc = {"index": 0, "empty": False, "name": "Knight", "name_raw": "Knight", "games": ["APQuest"]}
    worker_finishes(client, {"validate-yaml": {"error": None, "documents": [doc]}})
    assert first(client, "/api/uploads")["status"] == "pending"
    for _ in range(2):
        with client.app.state.sessionmaker() as session:  # type: ignore[attr-defined]
            jobs.collect(session)
    assert first(client, "/api/uploads")["status"] == "accepted"
    assert jobs.live_ids() == set()


@pytest.mark.parametrize(("made", "state"), [(True, "generated"), (False, "locked")])
def test_a_generating_game_without_a_run_is_settled_at_start(
    client: TestClient, settings: Settings, made: bool, state: str
) -> None:
    """Alpha 1 recorded a finished run and the game's state one after the other."""
    accept_yaml(client, "Knight")
    client.post("/api/game/lock")
    client.post("/api/game/generate")
    finish_with_zip(client, ["Knight"])
    if not made:
        shutil.rmtree(settings.game_dir / "output")
    with client.app.state.sessionmaker() as session:  # type: ignore[attr-defined]
        session.execute(update(Game).values(state="generating"))
        session.commit()
    with TestClient(create_app(settings)) as again:
        assert again.get("/api/game").json()["state"] == state
