from pathlib import Path
from uuid import UUID

import pytest
from examples.browserplane.api import app
from examples.browserplane.settings import RunSettings
from fastapi.testclient import TestClient

from canon.integrations.fastapi import create_app
from canon.testing import instance


@pytest.fixture
def settings(tmp_path: Path) -> RunSettings:
    return RunSettings(
        database_url=f"sqlite+aiosqlite:///{tmp_path.as_posix()}/demo.db"
    )


def test_submit_restart_cancel_and_resume_history(settings: RunSettings) -> None:
    application = app.override(instance(RunSettings, settings))
    owner = str(UUID(int=1))
    run_id = str(UUID(int=2))
    body = {
        "agent": "echo",
        "instruction": "hello",
        "owner_id": owner,
        "run_id": run_id,
    }
    with TestClient(create_app(application)) as client:
        response = client.post("/agent-runs", json=body)
        assert response.status_code == 202
        assert response.json()["run_id"] == run_id
        assert response.json()["status"] == "queued"
        assert client.post("/agent-runs", json=body).status_code == 409
    params = {"owner_id": owner}
    path = f"/agent-runs/{run_id}"
    with TestClient(create_app(application)) as restarted:
        assert restarted.get(path, params=params).json()["status"] == "queued"
        assert (
            restarted.get(path, params={"owner_id": str(UUID(int=3))}).status_code
            == 404
        )
        assert restarted.delete(path, params=params).json()["status"] == "cancelled"
        assert restarted.delete(path, params=params).json()["status"] == "cancelled"
        history = restarted.get(path + "/events", params=params)
        assert history.text.count("event: status") == 2
        assert "event: end" in history.text
        later = restarted.get(path + "/events", params={**params, "after": "1"})
        assert later.text.count("event: status") == 1
        assert "cancelled" in later.text


def test_feature_errors_are_api_contracts(settings: RunSettings) -> None:
    application = app.override(instance(RunSettings, settings))
    with TestClient(create_app(application)) as client:
        response = client.post(
            "/agent-runs", json={"owner_id": str(UUID(int=3)), "agent": "no"}
        )
        assert response.status_code == 422
        assert response.json()["code"] == "unknown_agent"
        assert "instruction" not in response.json()
        schema = client.get("/openapi.json").json()
        endpoint = schema["paths"]["/agent-runs"]["post"]
        assert "202" in endpoint["responses"]
        assert "409" in endpoint["responses"]
