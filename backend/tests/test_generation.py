"""Manual generation (#18). The worker's generate job needs Archipelago, so its results
are written straight into done/; the real job runs in docker/compose-test.sh."""

from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from apsui_worker.protocol import CANCEL_FILE, JobError, State
from apworld_files import make_apworld
from fastapi.testclient import TestClient
from game_flow import accept_yaml, finish_with_zip, output_zip
from sqlalchemy.orm import Session
from worker_sim import worker_finishes

from apsui.config import Settings
from apsui.jobs import JobQueue
from apsui.main import create_app


@pytest.fixture
def client(settings: Settings) -> Iterator[TestClient]:
    settings.job_poll_interval = 3600  # tests collect by hand
    with TestClient(create_app(settings)) as c:
        yield c


def game(client: TestClient) -> dict[str, Any]:
    result: dict[str, Any] = client.get("/api/game").json()
    return result


def test_generation_runs_from_locked_and_stores_the_output(
    client: TestClient, settings: Settings
) -> None:
    first, second = accept_yaml(client, "Knight"), accept_yaml(client, "Hornet")
    assert client.post("/api/game/lock").status_code == 200
    assert "generate" in game(client)["actions"]

    response = client.post("/api/game/generate")
    assert response.status_code == 202, response.text
    assert response.json()["status"] == "running"
    assert game(client)["state"] == "generating"

    [spec] = finish_with_zip(client, ["Knight", "Hornet"])
    assert spec["type"] == "generate"
    assert spec["inputs"] == [f"{first}.yaml", f"{second}.yaml"]
    assert game(client)["state"] == "generated"
    assert game(client)["actions"] == ["discard-output", "start"]
    [entry] = client.get("/api/game/generations").json()
    assert (entry["status"], entry["seed_name"], entry["players"]) == (
        "ok",
        "12345",
        ["Knight", "Hornet"],
    )
    assert (settings.game_dir / "output" / "AP_12345.zip").read_bytes() == output_zip()


def test_locked_custom_apworlds_are_given_to_generation(client: TestClient) -> None:
    response = client.post("/api/apworlds", files={"file": ("sample_game.apworld", make_apworld())})
    apworld_id = response.json()["id"]
    loaded = {"archipelago_version": "0.6.8", "loaded": True, "games": ["Sample Game"]}
    worker_finishes(
        client, {"test-apworld": loaded | {"replaces_builtin": None, "error": None, "detail": None}}
    )
    client.post(f"/api/apworlds/{apworld_id}/approve")
    accept_yaml(client, "Knight", game="Sample Game", apworld_ids=[apworld_id])
    client.post("/api/game/lock")
    client.post("/api/game/generate")
    [spec] = finish_with_zip(client, ["Knight"])
    assert "sample_game.apworld" in spec["inputs"]


def test_a_failure_returns_to_locked_and_names_the_culprit(client: TestClient) -> None:
    accept_yaml(client, "Knight")
    hornet = accept_yaml(client, "Hornet")
    client.post("/api/game/lock")
    client.post("/api/game/generate")
    traceback = f"Traceback ...\nValueError: File {hornet}.yaml is invalid. Please fix your yaml."
    worker_finishes(
        client, {}, error=JobError("exception", "ValueError: Encountered 1 error(s)", traceback)
    )

    assert game(client)["state"] == "locked"
    [entry] = client.get("/api/game/generations").json()
    assert (entry["status"], entry["error_code"]) == ("failed", "exception")
    assert entry["culprits"] == [
        {"upload_id": hornet, "filename": "hornet.yaml", "slots": ["Hornet"]}
    ]
    assert entry["traceback"].startswith("Traceback")


def test_a_slot_name_in_the_error_also_names_the_culprit(client: TestClient) -> None:
    knight = accept_yaml(client, "Knight")
    accept_yaml(client, "Hornet")
    client.post("/api/game/lock")
    client.post("/api/game/generate")
    worker_finishes(
        client,
        {},
        error=JobError("exception", "Exception: Knight's world could not be filled", None),
    )
    [entry] = client.get("/api/game/generations").json()
    assert [c["upload_id"] for c in entry["culprits"]] == [knight]


def test_output_that_is_missing_or_not_a_zip_fails(client: TestClient) -> None:
    accept_yaml(client, "Knight")
    client.post("/api/game/lock")
    client.post("/api/game/generate")
    finish_with_zip(client, ["Knight"], data=b"not a zip")
    assert game(client)["state"] == "locked"
    assert client.get("/api/game/generations").json()[0]["error_code"] == "no-output"


@pytest.mark.parametrize(
    ("seed_name", "code"),
    [('1"\r\nX-Injected: 1', "bad-output"), ("99999", "no-output")],
    ids=["unsafe-seed", "zip-of-another-seed"],
)
def test_output_must_be_named_after_a_plain_seed(
    client: TestClient, seed_name: str, code: str
) -> None:
    """The seed names downloads (patches, spoiler), and the job's result is untrusted."""
    accept_yaml(client, "Knight")
    client.post("/api/game/lock")
    client.post("/api/game/generate")
    finish_with_zip(client, ["Knight"], seed_name=seed_name)
    assert game(client)["state"] == "locked"
    assert client.get("/api/game/generations").json()[0]["error_code"] == code


def test_generate_needs_locked_uploads_and_a_slot(client: TestClient) -> None:
    response = client.post("/api/game/generate")
    assert (response.status_code, response.json()["detail"]["code"]) == (409, "not-locked")
    client.post("/api/game/lock")
    response = client.post("/api/game/generate")
    assert (response.status_code, response.json()["detail"]["code"]) == (409, "no-slots")


def test_discarding_the_output_returns_to_locked(client: TestClient, settings: Settings) -> None:
    accept_yaml(client, "Knight")
    client.post("/api/game/lock")
    client.post("/api/game/generate")
    finish_with_zip(client, ["Knight"])
    response = client.post("/api/game/discard-output")
    assert (response.status_code, response.json()["state"]) == (200, "locked")
    assert not Path(settings.game_dir / "output").exists()


def test_a_job_that_cant_be_submitted_is_a_coded_503(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    accept_yaml(client, "Knight")
    client.post("/api/game/lock")

    def full(*_args: Any, **_kwargs: Any) -> None:
        raise OSError(28, "No space left on device")

    monkeypatch.setattr(client.app.state.jobs, "submit", full)  # type: ignore[attr-defined]
    response = client.post("/api/game/generate")
    assert response.status_code == 503
    assert response.json()["detail"] == {
        "code": "submit-failed",
        "message": "Generation couldn't be started",
    }
    assert game(client)["state"] == "locked"
    [entry] = client.get("/api/game/generations").json()
    assert (entry["status"], entry["error_code"]) == ("failed", "submit-failed")


def generating(client: TestClient) -> None:
    accept_yaml(client, "Knight")
    client.post("/api/game/lock")
    client.post("/api/game/generate")


def test_a_queued_generation_is_cancelled_at_once(client: TestClient) -> None:
    generating(client)
    response = client.post("/api/game/generate/cancel")
    assert (response.status_code, response.json()["error_code"]) == (200, "cancelled")
    assert game(client)["state"] == "locked"
    jobs: JobQueue = client.app.state.jobs  # type: ignore[attr-defined]
    assert jobs.live_ids() == set()
    assert client.post("/api/game/generate").status_code == 202  # and can start again


def test_a_running_generation_is_cancelled_by_the_worker(client: TestClient) -> None:
    generating(client)
    dirs = client.app.state.jobs.dirs  # type: ignore[attr-defined]
    [job_id] = dirs.ids(State.QUEUE)
    dirs.path(State.QUEUE, job_id).rename(dirs.path(State.RUNNING, job_id))
    response = client.post("/api/game/generate/cancel")
    assert (response.status_code, response.json()["status"]) == (200, "running")
    assert (dirs.path(State.RUNNING, job_id) / CANCEL_FILE).is_file()

    dirs.path(State.RUNNING, job_id).rename(dirs.path(State.QUEUE, job_id))
    # The log names the slot, as any generation's does: that doesn't put it at fault.
    worker_finishes(client, {}, error=JobError("cancelled", "Cancelled by the admin", "Knight"))
    [run] = client.get("/api/game/generations").json()
    assert (run["status"], run["error_code"], run["culprits"]) == ("failed", "cancelled", [])
    assert game(client)["state"] == "locked"


def test_there_is_nothing_to_cancel_unless_generating(client: TestClient) -> None:
    response = client.post("/api/game/generate/cancel")
    assert (response.status_code, response.json()["detail"]["code"]) == (409, "not-generating")


def test_cancelling_as_it_finishes_keeps_the_result(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    generating(client)
    real = JobQueue.cancel

    def finished_first(self: JobQueue, session: Session, job_id: str) -> bool:
        finish_with_zip(client, ["Knight"])
        return real(self, session, job_id)

    monkeypatch.setattr(JobQueue, "cancel", finished_first)
    assert client.post("/api/game/generate/cancel").json()["status"] == "ok"
    assert game(client)["state"] == "generated"
    assert client.get("/api/game/patches").status_code == 200


def test_cancelling_before_the_job_is_queued_queues_nothing(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    accept_yaml(client, "Knight")
    client.post("/api/game/lock")
    real = JobQueue.submit

    def cancelled_meanwhile(self: JobQueue, *args: Any, **kwargs: Any) -> Any:
        assert client.post("/api/game/generate/cancel").status_code == 200
        return real(self, *args, **kwargs)

    with monkeypatch.context() as patch:
        patch.setattr(JobQueue, "submit", cancelled_meanwhile)
        response = client.post("/api/game/generate")
    assert (response.status_code, response.json()["error_code"]) == (202, "cancelled")
    jobs: JobQueue = client.app.state.jobs  # type: ignore[attr-defined]
    assert jobs.live_ids() == set()
    assert game(client)["state"] == "locked"


def test_a_cancel_request_never_follows_a_planted_symlink(
    client: TestClient, tmp_path: Path
) -> None:
    generating(client)
    dirs = client.app.state.jobs.dirs  # type: ignore[attr-defined]
    [job_id] = dirs.ids(State.QUEUE)
    running = dirs.path(State.RUNNING, job_id)
    dirs.path(State.QUEUE, job_id).rename(running)
    (running / CANCEL_FILE).symlink_to(tmp_path / "planted")
    assert client.post("/api/game/generate/cancel").status_code == 200
    assert not (tmp_path / "planted").exists()
