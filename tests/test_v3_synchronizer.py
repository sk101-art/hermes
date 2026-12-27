"""S1 Synchronizer gates + S2 exploitation signals + S5 rerank (offline, deterministic clock)."""
import time
from datetime import datetime, timedelta, timezone

import pytest

from app.agents import synchronizer as syncmod
from app.agents.store import AgentStore


class Clock:
    def __init__(self):
        self.t = datetime(2026, 12, 27, 9, 0, tzinfo=timezone.utc)

    def __call__(self):
        return self.t

    def advance(self, **kw):
        self.t += timedelta(**kw)


@pytest.fixture
def setup(tmp_path, monkeypatch):
    proj = tmp_path / "proj"
    (proj / "app").mkdir(parents=True)
    (proj / "README.md").write_text("# P\n\nA planner for study groups.\n\n## Features\n- Plans: schedules study sessions for groups\n", encoding="utf-8")
    (proj / "requirements.txt").write_text("requests==2.31.0\n", encoding="utf-8")
    (proj / "app" / "main.py").write_text("@app.get('/sessions')\ndef s():\n    return []\n", encoding="utf-8")
    clock = Clock()
    calls = {"pipeline": 0}
    import app.agents.daily as daily

    real = daily.process_project

    def counting(*a, **kw):
        calls["pipeline"] += 1
        return real(*a, **kw)

    monkeypatch.setattr(daily, "process_project", counting)
    monkeypatch.setattr(daily, "notify_n8n", lambda *a, **k: False)
    s = syncmod.Synchronizer(None, tmp_path / "agents.db", tmp_path / "cache.db", projects_fn=lambda: [("proj", str(proj))],
                             debounce_s=120, use_network=False, now_fn=clock)
    return s, proj, clock, calls, tmp_path


def _kinds(res):
    return [a["kind"] for a in res["actions"]]


def test_first_scan_then_idle(setup):
    s, proj, clock, calls, tmp = setup
    r = s.tick()
    assert "first_scan" in _kinds(r) and "brief" in _kinds(r) and calls["pipeline"] == 1
    clock.advance(minutes=5)
    r2 = s.tick()
    assert "first_scan" not in _kinds(r2) and calls["pipeline"] == 1  # nothing changed: no agent ran


def test_debounce_then_early_cutoff_costs_nothing(setup):
    s, proj, clock, calls, tmp = setup
    s.tick()
    time.sleep(0.01)
    (proj / "app" / "main.py").write_text("@app.get('/sessions')\ndef s():\n    return []  # comment only\n", encoding="utf-8")
    clock.advance(minutes=1)
    assert _kinds(s.tick()) == []                      # change seen, still settling
    clock.advance(minutes=1)
    assert _kinds(s.tick()) == []                      # 60 s < 120 s debounce
    clock.advance(minutes=2)
    r = s.tick()
    assert "code" in _kinds(r) and calls["pipeline"] == 1   # early cutoff: no Scout/Interpreter/LLM
    st = AgentStore(tmp / "agents.db")
    assert any(e["kind"] == "early_cutoff" for e in st.recent_sync_events())
    st.close()


def test_visible_change_and_manifest_change_rerun(setup):
    s, proj, clock, calls, tmp = setup
    s.tick()
    time.sleep(0.01)
    (proj / "app" / "main.py").write_text("@app.get('/sessions')\ndef s():\n    return []\n@app.post('/groups')\ndef g():\n    return 1\n", encoding="utf-8")
    clock.advance(minutes=1); s.tick(); clock.advance(minutes=3)
    assert "code" in _kinds(s.tick()) and calls["pipeline"] == 2
    (proj / "requirements.txt").write_text("requests==2.32.0\n", encoding="utf-8")
    clock.advance(minutes=1); s.tick(); clock.advance(minutes=3)
    assert "manifests" in _kinds(s.tick()) and calls["pipeline"] == 3


def test_advisory_tiers_and_status_words(setup):
    s, proj, clock, calls, tmp = setup
    s.tick()
    st = AgentStore(tmp / "agents.db")
    adv = st.get_fact("proj", "advisories")
    assert "6-hourly" in adv["note"]                     # no urgent shipped finding
    clock.advance(hours=6, minutes=1)
    assert "advisories" in _kinds(s.tick())
    status = s.status(st)
    assert status["projects"][0]["freshness"]["word"] in ("Fresh", "Current", "Ageing", "Stale")
    assert status["brief"]["word"] == "Fresh" or status["brief"]["word"] == "Current"
    st.close()


def test_failure_backs_off_and_isolates(setup, monkeypatch):
    s, proj, clock, calls, tmp = setup
    import app.agents.daily as daily

    monkeypatch.setattr(daily, "process_project", lambda *a, **k: (_ for _ in ()).throw(RuntimeError("boom")))
    r = s.tick()
    assert any(a["status"] == "failed" for a in r["actions"])
    st = AgentStore(tmp / "agents.db")
    f = st.get_fact("proj", "source")
    assert f["fail_count"] == 1 and f["next_due"]
    clock.advance(minutes=30)
    assert "first_scan" not in _kinds(s.tick())            # still backing off
    st.close()


def test_lock_prevents_overlap(setup):
    s, *_ = setup
    assert syncmod.RUN_LOCK.acquire(blocking=False)
    try:
        assert s.tick()["skipped"]
    finally:
        syncmod.RUN_LOCK.release()


def test_freshness_words():
    now = datetime(2026, 1, 1, 12, tzinfo=timezone.utc)
    assert syncmod.freshness_word((now - timedelta(hours=1)).isoformat(), 6, now)["word"] == "Fresh"
    assert syncmod.freshness_word((now - timedelta(hours=5)).isoformat(), 6, now)["word"] == "Current"
    assert syncmod.freshness_word((now - timedelta(hours=10)).isoformat(), 6, now)["word"] == "Ageing"
    assert syncmod.freshness_word((now - timedelta(days=2)).isoformat(), 6, now)["word"] == "Stale"
    assert syncmod.freshness_word(None, 6, now)["word"] == "Never updated"


def test_change_only_notifications(tmp_path):
    st = AgentStore(tmp_path / "a.db")
    assert st.new_or_worse([{"id": "c1", "severity": "high"}]) == ["c1"]
    st.mark_notified([{"id": "c1", "severity": "high"}])
    assert st.new_or_worse([{"id": "c1", "severity": "high"}]) == []
    assert st.new_or_worse([{"id": "c1", "severity": "critical"}]) == ["c1"]  # got worse: notify again


# --- S2 exploitation ----------------------------------------------------------------

def test_exploitation_verdicts():
    from app.agents.scout.exploit import exploitation

    assert exploitation(["CVE-1"], {"CVE-1"}, {})["word"] == "Exploited in the wild"
    assert exploitation(["CVE-2"], set(), {"CVE-2": {"epss": 0.4, "percentile": 0.99}})["level"] == 2
    assert exploitation(["CVE-3"], set(), {"CVE-3": {"epss": 0.001, "percentile": 0.2}})["word"].startswith("Unlikely")
    assert exploitation([], set(), {})["level"] == -1


def test_kev_raises_shipped_finding_to_critical(tmp_path, monkeypatch):
    import app.agents.conductor as conductor
    from app.agents.scout.fetcher import Signal

    (tmp_path / "package.json").write_text('{"dependencies":{"libz":"1.0.0"}}', encoding="utf-8")
    (tmp_path / "package-lock.json").write_text('{"packages":{"node_modules/libz":{"version":"1.0.0"}}}', encoding="utf-8")
    sig = Signal(source="npm_audit", kind="advisories", subject="p", payload={"vulnerabilities": {
        "libz": {"severity": "moderate", "isDirect": True, "via": [{"url": "https://github.com/advisories/GHSA-aaaa-bbbb-cccc", "title": "bug"}], "fixAvailable": True}}})
    monkeypatch.setattr(conductor, "fetch_npm_audit", lambda *a, **k: sig)
    monkeypatch.setattr(conductor, "cve_ids", lambda a, cache=None: ["CVE-2026-1"])
    monkeypatch.setattr(conductor, "fetch_kev", lambda cache=None: {"CVE-2026-1"})
    monkeypatch.setattr(conductor, "fetch_epss", lambda cves, cache=None: {})
    res = conductor.run_pipeline(tmp_path, "k", cache_path=tmp_path / "c.db", agents_db_path=tmp_path / "a.db")
    card = res["cards"][0]
    assert card["severity"] == "critical" and card["facts"]["exploitation"] == "Exploited in the wild"
    assert any("cisa.gov" in e["url"] for e in card["evidence"]) and res["rejected"] == []


# --- S5 rerank ------------------------------------------------------------------------

def test_rerank_diversity_limits_one_owner():
    from app.agents.matchmaker import Candidate, Match, rerank

    ms = [Match(id=str(i), project="p", candidate=Candidate(id=str(i), name=f"bigorg/repo{i}", url="https://github.com/x", source="github", text="t"),
                score=10 - i, shared=["a", "b", "c"], your_side=[], their_side=[]) for i in range(5)]
    ms.append(Match(id="9", project="p", candidate=Candidate(id="9", name="other/r", url="https://github.com/y", source="github", text="t"),
                    score=1, shared=["a", "b", "c"], your_side=[], their_side=[]))
    out = rerank({}, ms)
    assert [m.candidate.name for m in out] == ["bigorg/repo0", "bigorg/repo1", "other/r"]


def test_brief_carries_forward_unchecked_for_untouched_projects(tmp_path):
    from app.agents.daily import build_and_save_brief
    from app.llm.client import LLMClient

    st = AgentStore(tmp_path / "a.db")
    st.save_brief("2026-12-26", {"date": "2026-12-26", "run": {"unchecked": ["civic: osv (unreachable)"], "projects": [{"project": "civic"}]},
                                 "do_today": [], "worth_knowing": [], "projects": []})
    b = build_and_save_brief(st, LLMClient(env={}), [("civic", str(tmp_path))], "b1", time.perf_counter(), [], [], notify=False)
    assert b["run"]["unchecked"] == ["civic: osv (unreachable)"] and b["run"]["projects"] == [{"project": "civic"}]
    st.close()
