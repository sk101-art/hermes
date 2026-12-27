"""LLM client fallback/validation, dossier synthesis Critic, Ask HERMES, Approve fix,
JS/TS Cartographer, README extraction and the multi-project daily run (offline)."""
import json
import subprocess

from app.agents.cartographer import build_dossier
from app.agents.cartographer.synthesis import DossierSynthesis, critic_sentences, synthesize
from app.llm.client import LLMClient, load_llm_env


def _resp(content, status=200):
    return status, {"choices": [{"message": {"content": content}}], "usage": {"prompt_tokens": 100, "completion_tokens": 20}}


def test_fallback_on_429_then_valid_json_is_logged():
    calls, logged = [], []

    def transport(url, headers, body, timeout):
        calls.append(url)
        if "groq" in url:
            return 429, {}
        return _resp(json.dumps({"what_it_is": [{"text": "A tool.", "evidence_ids": ["E1"]}]}))

    c = LLMClient(env={"GROQ_API_KEY": "x", "GEMINI_API_KEY": "y"}, transport=transport,
                  usage_logger=lambda **kw: logged.append(kw))
    obj, prov = c.structured("fast", "hi", DossierSynthesis)
    assert prov == "gemini" and obj.what_it_is[0].text == "A tool."
    assert [l["status"] for l in logged] == ["http_429", "ok"]
    assert "Bearer x" not in json.dumps(logged)  # keys never logged


def test_invalid_output_retried_once_then_none():
    n = {"i": 0}

    def transport(url, headers, body, timeout):
        n["i"] += 1
        return _resp("not json at all")

    c = LLMClient(env={"GROQ_API_KEY": "x"}, transport=transport)
    obj, prov = c.structured("fast", "hi", DossierSynthesis)
    assert obj is None and n["i"] == 2


def test_no_keys_means_no_calls_and_long_prompts_route_long():
    c = LLMClient(env={}, transport=lambda *a: (_ for _ in ()).throw(AssertionError("no call")))
    assert not c.available()
    assert c.structured("fast", "x", DossierSynthesis) == (None, None)
    routed = []
    c2 = LLMClient(env={"GROQ_API_KEY": "g", "GEMINI_API_KEY": "m"},
                   transport=lambda url, *a: (routed.append(url), _resp('{"what_it_is": []}'))[1])
    c2.structured("fast", "word " * 40000, DossierSynthesis)
    assert "generativelanguage" in routed[0]  # >7K tokens never goes to Groq


def test_load_llm_env_returns_names_only(tmp_path, monkeypatch):
    monkeypatch.delenv("GROQ_API_KEY", raising=False)
    p = tmp_path / "llm.env"
    p.write_text("GROQ_API_KEY=placeholder-value  # comment\nGEMINI_API_KEY=\n", encoding="utf-8")
    assert load_llm_env(p) == ["GROQ_API_KEY"]


def test_synthesis_critic_drops_uncited_and_invented_numbers():
    from app.agents.cartographer.synthesis import Sentence

    pack = [("E1", "Teams bid in auctions; 9 tables use Realtime.", "README"), ("E2", "web pages (7: /, /login)", "src")]
    ok, problems = critic_sentences([
        Sentence(text="Teams bid in live auctions.", evidence_ids=["E1"]),
        Sentence(text="It has 40 pages.", evidence_ids=["E2"]),
        Sentence(text="It is great.", evidence_ids=["E9"]),
        Sentence(text="Uses Realtime on 9 tables.", evidence_ids=["E1"]),
    ], pack)
    assert [s.text for s in ok] == ["Teams bid in live auctions.", "Uses Realtime on 9 tables."]
    assert len(problems) == 2


def test_synthesis_skips_llm_when_repo_unchanged():
    class Boom:
        def available(self):
            return True

        def structured(self, *a, **k):
            raise AssertionError("must not call")

    prev = {"repo_hash": "abc", "sentences": [{"text": "x", "evidence_ids": ["E1"]}]}
    assert synthesize({"repo_hash": "abc"}, Boom(), previous=prev) is prev


def test_js_cartographer_routes_models_and_readme(tmp_path):
    (tmp_path / "package.json").write_text('{"scripts":{"dev":"next dev"},"dependencies":{"next":"15.0.0","@prisma/client":"6.0.0"}}', encoding="utf-8")
    for rel in ["src/app/page.tsx", "src/app/(auth)/login/page.tsx", "src/app/events/[id]/page.tsx"]:
        p = tmp_path / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text("export default function P(){return null}\n", encoding="utf-8")
    api = tmp_path / "src/app/api/events/route.ts"
    api.parent.mkdir(parents=True, exist_ok=True)
    api.write_text("export async function GET(){}\nexport async function POST(){}\n", encoding="utf-8")
    (tmp_path / "prisma").mkdir()
    (tmp_path / "prisma/schema.prisma").write_text('datasource db { provider = "postgresql" }\nmodel Event {\n id Int\n}\nmodel Team {\n id Int\n}\n', encoding="utf-8")
    (tmp_path / "README.md").write_text("# Demo\n\nRuns live events for <br/>student teams.\n\n## What it is\n- Auction: teams bid points on lots\n- **Spin**: a wheel of power-ups\n\n## Setup\n- npm install and run the dev server\n", encoding="utf-8")
    d = build_dossier(tmp_path, "js")
    texts = [c.text for c in d.capabilities]
    assert any(t.startswith("web pages (3: /, /login, /events/[id]") for t in texts)
    assert any("/api/events API (2 handlers: GET /api/events, POST /api/events)" in t for t in texts)
    assert any(t.startswith("data model on postgresql: Event, Team") for t in texts)
    assert "Auction: teams bid points on lots" in texts and "Spin: a wheel of power-ups" in texts
    assert not any("npm install" in t for t in texts)
    assert "<br" not in d.summary and "Next.js" in d.infra and "Postgres" in d.infra


def test_gateway_plain_http_routes_become_edges(tmp_path):
    (tmp_path / "docker-compose.yml").write_text("services:\n  gateway:\n    build: ./gateway\n  orders:\n    build: ./orders\n", encoding="utf-8")
    for svc in ("gateway", "orders"):
        (tmp_path / svc).mkdir()
        (tmp_path / svc / "pom.xml").write_text("<project><artifactId>x</artifactId></project>", encoding="utf-8")
    res = tmp_path / "gateway" / "src" / "main" / "resources"
    res.mkdir(parents=True)
    (res / "application.yml").write_text("routes:\n  - uri: http://orders:8080\n  - uri: http://localhost:9000\n", encoding="utf-8")
    d = build_dossier(tmp_path, "gw")
    assert any(e.src == "gateway" and e.dst == "orders" and "http://orders" in e.evidence for e in d.edges)
    assert not any("localhost" in e.evidence for e in d.edges)


def _git_repo(path):
    subprocess.run(["git", "init", "-q", str(path)], check=True)
    subprocess.run(["git", "-C", str(path), "-c", "user.name=t", "-c", "user.email=t@t", "add", "-A"], check=True)
    subprocess.run(["git", "-C", str(path), "-c", "user.name=t", "-c", "user.email=t@t", "commit", "-qm", "init"], check=True)


def test_approve_creates_local_branch_without_touching_worktree(tmp_path):
    from app.agents.approve import create_fix_branch

    (tmp_path / "package.json").write_text('{\n  "dependencies": {\n    "next": "15.5.29"\n  }\n}\n', encoding="utf-8")
    _git_repo(tmp_path)
    (tmp_path / "scratch.txt").write_text("uncommitted user work", encoding="utf-8")
    card = {"id": "c1", "patch": {"type": "npm-version", "file": "package.json", "package": "next", "version": "15.5.30"}}
    res = create_fix_branch(tmp_path, card)
    assert res["ok"] and res["branch"] == "hermes/fix-next-15.5.30"
    assert '"next": "15.5.29"' in (tmp_path / "package.json").read_text()  # working tree untouched
    assert (tmp_path / "scratch.txt").exists()
    shown = subprocess.run(["git", "-C", str(tmp_path), "show", f"{res['branch']}:package.json"], capture_output=True, text=True).stdout
    assert '"next": "^15.5.30"' in shown
    remotes = subprocess.run(["git", "-C", str(tmp_path), "remote"], capture_output=True, text=True).stdout
    assert remotes.strip() == ""


def test_approve_pip_floor_and_refusals(tmp_path):
    from app.agents.approve import apply_patch_text, create_fix_branch

    assert apply_patch_text("requests>=2.31.0\nnumpy\n", {"type": "pip-floor", "package": "requests", "version": "2.33.0"}) == "requests>=2.33.0\nnumpy\n"
    assert create_fix_branch(tmp_path, {"id": "x"})["ok"] is False
    assert "not a git repository" in create_fix_branch(tmp_path, {"id": "x", "patch": {"type": "pip-floor", "file": "r.txt", "package": "a", "version": "1"}})["error"]


def test_ask_is_grounded_and_cites(tmp_path):
    from app.agents.ask import ask
    from app.agents.store import AgentStore

    s = AgentStore(tmp_path / "a.db")
    s.save_dossier("civic", {"project_name": "civic", "summary": "Pothole reports with photo evidence", "infra": ["Next.js"],
                             "capabilities": [{"text": "data model on postgresql: Issue"}]}, "r1")
    s.save_cards("civic", "r1", [{"id": "k1", "project": "civic", "severity": "critical", "headline": "next-auth@4.24.14",
                                  "your_project": "civic ships next-auth", "found": "Auth.js homoglyph bypass",
                                  "why_it_matters": "login", "do_this": "run npm audit fix"}])
    out = ask(s, "is next-auth safe in civic?")
    assert "k1" in out["citations"] and out["produced_by"] == "rules"
    assert ask(s, "zzqq unrelated")["citations"] == []


def test_daily_run_all_offline_builds_brief(tmp_path, monkeypatch):
    import app.agents.daily as daily

    proj = tmp_path / "proj"
    proj.mkdir()
    (proj / "README.md").write_text("# P\n\nA small planner for study groups.\n", encoding="utf-8")
    (proj / "requirements.txt").write_text("requests==2.31.0\n", encoding="utf-8")
    monkeypatch.setattr(daily, "notify_n8n", lambda brief, **k: False)
    res = daily.run_all(db_path=None, agents_db=tmp_path / "a.db", cache_db=tmp_path / "c.db", use_network=False,
                        projects=[("proj", str(proj))])
    b = res["brief"]
    assert b["projects"][0]["project"] == "proj" and len(b["do_today"]) <= 3
    from app.agents.store import AgentStore

    s = AgentStore(tmp_path / "a.db")
    assert s.get_run(res["batch_id"])["status"] == "completed"
    charts = {c["id"] for c in s.charts_for("*")}
    assert {"health:heatmap", "radar"} <= charts
    assert s.latest_brief()["date"] == b["date"]


def test_code_snippets_switch_blocks_llm(monkeypatch):
    class Boom:
        def available(self):
            return True

        def structured(self, *a, **k):
            raise AssertionError("must not call")

    monkeypatch.setenv("HERMES_LLM_CODE_SNIPPETS", "0")
    out = synthesize({"repo_hash": "x", "summary": "s", "capabilities": [{"text": "a", "source": "b"}]}, Boom())
    assert out["produced_by"] == "cartographer:deterministic"
