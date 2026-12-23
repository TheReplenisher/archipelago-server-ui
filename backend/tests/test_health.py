import re
from datetime import date

from fastapi.testclient import TestClient

from apsui import __version__


def test_health(client: TestClient) -> None:
    response = client.get("/api/health")
    assert response.status_code == 200
    assert response.json() == {"status": "ok", "version": __version__, "database": "ok"}


def test_whats_new_matches_the_version(client: TestClient) -> None:
    found = client.get("/api/whats-new").json()
    assert found["version"] == __version__
    assert date.fromisoformat(found["date"])
    assert found["notes"] and all(note.strip() for note in found["notes"])


def test_the_version_can_be_a_release_tag() -> None:
    """Semantic versioning, as CI's image tags need it: numbers without leading zeros."""
    number = r"(0|[1-9]\d*)"
    assert re.fullmatch(
        rf"{number}\.{number}\.{number}(-(alpha|beta|rc)\.{number}(\.{number})?)?", __version__
    )
