"""Benchmark scoring: OSV version-range check and summary maths (offline)."""
from eval.bench.run_bench import _affected, key_for, summarize


def test_osv_range_check():
    det = {"affected": [{"package": {"name": "gitpython"}, "ranges": [{"type": "ECOSYSTEM", "events": [{"introduced": "0"}, {"fixed": "3.1.41"}]}]}]}
    assert _affected(det, "GitPython", "3.1.30") is True
    assert _affected(det, "gitpython", "3.1.46") is False
    assert _affected({"affected": [{"package": {"name": "x"}, "versions": ["1.0"]}]}, "x", "1.0") is True
    assert _affected({"affected": []}, "x", "1.0") is None
    open_ended = {"affected": [{"package": {"name": "x"}, "ranges": [{"type": "SEMVER", "events": [{"introduced": "2.0.0"}]}]}]}
    assert _affected(open_ended, "x", "2.1.0") is True and _affected(open_ended, "x", "1.9.0") is False


def test_summary_precision_and_humans_win():
    card = {"kind": "security", "items": [{"package": "a", "version": "1"}]}
    k = key_for("o/r", card)
    results = [{"repo": "o/r", "security": 2, "dev_only": 1, "seconds": 3.0, "reach": {"called": 1, "not_called": 0, "unknown": 0},
                "findings": [{"key": k, "severity": "critical"}, {"key": "other", "severity": "plan"}], "proofs": [{"verdict": "Safe to merge"}]}]
    s = summarize(results, {k: {"key": k, "true_problem": True, "labelled_by": "human"}})
    assert s["urgent_precision"] == 1.0 and s["build_only_share"] == 0.5 and s["human_labelled"] == 1 and s["proofs"]["Safe to merge"] == 1


def test_resume_redoes_only_rows_stopped_by_the_ai_limit():
    from eval.bench.run_bench import hit_ai_limit, merge_rows

    row = lambda repo, reason, note="", verdict="Review needed": {"repo": repo, "proofs": [{"verdict": verdict, "reason": reason, "ai_note": note}]}  # noqa: E731
    before = [row("a/a", "x, and gemini has no free use left today."), row("b/b", "fine", verdict="Safe to merge"), row("c/c", "x", "No test was written: openrouter is busy (too many calls a minute).")]
    assert [hit_ai_limit(r) for r in before] == [True, False, True]
    again = [row("a/a", "It broke", verdict="Breaks tests"), row("c/c", "openrouter is busy (too many calls a minute)")]
    out = merge_rows(before, again)
    assert out[0]["proofs"][0]["verdict"] == "Breaks tests" and out[1:] == before[1:]  # a bad verdict counts too; a second miss changes nothing
    assert merge_rows(before, [{"repo": "a/a", "error": "could not fetch"}]) == before


def test_a_package_the_code_never_uses_is_not_blamed_on_a_missing_key():
    from types import SimpleNamespace

    from app.agents.proof import Agent

    a = SimpleNamespace(package="left-pad", client=None, ai_note="")
    assert Agent._write_tests(a, None, [], "1", "2") == {} and "never uses left-pad directly" in a.ai_note
