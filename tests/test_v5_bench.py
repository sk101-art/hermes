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
