"""Nothing stays "checking" or Generating for ever: a job that can't be queued settles at
once, and one lost while the web service was down settles when it starts again."""

import shutil
from collections.abc import Iterator
from typing import Any

import pytest
from apsui_worker.protocol import State
from apworld_files import make_apworld
from fastapi.testclient import TestClient
from game_flow import accept_yaml, finish_with_zip
from worker_sim import worker_finishes

from apsui.config import Settings
from apsui.jobs import JobQueue
from apsui.main import create_app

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
