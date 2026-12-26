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
