"""Matchmaker: both sides named, junk rejected, deterministic radar, matrix."""
from app.agents import matchmaker as mm

DOSSIER = {
    "project_name": "civic",
    "summary": "Citizens report potholes with signed photo evidence; AI checks every repair against the original photo and a public ledger tracks agencies.",
    "capabilities": [
        {"text": "Citizens sign photo evidence on their phones", "status": "readme"},
        {"text": "/api/issues API (12 handlers: GET /api/issues)", "status": "code"},
    ],
    "infra": ["Next.js", "Prisma ORM", "Postgres"],
    "dependencies": [{"name": "next"}, {"name": "prisma"}],
}


def _c(i, text, kind="projects"):
    return mm.Candidate(id=i, name=i, url=f"https://github.com/x/{i}", source="github", text=text, kind=kind)


def test_route_words_and_junk_do_not_match():
    junk = _c("helloy-word", "helloy-word. releases fixed refresh for enterprise repositories GET POST DELETE handlers issue types actions")
    good = _c("fixmystreet", "fixmystreet. Citizens report potholes and street issues with photo evidence; agencies respond and a public ledger shows repair status.")
    scored = mm.score_candidates(DOSSIER, [junk, good])
    names = [m.candidate.name for m in scored]
    assert "fixmystreet" in names
    assert "helloy-word" not in names


def test_every_match_names_both_sides_and_rules_judge():
    good = _c("fixmystreet", "fixmystreet. Citizens report potholes and street issues with photo evidence; agencies respond and a public ledger shows repair status.")
    scored = mm.score_candidates(DOSSIER, [good])
    accepted, rejected = mm.judge(scored, DOSSIER, client=None, min_rules_score=0.1)
    m = accepted[0]
    assert m.your_side and m.their_side and len(m.shared) >= 3
    assert m.reason.startswith("Both mention")
    entries = mm.radar_entries(accepted)
    assert entries[0]["ring"] in ("trial", "assess") and entries[0]["reason"]
    matrix = mm.comparison_matrix(DOSSIER, accepted)
    assert matrix["columns"][0] == "civic" and matrix["rows"]


def test_search_queries_use_domain_words_not_routes():
    qs = mm.search_queries(DOSSIER)
    assert qs and all("handlers" not in q and "get" not in q.split() for q in qs)


def test_llm_judge_rejects_with_reason():
    class FakeClient:
        def available(self):
            return True

        def structured(self, task, prompt, cls, **kw):
            return cls(judgements=[{"candidate_id": "fixmystreet", "relevant": False, "reason": "different domain"}]), "fake"

    good = _c("fixmystreet", "fixmystreet. Citizens report potholes and street issues with photo evidence; agencies respond and a public ledger shows repair status.")
    accepted, rejected = mm.judge(mm.score_candidates(DOSSIER, [good]), DOSSIER, client=FakeClient())
    assert accepted == [] and rejected[0]["reason"] == "different domain"
