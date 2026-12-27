"""Interpreter: human names from code evidence, architecture, LLM rename guard."""
from app.agents import interpreter
from app.agents.matchmaker import Candidate, Match, clean_text, display_name, radar_entries

DOSSIER = {
    "project_name": "civic", "repo_hash": "h1", "summary": "Citizens report potholes with photo evidence.",
    "infra": ["Next.js", "Prisma ORM", "Postgres", "Gemini client", "Docker"],
    "capabilities": [
        {"text": "web pages (38: /, /accountability, /crew, /desk, ...)", "source": "src/app/page.tsx:1", "status": "code"},
        {"text": "/api/issues API (12 handlers: GET /api/issues/[id]/analyst, POST /api/issues/[id]/vote, ...)", "source": "src/app/api/issues/route.ts:10", "status": "code"},
        {"text": "/skills endpoints (9 routes: GET /skills/{skill_id}/preview, GET /skills/count, ...)", "source": "api.py:407", "status": "code"},
        {"text": "data model on postgresql: User, StaffInvitation, Issue", "source": "prisma/schema.prisma", "status": "code"},
        {"text": "Auction: teams bid points on lots", "source": "README.md#What", "status": "readme"},
        {"text": "ABTestPlanner: Plans A/B tests.", "source": "a.py:1", "status": "code"},
    ],
}


def test_features_are_human_named_with_evidence_kept_separately():
    out = interpreter.deterministic(DOSSIER)
    names = [f["name"] for f in out["features"]]
    assert "Web app screens" in names and "Issues management" in names and "Skills management" in names
    assert "Stored records" in names and "Auction" in names
    for f in out["features"]:
        assert "/" not in f["name"] and ".py" not in f["name"] and f["evidence"]
    issues = next(f for f in out["features"] if f["name"] == "Issues management")
    assert "vote" in issues["description"] and "12 API actions" in issues["description"]


def test_architecture_layers_and_external_services():
    arch = interpreter.deterministic(DOSSIER)["architecture"]
    labels = {n["label"]: n for n in arch["nodes"]}
    assert labels["People using it"]["layer"] == 0 and labels["Web app (Next.js)"]["layer"] == 1
    assert labels["Postgres"]["kind"] == "data" and labels["Gemini"]["kind"] == "ai"
    assert "Docker" in arch["ops"]
    assert all(not e["evidenced"] for e in arch["edges"])  # single app: inferred, drawn dashed


def test_multi_service_uses_evidenced_component_edges():
    d = {"components": [{"name": "api-gateway", "path": "gw", "kind": "service"}, {"name": "order-service", "path": "orders", "kind": "service"}],
         "edges": [{"src": "api-gateway", "dst": "order-service", "evidence": "gw/application.yml:3 uri: lb://order-service"}], "infra": []}
    arch = interpreter.architecture(d, [])
    assert {n["label"] for n in arch["nodes"]} == {"API gateway", "Order service"}
    assert arch["edges"][0]["label"] == "routes to" and arch["edges"][0]["evidenced"]


def test_llm_rename_is_guarded():
    class Fake:
        def available(self):
            return True

        def structured(self, task, prompt, cls, **kw):
            if cls is interpreter.Verification:
                return cls(checks=[{"id": "F2", "supported": True}, {"id": "F3", "supported": True}]), "groq"
            return cls(summary="A civic repair ledger.", features=[
                {"id": "F2", "name": "Report tracking", "description": "Lets people follow a reported issue."},
                {"id": "F3", "name": "skills_api.py handler", "description": "bad"},
                {"id": "F99", "name": "Invented", "description": "not a real feature"}]), "groq"

    out = interpreter.interpret(DOSSIER, Fake())
    names = [f["name"] for f in out["features"]]
    assert "Report tracking" in names and "skills_api.py handler" not in names and "Invented" not in names
    assert out["produced_by"] == "interpreter:groq" and out["summary"] == "A civic repair ledger."
    assert interpreter.interpret(DOSSIER, Fake(), previous=out) is out  # unchanged repo: no new call


def test_radar_entries_explain_themselves():
    c = Candidate(id="gh:x/fixmystreet", name="x/fixmystreet", url="https://github.com/x/fixmystreet", source="github",
                  text="x/fixmystreet. ![badge](u) **FixMyStreet** lets citizens report potholes 🔥 https://x.io and track repair.")
    m = Match(id="1", project="civic", candidate=c, score=5, shared=["potholes", "repair", "citizens", "report"], your_side=[], their_side=[])
    e = radar_entries([m], {"interpretation": {"features": [{"name": "Repair checks", "description": "checks repair photos"}]}})[0]
    assert e["name"] == "fixmystreet" and e["ring"] == "trial"
    assert "badge" not in e["what"] and "https" not in e["what"] and "🔥" not in e["what"]
    assert e["why"] and e["next_step"] and e["related_feature"] == "Repair checks"
    assert clean_text("**Bold** [link](http://a) text that is long enough to keep.").startswith("Bold link text")
    assert display_name(c) == "fixmystreet"


def test_impact_summary_no_longer_crashes(tmp_path):
    from app.agents.guardian.checks import impact_from_releases

    note = impact_from_releases(tmp_path, "pypi", "lib", "1.0.0", "2.0.0", [{"tag": "v1.5.0", "body": "- Removed `gone`"}], [])
    assert "1 release(s) change 1 API name(s)" in note.summary


def test_hidden_tool_folders_are_not_the_product(tmp_path):
    from app.agents.cartographer import build_dossier

    (tmp_path / ".agent" / "skills" / "x").mkdir(parents=True)
    (tmp_path / ".agent" / "skills" / "x" / "serve.py").write_text("@app.get('/webhook')\ndef w(): pass\n", encoding="utf-8")
    (tmp_path / "main.py").write_text("@app.get('/health')\ndef h(): pass\n", encoding="utf-8")
    d = build_dossier(tmp_path, "p")
    assert not any(".agent" in c.source for c in d.capabilities)


def test_single_key_serves_short_tasks():
    from app.llm.client import LLMClient

    seen = []
    c = LLMClient(env={"OPENROUTER_API_KEY": "k"}, transport=lambda url, *a: (seen.append(url), (200, {"choices": [{"message": {"content": '{"summary": "x", "features": []}'}}]}))[1])
    obj, prov = c.structured("fast", "hi", interpreter.Interpretation)
    assert prov == "openrouter" and "openrouter" in seen[0]
