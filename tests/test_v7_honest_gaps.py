"""v7: "Safe" only after a complete check; real history; proof copy survives broken links; workspace deps."""
import json
import os

from app.agents.ask import ask_rules
from app.agents.prover import copy_project
from app.agents.status import project_status
from app.agents.store import AgentStore


def _st(tmp_path):
    return AgentStore(tmp_path / "a.db")


def test_safe_needs_a_complete_check(tmp_path):
    st = _st(tmp_path)
    st.save_dossier("cuda", {"summary": "s", "dependencies": []}, "b")
    st.save_dossier("web", {"summary": "s", "dependencies": [{"name": "x"}]}, "b")
    st.save_dossier("api", {"summary": "s", "dependencies": [{"name": "y"}]}, "b")
    st.save_brief("2026-12-28", {"run": {"unchecked": ["web: npm:. (no package-lock.json...)", "api: scorecard: 2 of 3 lookups failed"]}})
    assert project_status(st, "cuda")["word"] == "Not checked"
    w = project_status(st, "web")
    assert w["word"] == "Not checked" and w["reason"] == "some JavaScript packages could not be checked"
    assert project_status(st, "api")["word"] == "Safe to deploy"  # a missing health score is not a security gap
    assert ask_rules(st, "Is web safe to deploy?")["answer"].startswith("I can't say yet for web")
    st.close()


def test_a_known_problem_still_wins_over_a_gap(tmp_path):
    st = _st(tmp_path)
    st.save_dossier("web", {"summary": "s", "dependencies": [{"name": "x"}]}, "b")
    st.save_brief("2026-12-28", {"run": {"unchecked": ["web: npm:. (x)"]}})
    st.save_cards("web", "b", [{"id": "c", "project": "web", "kind": "security", "severity": "critical", "exposure": "shipped",
                                "headline": "next", "items": [{"package": "next"}], "facts": {}, "call_sites": []}])
    s = project_status(st, "web")
    assert s["word"] == "Fix before deploy" and "could not be checked" in s["gap"]
    st.close()


def test_history_only_shows_recorded_days(tmp_path, monkeypatch):
    from datetime import datetime, timedelta

    from fastapi.testclient import TestClient

    from app.storage.db import Database

    Database(db_path=str(tmp_path / "hermes.db")).close()
    monkeypatch.setenv("HERMES_DB_PATH", str(tmp_path / "hermes.db"))
    (tmp_path / "p").mkdir()
    monkeypatch.setenv("HERMES_V2_PROJECTS", f"p={tmp_path / 'p'}")
    st = AgentStore(tmp_path / "agents.db")
    st.save_dossier("p", {"summary": "s", "dependencies": [{"name": "x"}]}, "b")
    y = (datetime.now().date() - timedelta(days=1)).isoformat()
    st.save_brief(y, {"projects": [{"project": "p", "deploy": {"word": "Caution"}}], "run": {}})
    st.close()
    from app.api.server import app

    row = TestClient(app).get("/v2/history?days=5").json()["projects"][0]
    assert [d["word"] for d in row["days"]] == [None, None, None, "Caution", "Safe to deploy"]


def test_proof_copy_survives_broken_links_and_skips_tool_folders(tmp_path):
    src = tmp_path / "src"
    (src / ".agents" / "skills").mkdir(parents=True)
    (src / "app.py").write_text("x = 1\n")
    (src / ".npmrc").write_text("legacy-peer-deps=true\n")
    try:
        os.symlink(src / "missing", src / "dead")
    except OSError:
        pass  # Windows without link permission: the folder rule is still checked
    copy_project(src, tmp_path / "dst")
    names = {p.name for p in (tmp_path / "dst").iterdir()}
    assert "app.py" in names and ".npmrc" in names and ".agents" not in names and "dead" not in names


def test_workspace_packages_are_not_sent_to_npm(tmp_path, monkeypatch):
    import subprocess

    import app.agents.scout.fetcher as f

    (tmp_path / "package.json").write_text(json.dumps({"dependencies": {"mine": "workspace:*", "left-pad": "^1.0.0"}, "scripts": {"x": "y"}}))
    seen = {}

    def fake(cmd, cwd=None, **k):
        seen.update(json.loads(open(os.path.join(cwd, "package.json")).read()))
        return subprocess.CompletedProcess(cmd, 1, "", "")
    monkeypatch.setattr(f.subprocess, "run", fake)
    monkeypatch.setattr("shutil.which", lambda n: "npm")
    f.fetch_npm_audit_from_ranges(tmp_path)
    assert seen["dependencies"] == {"left-pad": "^1.0.0"} and "scripts" not in seen


def test_a_build_that_was_already_broken_is_not_blamed_on_the_fix():
    from app.agents.prover import verdict

    bad = {"install_rc": 0, "build_rc": 1}
    assert verdict(bad, bad)[0] == "Review needed"
    assert verdict({"install_rc": 0, "build_rc": 0}, bad)[0] == "Breaks tests"
    assert "even before" in verdict({"install_rc": 1}, {"install_rc": 1})[1]


def test_what_to_fix_first_names_the_called_flaw(tmp_path):
    st = _st(tmp_path)
    def card(i, proj, sev, outcome):
        return {"id": i, "project": proj, "kind": "security", "severity": sev, "exposure": "shipped", "headline": f"{i} has a hole",
                "do_this": "update it", "items": [{"package": i}], "facts": {"call_check": {"outcome": outcome}}, "call_sites": []}
    for proj, cs in (("a", [card("one", "a", "critical", "unknown")]), ("b", [card("two", "b", "critical", "called"), card("three", "b", "plan", "")])):
        st.save_dossier(proj, {"summary": "s", "dependencies": [{"name": "x"}]}, "r")
        st.save_cards(proj, "r", cs)
    r = ask_rules(st, "What should I fix first?")
    assert r["answer"].startswith("Start with b: two has a hole") and r["citations"][0] == "two"
    assert "Start with" not in ask_rules(st, "What should I fix first in a?")["answer"]
    st.close()


def test_benchmark_report_explains_itself(tmp_path, monkeypatch):
    from eval.bench import run_bench as b

    row = {"repo": "a/b", "security": 1, "findings": [], "dev_only": 0, "reach": {"called": 0, "not_called": 0, "unknown": 0}, "seconds": 1,
           "unchecked": ["npm:. (x)"], "proofs": [{"verdict": "Review needed", "reason": "The project has no automated tests."}]}
    s = b.summarize([row], {})
    assert s["proof_reasons"] == {"The project has no automated tests.": 1} and s["unchecked_javascript"] == ["a/b"]


def test_thinking_steps_hold_only_what_was_read(tmp_path):
    from app.agents.ask import enrich, thinking

    st = _st(tmp_path)
    st.save_dossier("web", {"summary": "s", "dependencies": [{"name": "x"}, {"name": "y"}]}, "b")
    st.save_cards("web", "b", [{"id": "c", "project": "web", "kind": "security", "severity": "critical", "exposure": "shipped", "headline": "next 1 has a hole",
                                "do_this": "update", "items": [{"package": "next"}], "facts": {"call_check": {"outcome": "unknown"}}, "call_sites": []}])
    q = "Is web safe to deploy?"
    steps = thinking(st, enrich(st, ask_rules(st, q), q), q)
    text = " ".join([s["title"] + " " + " ".join(s["lines"]) for s in steps])
    assert "2 packages on its list" in text and "1 open problem in what runs" in text and "could not tell" in text and "Fix before deploy" in text
    assert "Opened your code" not in text  # no file could be read, so that step is not claimed
    st.close()
