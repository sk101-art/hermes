"""Tests for HERMES v2 Phase P0: lease expiry, agent trace store, keyword concern gating."""
from datetime import datetime, timedelta, timezone

from fastapi.testclient import TestClient

from app.agents.store import AgentStore
from app.api.server import app
from app.api.routes import get_db
from app.models.schemas import RefreshOperation
from app.storage.db import Database


def test_agent_store_records_run_steps_and_usage(tmp_path):
    store = AgentStore(tmp_path / "agents.db")
    try:
        store.start_run("run-1", trigger="manual")
        store.record_step("run-1", "cartographer", "ok", duration_ms=12.5, items_in=1, items_out=1)
        store.record_llm_usage("groq", "openai/gpt-oss-120b", "fast", prompt_tokens=100, completion_tokens=40, run_id="run-1")
        store.finish_run("run-1", status="completed", summary={"cards": 2})

        runs = store.recent_runs()
        assert len(runs) == 1
        assert runs[0]["status"] == "completed"
        assert runs[0]["summary"] == {"cards": 2}

        steps = store.steps_for_run("run-1")
        assert len(steps) == 1
        assert steps[0]["agent"] == "cartographer"

        usage = store.usage_summary()
        assert usage["providers"][0]["calls"] == 1
        assert usage["providers"][0]["prompt_tokens"] == 100
    finally:
        store.close()


def test_stale_refresh_operation_expires_before_conflict(tmp_path, monkeypatch):
    db = Database(str(tmp_path / "test.db"))
    expired_time = datetime.now(timezone.utc) - timedelta(hours=2)
    stale_op = RefreshOperation(
        id="refresh:project_scan:stale",
        scope="project_scan",
        target_id="proj:debate",
        status="running",
        requested_at=expired_time,
        started_at=expired_time,
        lease_expires_at=expired_time + timedelta(minutes=5),
        idempotency_key="old-key",
    )
    db.save_refresh_operation(stale_op)

    app.dependency_overrides[get_db] = lambda: db
    monkeypatch.setattr("app.api.routes._kick_inline_worker", lambda _path: None)
    try:
        client = TestClient(app)
        resp = client.post(
            "/runtime/refresh",
            json={"scope": "project_scan", "target_id": "proj:debate", "idempotency_key": "new-key"},
        )
        assert resp.status_code == 202, resp.text
        data = resp.json()
        assert data["status"] == "queued"
        assert data["idempotency_key"] == "new-key"
    finally:
        app.dependency_overrides.clear()
        db.close()
