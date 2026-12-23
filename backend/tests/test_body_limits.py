"""Oversized requests are refused on their headers, before anyone's login is checked."""

from collections.abc import Iterator

import pytest
from fastapi.testclient import TestClient

from apsui.body_limits import refusal

MB = 1024 * 1024


@pytest.mark.real_auth
def test_a_big_body_is_refused_before_the_login_is_checked(client: TestClient) -> None:
    json = {"Content-Type": "application/json"}
    for path in ("/api/slot/login", "/api/admin/login"):
        response = client.post(path, content=b" " * (2 * MB), headers=json)
        assert (response.status_code, response.json()["detail"]["code"]) == (413, "too-large")
    assert client.put("/api/settings", content=b" " * (2 * MB), headers=json).status_code == 413
    assert client.put("/api/settings", content=b"{}", headers=json).status_code == 401


def test_a_body_of_unknown_size_is_refused(client: TestClient) -> None:
    def chunks() -> Iterator[bytes]:
        yield b"{}"

    response = client.post("/api/slot/login", content=chunks())
    assert (response.status_code, response.json()["detail"]["code"]) == (411, "length-required")


def test_each_route_takes_what_it_needs() -> None:
    def status(path: str, size: int) -> int | None:
        found = refusal(path, {"content-length": str(size)})
        return found[0] if found else None

    for path in ("/api/apworlds", "/api/player/apworld"):
        assert status(path, 64 * MB) is None
        assert status(path, 66 * MB) == 413
    assert status("/api/backups/incoming/abc", 16 * MB) is None
    assert status("/api/backups/incoming/abc", 18 * MB) == 413
    assert status("/api/uploads/yaml", 600_000) is None
    assert refusal("/api/slot/logout", {}) is None  # no body at all
    both = {"content-length": "5", "transfer-encoding": "chunked"}
    assert (refusal("/api/slot/login", both) or (0,))[0] == 411
