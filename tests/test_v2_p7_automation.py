"""n8n workflows, brief webhook payload, doctor and MCP v2 tools (offline)."""
import json
import re
from pathlib import Path

import pytest

N8N = Path(__file__).resolve().parents[1] / "automation" / "n8n"


@pytest.mark.parametrize("fn", ["hermes-events.json", "hermes-weekly.json", "hermes-deploy-gate.json", "hermes-ask.json", "hype-watch.json"])
def test_workflows_are_wired_and_secret_free(fn):
    wf = json.loads((N8N / fn).read_text(encoding="utf-8"))
    names = {n["name"] for n in wf["nodes"]}
    for src, outs in wf["connections"].items():
        assert src in names
        for branch in outs["main"]:
            for edge in branch:
                assert edge["node"] in names
    raw = json.dumps(wf)
    key_prefixes = ["AI" + "za", "gh" + "p_", "gs" + "k_", "nvapi" + "-"]
    assert not re.search("|".join(map(re.escape, key_prefixes)) + r"|bot[0-9]{6,}:", raw)
    assert "$env" not in raw and "nodes-base.telegram" not in raw  # n8n 2 blocks $env, and only HERMES holds the bot token
    assert sum(n["type"].endswith("stickyNote") for n in wf["nodes"]) >= 2


def test_deploy_gate_says_no_with_409():
    wf = json.loads((N8N / "hermes-deploy-gate.json").read_text(encoding="utf-8"))
    codes = {n["name"]: n["parameters"]["options"]["responseCode"] for n in wf["nodes"] if n["type"].endswith("respondToWebhook")}
    assert codes == {"Yes, go on": 200, "No, stop": 409}


def test_weekly_flow_has_a_schedule_and_a_try_now_button():
    wf = json.loads((N8N / "hermes-weekly.json").read_text(encoding="utf-8"))
    types = [n["type"] for n in wf["nodes"]]
    assert "n8n-nodes-base.scheduleTrigger" in types and "n8n-nodes-base.manualTrigger" in types


def test_notify_n8n_posts_max_three_actions(monkeypatch):
    import app.agents.daily as daily

    sent = {}

    class R:
        status_code = 200

    def fake_post(url, json=None, timeout=None):
        sent["url"], sent["json"] = url, json
        return R()

    monkeypatch.setenv("HERMES_N8N_BRIEF_WEBHOOK", "http://127.0.0.1:5678/webhook/hermes-brief")
    monkeypatch.setattr(daily.requests, "post", fake_post)
    brief = {"date": "2026-12-27", "greeting": "Good morning.", "worth_knowing": [1, 2], "partial_reasons": [],
             "do_today": [{"id": f"c{i}", "severity": "high", "project": "p", "headline": "h", "do_this": "d", "patch": None}
                          for i in range(3)]}
    assert daily.notify_n8n(brief)
    assert sent["url"].endswith("/hermes-brief") and len(sent["json"]["actions"]) == 3
    assert sent["json"]["type"] == "hermes_daily_brief" and sent["json"]["worth_knowing"] == 2
    monkeypatch.delenv("HERMES_N8N_BRIEF_WEBHOOK")
    assert daily.notify_n8n(brief) is False


def test_doctor_runs_offline_and_never_prints_keys(monkeypatch, capsys, tmp_path):
    import app.doctor as doctor

    monkeypatch.setenv("HERMES_DB_PATH", str(tmp_path / "h.db"))
    monkeypatch.setenv("GROQ_API_KEY", "secret-value-123")
    import app.llm.client as llm_client

    monkeypatch.setattr(llm_client, "load_llm_env", lambda *a, **k: [])  # never read a real config/llm.env in tests
    monkeypatch.setattr(doctor, "_probe", lambda *a, **k: ("ok", "HTTP 200 in 1 ms"))
    monkeypatch.setattr(doctor.requests, "get", lambda *a, **k: (_ for _ in ()).throw(RuntimeError("offline")))
    code = doctor.main([])
    out = capsys.readouterr().out
    assert code == 0 and "secret-value-123" not in out
    assert "GROQ_API_KEY set" in out and "Core path: ready" in out


def test_mcp_v2_tools(monkeypatch, tmp_path):
    from app.agents.store import AgentStore
    from app.mcp import tools

    monkeypatch.setenv("HERMES_DB_PATH", str(tmp_path / "h.db"))
    assert tools.tool_todays_brief()["empty"]
    s = AgentStore(tmp_path / "agents.db")
    s.save_dossier("p", {"project_name": "p", "summary": "s", "dependencies": [{"name": "a"}]}, "r")
    s.save_cards("p", "r", [{"id": "c", "project": "p", "severity": "high", "headline": "a@1", "do_this": "upgrade a",
                             "effort": "~5 min", "items": [{"package": "a"}]}])
    s.close()
    d = tools.tool_project_dossier("p")
    assert d["dependency_count"] == 1 and d["open_cards"][0]["id"] == "c"
    assert tools.tool_upgrade_plan("p", "a")["cards"][0]["do_this"] == "upgrade a"
    assert "error" in tools.tool_project_dossier("nope")
