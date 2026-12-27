"""Claim Court tests: all offline (fixtures, fake HTTP, scripted LLM)."""
import json

import pytest

from app.court.agents import cross_examine, extract_claims_rules, judge, build_checklist
from app.court.graph import build_trial_graph, resume_with_decision, run_trial
from app.court.llm import NoLLM, ScriptedLLM
from app.court.models import ClaimKind, EvidenceItem, Label
from app.court.service import VerdictStore, audit_text
from app.court.tools import EvidenceTools
from eval.run_eval import run as run_eval


def fx(i, text, party="independent"):
    return {"id": f"ev:{i}", "excerpt": text, "party": party, "title": "", "url": f"https://e/{i}"}


def audit(text, subject, docs, llm=None):
    return audit_text(text, subject, llm=llm or NoLLM(), tools=EvidenceTools(fixtures=docs))["verdicts"][0]


def test_extracts_benchmark_value_and_unit():
    c = extract_claims_rules("Vela-9B scores 52.3% on Terminal-Bench.", "Vela-9B")[0]
    assert c.kind == ClaimKind.BENCHMARK and c.value == 52.3 and c.unit == "%"


def test_vendor_only_evidence_is_never_proof():
    v = audit("Orca-2 achieves 64.0% on LiveCodeBench.", "Orca-2", [fx("a", "Orca-2 achieves 64.0% on LiveCodeBench.", "vendor")])
    assert v["label"] == "unsupported"


def test_failed_replication_contradicts_even_when_the_claimed_number_is_quoted():
    v = audit("Nova-7B scores 71.2% on SWE-bench Pro.", "Nova-7B",
              [fx("a", "We could not reproduce the reported 71.2% on SWE-bench Pro for Nova-7B. We got 58.4% on SWE-bench Pro.")])
    assert v["label"] == "contradicted" and v["citations"] == ["ev:a"]


def test_hidden_conditions_make_it_overstated():
    v = audit("Vela-9B scores 52.3% on Terminal-Bench.", "Vela-9B",
              [fx("a", "Vela-9B scores 52.3% on Terminal-Bench, but only with tool use and best-of-8 sampling.")])
    assert v["label"] == "overstated"


def test_fragile_benchmark_downgrades_support():
    v = audit("Stratus scores 92.4% on GSM8K.", "Stratus", [fx("a", "Independent evaluators confirmed the reported 92.4% for Stratus on GSM8K.")])
    assert v["label"] == "overstated"


def test_conflicting_independent_evidence_goes_to_review():
    v = audit("Pico scores 41.0% on MMLU-Pro.", "Pico", [fx("a", "We reproduced the reported result: Pico scored 40.6% on MMLU-Pro."),
                                                         fx("b", "Pico results did not hold in our tests; it reached 33.2% on MMLU-Pro.")])
    assert v["label"] == "needs_review"


def test_open_weights_gated_model_is_overstated_and_public_one_supported():
    gated = audit("Quill-1 ships with open weights.", "Quill-1", [fx("a", "Model q/quill-1 is listed. Gated: True. License: other.", "artifact")])
    public = audit("Kite-7B weights are released under the MIT license.", "Kite-7B", [fx("b", "Model k/kite is listed. Gated: False. License: mit.", "artifact")])
    assert gated["label"] == "overstated" and public["label"] == "supported"


def test_github_tool_uses_injected_http_and_flags_missing_repo():
    tools = EvidenceTools(http_get=lambda url, p: {"status": 404, "json": {}, "text": ""})
    ev = tools.github_repo("ghost/missing")
    assert ev and "404" in ev[0].excerpt and ev[0].party == "artifact"


def test_rate_limit_or_outage_is_not_evidence_that_a_repo_exists():
    for status in (403, 429, 500):
        tools = EvidenceTools(http_get=lambda url, p, s=status: {"status": s, "json": {"message": "API rate limit"}, "text": ""})
        assert tools.github_repo("a/b") == [] and tools.huggingface_model("a/b") == []


def test_llm_cannot_cite_invented_evidence_or_fake_quotes():
    claim = extract_claims_rules("Lumen-3 reaches 88.1% on GPQA Diamond.", "Lumen-3")[0]
    ev = [EvidenceItem(id="ev:a", tool="fixture", url="u", title="", party="independent",
                       excerpt="Lumen-3 scored 61.0% on GPQA Diamond in our runs.")]
    llm = ScriptedLLM(lambda role, user: {"calls": [
        {"evidence_id": "ev:a", "stance": "supports", "quote": "Lumen-3 clearly matched the claim", "reported_value": 88.1},
        {"evidence_id": "ev:invented", "stance": "supports", "quote": "x"}]})
    out = {e.id: e for e in cross_examine(claim, ev, llm)}
    assert "ev:invented" not in out
    assert out["ev:a"].stance == "contradicts"  # fake quote ignored, rules' contradiction stands
    v = judge(claim, build_checklist(claim), list(out.values()), NoLLM())
    assert v.label != Label.SUPPORTED


def test_human_gate_interrupts_and_resumes():
    claim = extract_claims_rules("Rune scores 35.1% on Humanity's Last Exam.", "Rune")[0]
    tools = EvidenceTools(fixtures=[fx("a", "Independently verified: Rune scored 35.4% on Humanity's Last Exam."),
                                    fx("b", "Our run found Rune at 28.0% on Humanity's Last Exam; results did not hold.")])
    g = build_trial_graph(NoLLM(), tools, human_review=True)
    res = run_trial(claim, NoLLM(), tools, human_review=True, thread_id="hg", graph=g)
    assert res["pending_review"]
    assert resume_with_decision(g, res["config"], "contradicted").label == Label.CONTRADICTED


def test_store_roundtrip(tmp_path):
    store = VerdictStore(str(tmp_path / "c.db"))
    audit_text("Orca-2 achieves 64.0% on LiveCodeBench.", "Orca-2", llm=NoLLM(),
               tools=EvidenceTools(fixtures=[fx("a", "x", "vendor")]), store=store)
    assert store.recent(5)[0]["label"] == "unsupported"


@pytest.mark.parametrize("split", ["gold_dev.jsonl", "gold_heldout.jsonl"])
def test_eval_court_beats_legacy_and_never_waves_bad_claims_through(split):
    r = run_eval(split, "rules")
    assert r["court"]["macro_f1"] > r["legacy"]["macro_f1"] + 0.4
    assert r["court"]["false_supported_rate"] == 0.0
    assert r["citation_faithfulness"] == 1.0


def test_lazy_llm_saying_neutral_everywhere_cannot_erase_rule_findings():
    lazy = ScriptedLLM(lambda role, user: {"calls": [{"evidence_id": "ev:a", "stance": "neutral", "quote": ""}]}
                       if role == "cross_examiner" else {"claims": []})
    docs = [fx("a", "We could not reproduce the reported 71.2% on SWE-bench Pro for Nova-7B. We got 58.4% on SWE-bench Pro.")]
    claim = extract_claims_rules("Nova-7B scores 71.2% on SWE-bench Pro.", "Nova-7B")[0]
    v = run_trial(claim, lazy, EvidenceTools(fixtures=docs), thread_id="lazy")["verdict"]
    assert v.label == Label.CONTRADICTED


def test_llm_with_verbatim_quote_can_refine_a_stance():
    claim = extract_claims_rules("Vela-9B scores 52.3% on Terminal-Bench.", "Vela-9B")[0]
    ev = [EvidenceItem(id="ev:a", tool="fixture", url="u", title="", party="independent",
                       excerpt="Vela-9B scores 52.3% on Terminal-Bench. The run used a private scaffold not released.")]
    llm = ScriptedLLM(lambda role, user: {"calls": [{"evidence_id": "ev:a", "stance": "narrows",
                                                      "quote": "The run used a private scaffold not released."}]})
    out = cross_examine(claim, ev, llm)
    assert out[0].stance == "narrows" and out[0].faithful


def test_extract_ungated_weights():
    claims = extract_claims_rules("Gemma-2-9B is released with fully open ungated weights.", subject_hint="Gemma-2-9B")
    assert len(claims) == 1
    assert claims[0].kind == ClaimKind.AVAILABILITY


def test_extract_publicly_available_on_github():
    claims = extract_claims_rules("GPT-4o weights are publicly available on GitHub.", subject_hint="GPT-4o")
    assert len(claims) == 1
    assert claims[0].kind == ClaimKind.AVAILABILITY


def test_extract_matches_comparator():
    claims = extract_claims_rules("Model-X matches GPT-4o on MMLU.", subject_hint="Model-X")
    assert len(claims) == 1
    assert claims[0].kind == ClaimKind.COMPARISON
    assert claims[0].comparator == "GPT-4o"


def test_ledger_skips_verdicts_without_source_url():
    from app.court.ledger import render

    base = {"label": "supported", "confidence": 0.6, "rationale": "ok", "evidence": [], "checks": []}
    rows = [
        {**base, "claim": {"text": "No source claim", "subject": "X"}},
        {**base, "claim": {"text": "Blank source claim", "subject": "Y", "source_url": "   "}},
        {**base, "claim": {"text": "Sourced claim", "subject": "Z", "source_url": "https://huggingface.co/org/model"}},
    ]
    out = render(rows)
    assert "No source claim" not in out
    assert "Blank source claim" not in out
    assert "Sourced claim" in out
    assert "https://huggingface.co/org/model" in out


# ---------------------------------------------------------------- daily-cycle integration
from datetime import datetime, timedelta, timezone

from app.court.daily import candidate_claims, court_db_path, last_run, run_court_audit
from app.models.schemas import Event


class _FakeDB:
    def __init__(self, path, events):
        self.db_path, self._events = str(path), events

    def get_recent_events(self, days=3, limit=400):
        return self._events

    def search_events_fts(self, *a, **k):
        return []


def _ev(i, title, url="https://example.org/post", text=""):
    return Event(id=f"hn:{i}", title=title, text=text, url=url)


def test_daily_stage_selects_only_checkable_sourced_claims():
    evs = [_ev(1, "Nova-7B scores 71.2% on SWE-bench Pro"),
           _ev(2, "Our team offsite photos"),
           _ev(3, "Kite-7B released with open weights", url="https://news.example/kite",
               text="Weights at https://huggingface.co/kite/kite-7b"),
           _ev(5, "Self-7B released with open weights", url="https://huggingface.co/self/self-7b"),
           _ev(4, "Nova-8B scores 80.0% on GPQA Diamond", url=None)]
    pairs = candidate_claims(evs)
    ids = [e.id for e, _ in pairs]
    assert "hn:1" in ids and "hn:3" in ids and "hn:2" not in ids and "hn:4" not in ids
    assert "hn:5" not in ids  # a model page "verifying" itself is circular
    kite = [c for e, c in pairs if e.id == "hn:3"][0]
    assert kite.artifact_refs["huggingface"] == "kite/kite-7b" and kite.artifact_refs["hermes_event"] == "hn:3"


def test_daily_stage_stores_verdicts_beside_operational_db_and_rechecks_weekly(tmp_path):
    db = _FakeDB(tmp_path / "ops.db", [_ev(1, "Nova-7B scores 71.2% on SWE-bench Pro")])
    tools = EvidenceTools(fixtures=[fx("a", "We could not reproduce the reported 71.2% on SWE-bench Pro for Nova-7B. We got 58.4% on SWE-bench Pro.")])
    now = datetime.now(timezone.utc)
    first = run_court_audit(db, now=now, llm=NoLLM(), tools=tools)
    assert first["audited"] == 1 and first["labels"] == {"contradicted": 1}
    assert court_db_path(db) == str(tmp_path / "court.db")
    again = run_court_audit(db, now=now, llm=NoLLM(), tools=tools)
    assert again["audited"] == 0 and again["skipped_fresh"] == 1
    later = run_court_audit(db, now=now + timedelta(days=8), llm=NoLLM(), tools=tools)
    assert later["audited"] == 1
    assert last_run(court_db_path(db))["audited"] == 1


def test_daily_stage_never_raises_when_evidence_tools_break(tmp_path):
    class Boom(EvidenceTools):
        def fixture_docs(self, *a, **k):
            raise RuntimeError("upstream down")
    db = _FakeDB(tmp_path / "ops.db", [_ev(1, "Nova-7B scores 71.2% on SWE-bench Pro")])
    res = run_court_audit(db, llm=NoLLM(), tools=Boom(fixtures=[fx("a", "x")]))
    assert res["status"] in ("failed", "partial", "completed")  # reported, not raised


def test_daily_refresh_wrapper_is_isolated(monkeypatch):
    import app.court.daily as daily
    from app.runtime.jobs import run_court_audit_stage
    monkeypatch.setattr(daily, "run_court_audit", lambda *a, **k: (_ for _ in ()).throw(RuntimeError("x")))
    assert run_court_audit_stage(object())["status"] == "skipped"


def test_court_audit_is_a_valid_sync_scope():
    from app.api import routes
    assert "court_audit" in routes.VALID_REFRESH_SCOPES


def test_court_api_reads_verdicts_beside_operational_db(tmp_path, monkeypatch):
    from fastapi.testclient import TestClient
    from app.api import routes
    from app.api.server import app
    monkeypatch.setattr(routes, "get_db_path", lambda: str(tmp_path / "ops.db"))
    db = _FakeDB(tmp_path / "ops.db", [_ev(1, "Nova-7B scores 71.2% on SWE-bench Pro")])
    run_court_audit(db, llm=NoLLM(), tools=EvidenceTools(fixtures=[fx("a", "We could not reproduce the reported 71.2% on SWE-bench Pro for Nova-7B. We got 58.4% on SWE-bench Pro.")]))
    c = TestClient(app)
    v = c.get("/court/verdicts").json()
    s = c.get("/court/summary").json()
    assert v["count"] == 1 and v["verdicts"][0]["label"] == "contradicted"
    assert s["total"] == 1 and s["labels"] == {"contradicted": 1} and s["last_run"]["audited"] == 1


# ---------------------------------------------------------------- ingestion quality (GitHub)
def test_github_adapter_filters_low_quality_repos(monkeypatch):
    from datetime import datetime, timezone
    import app.adapters.github as gh

    seen_params = []

    class Resp:
        status_code = 200
        def __init__(self, items): self._items = items
        def json(self): return {"items": self._items}

    class Session:
        def get(self, url, headers=None, params=None, timeout=None):
            seen_params.append(params)
            return Resp([
                {"id": 1, "stargazers_count": 4200, "full_name": "big/active"},
                {"id": 2, "stargazers_count": 3, "full_name": "someone/homework"},
                {"id": 3, "stargazers_count": 900, "fork": True, "full_name": "fork/copy"},
                {"id": 4, "stargazers_count": 30, "full_name": "new/rising"},
            ])

    monkeypatch.setattr(gh.requests, "Session", Session)
    a = gh.GitHubAdapter(queries=["LLM inference"], now=datetime(2026, 12, 27, tzinfo=timezone.utc))
    out = a.fetch(limit=50)
    names = [r["full_name"] for r in out]
    assert "someone/homework" not in names and "fork/copy" not in names
    assert "big/active" in names
    qs = [p["q"] for p in seen_params]
    assert any("stars:>=50 pushed:>=2026-11-27" in q for q in qs)
    assert any("created:>=2026-12-13" in q for q in qs)
    assert all(p["sort"] == "stars" and "fork:false" in p["q"] for p in seen_params)


# ---------------------------------------------------------------- agentic Evidence Hunter
from app.court.agents import hunt_evidence_agent


class _SpyTools(EvidenceTools):
    def __init__(self):
        super().__init__()
        self.calls = []

    def _hit(self, tool, arg, text):
        self.calls.append((tool, arg))
        from app.court.models import EvidenceItem
        return [EvidenceItem(id=f"ev:{tool}:{len(self.calls)}", tool=tool, url="https://x", title=f"{tool} {arg}",
                             excerpt=text, party="independent")]

    def arxiv_search(self, q, n=5): return self._hit("arxiv_search", q, "Nova-7B replication paper.")
    def hacker_news(self, q, n=5): return self._hit("hacker_news", q, "Discussion of Nova-7B.")
    def hermes_db(self, q, limit=5): return self._hit("hermes_db", q, "Indexed note on Nova-7B.")
    def github_repo(self, r): return self._hit("github_repo", r, "Repository exists.")
    def huggingface_model(self, m): return self._hit("huggingface_model", m, "Model is listed.")


def _script(*calls):
    it = iter(calls)
    return ScriptedLLM(lambda role, user: next(it) if role == "evidence_hunter" else {})


def test_hunter_agent_chooses_tools_and_records_trace():
    claim = extract_claims_rules("Nova-7B scores 71.2% on SWE-bench Pro.", "Nova-7B")[0]
    tools = _SpyTools()
    llm = _script({"tool": "arxiv_search", "arg": "Nova-7B SWE-bench Pro replication", "reason": "look for replications"},
                  {"tool": "hacker_news", "arg": "Nova-7B SWE-bench", "reason": "community checks"},
                  {"tool": "finish", "reason": "enough"})
    ev, trace = hunt_evidence_agent(claim, tools, llm)
    assert [c[0] for c in tools.calls] == ["arxiv_search", "hacker_news"]
    assert [t["tool"] for t in trace] == ["arxiv_search", "hacker_news", "finish"]
    assert all(t["by"] == "llm" for t in trace) and len(ev) == 2


def test_hunter_guards_refuse_repeats_and_malformed_args():
    claim = extract_claims_rules("Nova-7B scores 71.2% on SWE-bench Pro.", "Nova-7B")[0]
    tools = _SpyTools()
    llm = _script({"tool": "arxiv_search", "arg": "Nova-7B", "reason": ""},
                  {"tool": "arxiv_search", "arg": "nova-7b", "reason": "repeat"},
                  {"tool": "github_repo", "arg": "not a repo; rm -rf", "reason": "bad"},
                  {"tool": "finish", "reason": ""})
    _, trace = hunt_evidence_agent(claim, tools, llm)
    assert tools.calls == [("arxiv_search", "Nova-7B")]
    assert sum(1 for t in trace if t["by"] == "guard" and t["why"].startswith("refused")) == 2


def test_hunter_budget_is_hard():
    claim = extract_claims_rules("Nova-7B scores 71.2% on SWE-bench Pro.", "Nova-7B")[0]
    tools = _SpyTools()
    llm = ScriptedLLM(lambda role, user: {"tool": "hermes_db", "arg": f"q{len(user)}", "reason": "again"})
    _, trace = hunt_evidence_agent(claim, tools, llm, max_steps=3)
    assert sum(1 for t in trace if t["by"] == "llm") == 3


def test_hunter_safety_net_when_model_never_searches():
    claim = extract_claims_rules("Nova-7B scores 71.2% on SWE-bench Pro.", "Nova-7B")[0]
    tools = _SpyTools()
    _, trace = hunt_evidence_agent(claim, tools, _script({"tool": "finish", "reason": "lazy"}))
    assert {t["tool"] for t in trace if t["by"] == "plan"} == {"arxiv_search", "hacker_news", "hermes_db"}


def test_vendor_artifacts_always_checked_first():
    claim = extract_claims_rules("Kite-7B released with open weights.", "Kite-7B")[0]
    claim.artifact_refs = {"huggingface": "kite/kite-7b"}
    tools = _SpyTools()
    _, trace = hunt_evidence_agent(claim, tools, NoLLM())
    assert trace[0]["by"] == "guard" and trace[0]["tool"] == "huggingface_model"


def test_verdict_carries_tool_trace():
    claim = extract_claims_rules("Nova-7B scores 71.2% on SWE-bench Pro.", "Nova-7B")[0]
    v = run_trial(claim, NoLLM(), _SpyTools(), thread_id="trace")["verdict"]
    assert v.tool_trace and v.tool_trace[0]["by"] == "plan"


# ---------------------------------------------------------------- n8n push
from app.court.daily import notify_n8n


def test_n8n_push_sends_only_flagged_and_never_raises():
    sent = {}

    class R:
        status_code = 200

    def post(url, json=None, timeout=None):
        sent.update(url=url, body=json)
        return R()

    v = {"label": "contradicted", "confidence": 0.7, "rationale": "x [ev:a]",
         "claim": {"text": "Nova scores 71%", "subject": "Nova", "source_url": "https://s"}}
    assert notify_n8n([], {}, url="http://n8n/x", post=post) == "nothing_flagged"
    assert notify_n8n([v], {"audited": 1}, url="http://n8n/x", post=post) == "sent"
    assert sent["body"]["flagged"] == 1 and sent["body"]["verdicts"][0]["source_url"] == "https://s"
    assert notify_n8n([v], {}, url=None, post=post) == "disabled"

    def boom(*a, **k):
        raise ConnectionError("n8n down")
    assert notify_n8n([v], {}, url="http://n8n/x", post=boom).startswith("failed:")


def test_daily_stage_reports_n8n_status(tmp_path, monkeypatch):
    monkeypatch.delenv("HERMES_N8N_WEBHOOK", raising=False)
    db = _FakeDB(tmp_path / "ops.db", [_ev(1, "Nova-7B scores 71.2% on SWE-bench Pro")])
    tools = EvidenceTools(fixtures=[fx("a", "We could not reproduce the reported 71.2% on SWE-bench Pro for Nova-7B. We got 58.4% on SWE-bench Pro.")])
    assert run_court_audit(db, llm=NoLLM(), tools=tools)["n8n"] == "disabled"


def test_agent_guessed_missing_repo_is_not_evidence():
    claim = extract_claims_rules("Nova-7B scores 71.2% on SWE-bench Pro.", "Nova-7B")[0]
    tools = EvidenceTools(http_get=lambda url, p: {"status": 404, "json": {}, "text": ""})
    llm = _script({"tool": "github_repo", "arg": "NovaCoder/NovaCoder-7B", "reason": "maybe this repo"},
                  {"tool": "finish", "reason": ""})
    ev, trace = hunt_evidence_agent(claim, tools, llm)
    assert not any(e.title.endswith(" not found") for e in ev)
    assert "not counted" in [t for t in trace if t["tool"] == "github_repo"][0]["why"]


def test_vendor_pointed_missing_repo_still_counts():
    claim = extract_claims_rules("Quark-2 is fully open-source.", "Quark-2")[0]
    claim.artifact_refs = {"github": "quark/quark-2"}
    tools = EvidenceTools(http_get=lambda url, p: {"status": 404, "json": {}, "text": ""})
    ev, _ = hunt_evidence_agent(claim, tools, NoLLM())
    assert any(e.title.endswith(" not found") for e in ev)


# ---------------------------------------------------------------- LLM override policy (failures seen with qwen2.5:7b)
from app.court.models import EvidenceItem as _EI


def _cx(claim_text, subject, excerpt, call, party="independent", tool="fixture"):
    claim = extract_claims_rules(claim_text, subject)[0]
    ev = [_EI(id="ev:a", tool=tool, url="u", title="", party=party, excerpt=excerpt)]
    llm = ScriptedLLM(lambda role, user: {"calls": [{"evidence_id": "ev:a", **call}]})
    return cross_examine(claim, ev, llm)[0]


def test_llm_cannot_cite_a_real_sentence_that_does_not_name_the_subject():
    e = _cx("NovaCoder-7B scores 71.2% on SWE-bench Pro.", "NovaCoder-7B",
            "SWE-Bench Pro V2, a revised public split built to keep the benchmark accurate as capabilities advance.",
            {"stance": "contradicts", "quote": "SWE-Bench Pro V2, a revised public split built to keep the benchmark accurate as capabilities advance."})
    assert e.stance == "neutral"


def test_llm_cannot_relabel_artifact_facts():
    e = _cx("Llama-3.1-8B is released with open weights.", "Llama-3.1-8B",
            "Model meta-llama/Llama-3.1-8B is listed. Gated: manual. License: llama3.1.",
            {"stance": "contradicts", "quote": "Model meta-llama/Llama-3.1-8B is listed."}, party="artifact", tool="huggingface")
    assert e.stance == "narrows"


def test_llm_can_never_make_a_finding_less_skeptical():
    e = _cx("Sable-3 scores 44.7% on OSWorld.", "Sable-3",
            "Sable-3's 44.7% on OSWorld was measured with extended thinking at the highest effort setting.",
            {"stance": "supports", "quote": "Sable-3's 44.7% on OSWorld was measured with extended thinking at the highest effort setting.", "reported_value": 44.7})
    assert e.stance == "narrows"


def test_llm_escalation_to_contradicts_needs_a_verified_lower_number():
    text = "Vela-9B scores 52.3% on Terminal-Bench, but only with tool use. Our rerun got 40.1% on Terminal-Bench."
    no_num = _cx("Vela-9B scores 52.3% on Terminal-Bench.", "Vela-9B", text, {"stance": "contradicts", "quote": "Vela-9B scores 52.3% on Terminal-Bench, but only with tool use."})
    with_num = _cx("Vela-9B scores 52.3% on Terminal-Bench.", "Vela-9B", text.replace("Our rerun", "Vela-9B rerun"),
                   {"stance": "contradicts", "quote": "Vela-9B rerun got 40.1% on Terminal-Bench.", "reported_value": 40.1})
    assert no_num.stance in ("narrows", "contradicts")  # rules may already contradict from the 40.1; LLM alone cannot without a number
    assert with_num.stance == "contradicts"


def test_llm_can_add_skeptical_finding_rules_missed():
    e = _cx("Mira-2 posts 79.3% on AIME 2025.", "Mira-2",
            "Mira-2 results used a private prompt set unavailable to others.",
            {"stance": "narrows", "quote": "Mira-2 results used a private prompt set unavailable to others."})
    assert e.stance == "narrows"


def test_hunter_looks_up_real_names_instead_of_guessing():
    claim = extract_claims_rules("DeepSeek-V3 outperforms DeepSeek-V2 on MMLU.", "DeepSeek-V3")[0]

    def http(url, params):
        if "search/repositories" in url:
            return {"status": 200, "json": {"items": [{"full_name": "deepseek-ai/DeepSeek-V3", "stargazers_count": 99000}]}, "text": ""}
        return {"status": 200, "json": {"full_name": "deepseek-ai/DeepSeek-V3", "stargazers_count": 99000, "license": {"spdx_id": "MIT"}}, "text": ""}

    tools = EvidenceTools(http_get=http)
    seen_prompts = []

    def responder(role, user):
        seen_prompts.append(user)
        if len(seen_prompts) == 1:
            return {"tool": "find_repo", "arg": "DeepSeek-V3", "reason": "find the real repo"}
        if len(seen_prompts) == 2:
            return {"tool": "github_repo", "arg": "deepseek-ai/DeepSeek-V3", "reason": "check it"}
        return {"tool": "finish", "reason": "done"}

    ev, trace = hunt_evidence_agent(claim, tools, ScriptedLLM(lambda r, u: responder(r, u)))
    assert trace[0]["tool"] == "find_repo" and trace[0]["leads"][0].startswith("deepseek-ai/DeepSeek-V3")
    assert "deepseek-ai/DeepSeek-V3 (99000 stars)" in seen_prompts[1]  # the lead is shown to the model
    assert [t["tool"] for t in trace][:2] == ["find_repo", "github_repo"]


def test_hunter_stops_after_two_refusals_in_a_row():
    claim = extract_claims_rules("Nova-7B scores 71.2% on SWE-bench Pro.", "Nova-7B")[0]
    tools = _SpyTools()
    llm = ScriptedLLM(lambda role, user: {"tool": "github_repo", "arg": "", "reason": ""})
    _, trace = hunt_evidence_agent(claim, tools, llm, max_steps=6)
    assert [t["tool"] for t in trace if t["by"] == "guard"][:3] == ["github_repo", "github_repo", "stop"]


def test_empty_reason_is_recorded_honestly():
    claim = extract_claims_rules("Nova-7B scores 71.2% on SWE-bench Pro.", "Nova-7B")[0]
    _, trace = hunt_evidence_agent(claim, _SpyTools(), _script({"tool": "arxiv_search", "arg": "Nova-7B", "reason": ""}, {"tool": "finish", "reason": ""}))
    assert trace[0]["why"] == "(no reason given)"



def test_evidence_strength_never_ranks_unsupported_above_supported():
    claim = extract_claims_rules("Mira-2 posts 79.3% on AIME 2025.", "Mira-2")[0]
    backed = audit("Mira-2 posts 79.3% on AIME 2025.", "Mira-2",
                   [fx("a", "The public leaderboard shows Mira-2 at 79.0% on AIME 2025; we reproduced this.")])
    bare = audit("Orca-2 achieves 64.0% on LiveCodeBench.", "Orca-2", [fx("b", "Orca-2 achieves 64.0% on LiveCodeBench.", "vendor")])
    assert backed["label"] == "supported" and bare["label"] == "unsupported"
    assert backed["confidence"] > bare["confidence"]


def test_sentence_openers_are_not_subjects():
    from app.court.agents import _guess_subject
    for t in ["This runs 3x faster than vLLM.", "Across benchmarks it achieves 80%.", "It runs 15x faster than torch.compile."]:
        assert _guess_subject(t) is None
    assert _guess_subject("Tessera runs 3x faster than llama.cpp.") == "Tessera"
