"""v2 API: runs, brief, project page, upgrade simulator, Ask, approve, dismiss (offline)."""
import os
import subprocess

import pytest
from fastapi.testclient import TestClient

from app.storage.db import Database

HDR = {"X-Hermes-Client": "hermes-ui"}


@pytest.fixture
def api(tmp_path, monkeypatch):
    db_path = tmp_path / "hermes.db"
    Database(db_path=str(db_path)).close()
    monkeypatch.setenv("HERMES_DB_PATH", str(db_path))
    proj = tmp_path / "proj"
    proj.mkdir()
    (proj / "README.md").write_text("# Proj\n\nA planner for study groups that schedules sessions.\n", encoding="utf-8")
    (proj / "package.json").write_text('{\n  "dependencies": {\n    "next": "15.5.29"\n  }\n}\n', encoding="utf-8")
    subprocess.run(["git", "init", "-q", str(proj)], check=True)
    subprocess.run(["git", "-C", str(proj), "-c", "user.name=t", "-c", "user.email=t@t", "add", "-A"], check=True)
    subprocess.run(["git", "-C", str(proj), "-c", "user.name=t", "-c", "user.email=t@t", "commit", "-qm", "i"], check=True)
    monkeypatch.setenv("HERMES_V2_PROJECTS", f"proj={proj}")
    from app.api.server import app

    return TestClient(app), tmp_path, proj


def _seed(tmp_path, proj):
    from app.agents.daily import run_all

    run_all(db_path=str(tmp_path / "hermes.db"), agents_db=tmp_path / "agents.db", cache_db=tmp_path / "cache.db",
            use_network=False, projects=[("proj", str(proj))])
    from app.agents.store import AgentStore

    s = AgentStore(tmp_path / "agents.db")
    s.save_cards("proj", "seed", [{
        "id": "card1", "project": "proj", "kind": "security", "severity": "high", "headline": "next@15.5.29",
        "your_project": "proj ships next@15.5.29", "found": "DoS in Server Components", "why_it_matters": "runs in your app",
        "do_this": "upgrade next to 15.5.30", "evidence": [{"title": "GHSA-x", "url": "https://github.com/advisories/GHSA-x", "source": "npm"}],
        "effort": "~5 min", "exposure": "shipped", "items": [{"package": "next", "version": "15.5.29", "severity": "high"}],
        "call_sites": [], "facts": {"ecosystem": "npm", "manifest": "package.json", "safe_version": "15.5.30"},
        "patch": {"type": "npm-version", "file": "package.json", "package": "next", "version": "15.5.30"}}])
    s.close()


def test_brief_empty_state_explains(api):
    client, _, _ = api
    r = client.get("/brief/today").json()
    assert r["empty"] and "Sync" in r["reason"]


def test_run_endpoint_is_idempotent_when_worker_disabled(api):
    client, _, _ = api
    r = client.post("/agents/run", json={})
    assert r.status_code == 202 and r.json()["batch_id"].startswith("batch:")
    rid = r.json()["batch_id"]
    got = client.get(f"/agents/runs/{rid}").json()
    assert got["status"] == "running" and got["elapsed_s"] is not None
    assert client.get("/agents/runs/batch:nope").status_code == 404


def test_project_page_upgrade_ask_approve_dismiss(api, monkeypatch):
    client, tmp_path, proj = api
    _seed(tmp_path, proj)
    tiles = client.get("/v2/projects").json()
    assert tiles["projects"][0]["project"] == "proj" and tiles["heatmap"]["id"] == "health:heatmap"
    page = client.get("/v2/projects/proj").json()
    assert page["dossier"]["project_name"] == "proj"
    assert {c["id"] for c in page["charts"]} >= {"proj:deps", "proj:advisories", "proj:freshness"}
    assert client.get("/v2/projects/nope").status_code == 404

    import app.agents.scout.meta as meta

    monkeypatch.setattr(meta, "fetch_package_meta", lambda *a, **k: {"latest": "16.0.0", "releases": {
        "15.5.29": "2026-01-01T00:00:00Z", "15.5.30": "2026-02-01T00:00:00Z", "16.0.0": "2026-03-01T00:00:00Z"}})
    up = client.get("/v2/projects/proj/upgrade", params={"package": "next"}).json()
    assert up["available"] and up["target"] == "15.5.30" and up["chart"]["table"]

    ans = client.post("/ask", json={"question": "is next safe in proj?"}).json()
    assert "card1" in ans["citations"]

    assert client.post("/actions/card1/approve").status_code == 400  # client header required
    res = client.post("/actions/card1/approve", headers=HDR).json()
    assert res["ok"] and res["branch"] == "hermes/fix-next-15.5.30"
    assert '"next": "15.5.29"' in (proj / "package.json").read_text()

    assert client.post("/actions/card1/dismiss", headers=HDR).json()["ok"]
    rt = client.get("/v2/runtime").json()
    assert "llm_today" in rt and rt["batch"]["id"].startswith("batch:")


def test_prove_endpoint_runs_in_background_and_stores_result(api, monkeypatch):
    import time as _t

    import app.agents.proof as agent

    client, tmp_path, proj = api
    _seed(tmp_path, proj)
    monkeypatch.setattr("app.agents.missions._versions_and_notes", lambda *a: ([], ""))
    monkeypatch.setattr(agent, "prove", lambda root, card, on_steps=None, **k: (on_steps([{"title": "Try 1", "state": "now", "lines": ["Running your tests"]}]), {
        "ok": True, "verdict": "Safe to merge", "reason": "Passes.", "package": "next", "version": "15.5.30"})[1])
    assert client.post("/actions/card1/prove").status_code == 400  # client header required
    job = client.post("/actions/card1/prove", headers=HDR).json()
    assert job["state"] in ("running", "done")
    for _ in range(50):
        job = client.get("/actions/card1/proof").json()
        if job["state"] == "done":
            break
        _t.sleep(0.05)
    assert job["result"]["verdict"] == "Safe to merge"
    page = client.get("/v2/projects/proj").json()
    assert next(c for c in page["cards"] if c["id"] == "card1")["proof"]["verdict"] == "Safe to merge"
    assert page["level"] == "watch" and isinstance(page["sceptic"], list)
    d = client.get("/v2/missions").json()
    assert [m["card_id"] for m in d["ready"]] == ["card1"] and d["levels"]["proj"] == "watch"
    m = client.get(f"/v2/missions/{d['ready'][0]['id']}").json()
    assert m["trigger_by"] == "you" and m["result"]["version"] == "15.5.30"
    assert "Safe to merge" in client.get("/actions/card1/report").json()["report"]


def test_levels_and_exports(api):
    client, tmp_path, proj = api
    _seed(tmp_path, proj)
    assert client.post("/v2/projects/proj/level", json={"level": "prepare"}).status_code == 400  # client header required
    assert client.post("/v2/projects/proj/level", json={"level": "merge"}, headers=HDR).status_code == 422
    assert client.post("/v2/projects/proj/level", json={"level": "prepare"}, headers=HDR).json()["level"] == "prepare"
    assert client.get("/v2/missions").json()["levels"]["proj"] == "prepare"
    assert client.get("/v2/projects/proj/export").json()["version"] == "2.1.0"
    assert client.get("/v2/projects/proj/export?format=openvex").json()["@context"].startswith("https://openvex.dev")
    assert client.get("/v2/projects/proj/export?format=x").status_code == 422


def test_one_truth_tiles_and_matrix_agree_and_drop_dev(api):
    client, tmp_path, proj = api
    _seed(tmp_path, proj)
    from app.agents.store import AgentStore

    s = AgentStore(tmp_path / "agents.db")
    dev = dict(s.get_card("card1"), id="card2", exposure="dev", severity="plan", headline="pytest 7 has a known security hole")
    s.save_cards("proj", "seed2", [s.get_card("card1"), dev])
    s.close()
    data = client.get("/v2/projects").json()
    tile = next(t for t in data["projects"] if t["project"] == "proj")
    row = next(r for r in data["heatmap"]["table"] if r["project"] == "proj")
    assert tile["high"] == 1 and row["security"] == "high" and row["counts"]["security"] == 1 and row["counts"]["dev"]["security"] == 1
    brief_tile = next(t for t in client.get("/brief/today").json()["projects"] if t["project"] == "proj")
    assert brief_tile == tile


def test_ask_returns_instantly_then_offers_an_upgrade(api, monkeypatch):
    import time as _t

    import app.agents.ask as ask_mod

    client, tmp_path, proj = api
    _seed(tmp_path, proj)
    monkeypatch.setattr(ask_mod, "ask_ai", lambda st, q, c, project=None, progress=None: (None, "no AI model configured"))
    r = client.post("/ask", json={"question": "Is proj safe to deploy?"}).json()
    assert r["produced_by"] == "rules" and r["upgrade_id"] and r["answer"].splitlines()[0].startswith(("Not safe", "proj can be", "Nothing urgent"))
    for _ in range(50):
        up = client.get(f"/ask/upgrade/{r['upgrade_id']}").json()
        if up["state"] == "done":
            break
        _t.sleep(0.05)
    assert up["answer"] is None and up["reason"] == "no AI model configured"
    assert client.post("/ask", json={"question": "who are you"}).json().get("about")
    assert client.get("/v2/projects/proj").json()["deploy"]["word"] in ("Fix before deploy", "Caution", "Safe to deploy")
