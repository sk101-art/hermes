"""Shared pytest fixtures for the HERMES backend test suite.

The autouse fixture below guarantees test isolation for process-global state:
HERMES_DB_PATH / HERMES_LOCK_PATH are restored after every test, so a test that
mutates os.environ directly (without monkeypatch) cannot leak its database path
into subsequent tests.
"""
import os

import pytest


@pytest.fixture(autouse=True)
def _isolate_hermes_env():
    """Guarantee a controlled environment for every test.

    Production precedence is HERMES_DB_PATH > explicit path, so any leaked
    value would silently redirect every Database() call. Each test therefore
    starts with these variables cleared; tests that need them set them
    explicitly (via monkeypatch or direct assignment) and the original
    shell values are restored afterwards.
    """
    keys = ["HERMES_DB_PATH", "HERMES_LOCK_PATH", "HERMES_TEST_INSTANCE_ID", "HERMES_API_INLINE_WORKER", "HERMES_SYNC", "HERMES_MATCH_EMBEDDINGS"]
    saved = {k: os.environ.get(k) for k in keys}
    for k in keys:
        os.environ.pop(k, None)
    # Tests assert on queued operations; the API's inline worker would race them.
    os.environ["HERMES_API_INLINE_WORKER"] = "0"
    os.environ["HERMES_SYNC"] = "0"
    os.environ["HERMES_MATCH_EMBEDDINGS"] = "0"

    # Force deterministic offline embeddings for the whole suite: no network,
    # no model download, stable hash-based vectors. Tests that specifically
    # exercise the online path must override via monkeypatch.
    saved_offline = os.environ.get("HERMES_EMBEDDINGS_OFFLINE")
    os.environ["HERMES_EMBEDDINGS_OFFLINE"] = "1"

    yield

    if saved_offline is None:
        os.environ.pop("HERMES_EMBEDDINGS_OFFLINE", None)
    else:
        os.environ["HERMES_EMBEDDINGS_OFFLINE"] = saved_offline
    for k, v in saved.items():
        if v is None:
            os.environ.pop(k, None)
        else:
            os.environ[k] = v


@pytest.fixture(autouse=True)
def _offline_claim_court(request, monkeypatch):
    """The daily refresh now includes a Claim Court stage that calls live GitHub /
    Hugging Face APIs. Outside the Claim Court tests themselves, stub it so the rest
    of the suite stays offline and deterministic."""
    if request.node.fspath.basename == "test_court.py":
        yield
        return
    import app.runtime.jobs as jobs
    monkeypatch.setattr(jobs, "run_court_audit_stage",
                        lambda *a, **k: {"status": "skipped", "reason": "stubbed in tests"})
    monkeypatch.setattr(jobs, "run_agents_stage",
                        lambda *a, **k: {"status": "skipped", "reason": "stubbed in tests"})
    yield


@pytest.fixture(autouse=True)
def _offline_v2_agents(request, monkeypatch):
    """v2 agent tests never touch the network (recorded fixtures only).
    Set HERMES_LIVE=1 to run the opt-in live smoke test instead."""
    if os.environ.get("HERMES_LIVE") == "1":
        yield
        return
    import app.agents.conductor as conductor

    for name in ("fetch_kev", "fetch_epss", "fetch_package_meta", "fetch_scorecard", "fetch_release_notes", "fetch_pypi_advisories",
                 "fetch_osv_vuln_detail", "fetch_npm_audit", "plan_parent_bump"):
        monkeypatch.setattr(conductor, name, lambda *_a, **_kw: None)
    monkeypatch.setattr(conductor, "cve_ids", lambda *_a, **_kw: [])
    import app.agents.daily as daily
    from app.llm.client import LLMClient

    # Never load config/llm.env or call a provider from tests, even on a machine with keys.
    monkeypatch.setattr(daily, "make_client", lambda store: LLMClient(env={}))
    monkeypatch.setattr(daily.mm, "github_search", lambda *_a, **_kw: None)
    monkeypatch.setattr(conductor, "scan_maven_services",
                        lambda *_a, **_kw: {"counts": {}, "checked": 0, "advisories": [], "osv_failed": False})
    yield
