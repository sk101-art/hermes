"""HERMES accuracy benchmark on pinned public repositories.

    python -m eval.bench.run_bench                    # all repos in repos.jsonl, network on
    python -m eval.bench.run_bench --limit 3          # quick check
    python -m eval.bench.run_bench --auto-label       # also re-check every finding against OSV (needs network)
    python -m eval.bench.run_bench --prove 1          # also test up to N fixes per repo in a private copy

Each repo is fetched read-only at its pinned commit into a temp folder (never kept, never modified upstream).
Writes eval/bench/out/results.jsonl, eval/bench/out/summary.json and docs/BENCHMARK.md (plain English).

Labels: eval/bench/labels.jsonl, one line per finding key (see `key_for`):
  {"key": "...", "true_problem": true|false, "exposure_correct": true|false, "reach_correct": true|false|null,
   "labelled_by": "auto-osv" | "human"}
--auto-label fills true_problem from OSV version ranges (labelled_by=auto-osv); humans can override any line.
"""
from __future__ import annotations

import argparse
import json
import shutil
import subprocess
import tempfile
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any, Dict, List, Optional

HERE = Path(__file__).resolve().parent
OUT = HERE / "out"


def key_for(repo: str, card: Dict[str, Any]) -> str:
    pk = ",".join(sorted(f"{i.get('package')}@{i.get('version')}" for i in card.get("items") or []))
    return f"{repo}|{card.get('kind')}|{pk}"


def _call_check(card: Dict[str, Any]) -> Dict[str, Any]:
    v = (card.get("facts") or {}).get("call_check")
    return v if isinstance(v, dict) else {}


def fetch_repo(repo: str, commit: str, dest: Path) -> bool:
    dest.mkdir(parents=True)
    cmds = [["git", "init", "-q"], ["git", "remote", "add", "origin", f"https://github.com/{repo}"],
            ["git", "fetch", "-q", "--depth", "1", "origin", commit], ["git", "checkout", "-q", "FETCH_HEAD"]]
    for c in cmds:
        if subprocess.run(c, cwd=dest, capture_output=True, timeout=600).returncode != 0:
            return False
    return True


def _affected(detail: Dict[str, Any], name: str, version: str) -> Optional[bool]:
    """True/False if OSV's version ranges say ``version`` is affected; None if the record has no usable ranges."""
    from app.agents.scout.maven import _vkey  # same version ordering HERMES uses

    seen_range = False
    for aff in detail.get("affected") or []:
        if (aff.get("package") or {}).get("name", "").lower() != name.lower():
            continue
        if version in (aff.get("versions") or []):
            return True
        for rng in aff.get("ranges") or []:
            if rng.get("type") not in ("ECOSYSTEM", "SEMVER"):
                continue
            seen_range = True
            lo, hit = None, False
            for ev in rng.get("events") or []:
                if "introduced" in ev:
                    lo = ev["introduced"]
                elif "fixed" in ev and lo is not None:
                    if (lo == "0" or _vkey(lo) <= _vkey(version)) and _vkey(version) < _vkey(ev["fixed"]):
                        hit = True
                    lo = None
                elif "last_affected" in ev and lo is not None:
                    if (lo == "0" or _vkey(lo) <= _vkey(version)) and _vkey(version) <= _vkey(ev["last_affected"]):
                        hit = True
                    lo = None
            if lo is not None and (lo == "0" or _vkey(lo) <= _vkey(version)):
                hit = True
            if hit:
                return True
    return False if seen_range else None


def auto_label(repo: str, cards: List[Dict[str, Any]], cache) -> List[Dict[str, Any]]:
    from app.agents.scout.fetcher import fetch_osv_vuln_detail

    labels = []
    for c in cards:
        if c.get("kind") != "security":
            continue
        verdicts = []
        for item in c.get("items") or []:
            for adv in item.get("advisory_ids") or c.get("facts", {}).get("advisory_ids") or []:
                det = fetch_osv_vuln_detail(str(adv), cache=cache)
                if det:
                    verdicts.append(_affected(det, item.get("package", ""), str(item.get("version", ""))))
        known = [v for v in verdicts if v is not None]
        labels.append({"key": key_for(repo, c), "true_problem": (any(known) if known else None),
                       "exposure_correct": None, "reach_correct": None, "labelled_by": "auto-osv",
                       "advisories_checked": len(verdicts)})
    return labels


def _prove_with_ai(prove: Any, dest: Path, card: Dict[str, Any]) -> Dict[str, Any]:
    """The same test, allowed to use the free AI keys for writing tests and repairs."""
    from app.agents.daily import make_client
    from app.agents.store import AgentStore

    st = AgentStore(OUT / "ai.db")
    try:
        return prove(dest, card, client=make_client(st))
    finally:
        st.close()


AI_LIMIT = ("no free use left", "too many calls a minute", "AI limit set in HERMES", "needs an AI key")


def hit_ai_limit(row: Dict[str, Any]) -> bool:
    return any(w in f"{p.get('ai_note') or ''} {p.get('reason') or ''}" for p in row.get("proofs") or [] for w in AI_LIMIT)


def merge_rows(before: List[Dict[str, Any]], again: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """Every old row stays, except where the new try got past the limit (whatever its verdict is)."""
    new = {r["repo"]: r for r in again if "error" not in r and r.get("proofs") and not hit_ai_limit(r)}
    return [new.get(r["repo"], r) for r in before]


def run(limit: Optional[int], network: bool, do_label: bool, prove_n: int, workers: int = 4, only: str = "", ai: bool = False, resume: bool = False) -> Dict[str, Any]:
    from app.agents.conductor import run_pipeline
    from app.agents.scout.fetcher import HttpCache
    from app.agents.store import AgentStore

    repos = [json.loads(line) for line in (HERE / "repos.jsonl").read_text().splitlines() if line.strip()]
    before: List[Dict[str, Any]] = []
    if resume:  # only the rows the free AI limit stopped, one at a time
        before = [json.loads(x) for x in (OUT / "results.jsonl").read_text(encoding="utf-8").splitlines() if x.strip()]
        todo = {r["repo"] for r in before if hit_ai_limit(r)}
        repos, workers, ai, prove_n = [r for r in repos if r["repo"] in todo], 1, True, max(1, prove_n)
        print(f"Trying {len(repos)} again: {', '.join(r['repo'] for r in repos) or 'none was stopped by the AI limit'}", flush=True)
    if only:
        repos = [r for r in repos if any(x in r["repo"] for x in only.split(","))]
    if limit:
        repos = repos[:limit]
    OUT.mkdir(exist_ok=True)
    tmp = Path(tempfile.mkdtemp(prefix="hermes-bench-"))
    cache_db = OUT / "cache.db"
    results, new_labels = [], []
    try:
        def one(r: Dict[str, Any]) -> Dict[str, Any]:
            name = r["repo"].split("/")[-1]
            dest = tmp / name
            row: Dict[str, Any] = {"repo": r["repo"], "commit": r["commit"], "ecosystem": r["ecosystem"]}
            t0 = time.perf_counter()
            if not fetch_repo(r["repo"], r["commit"], dest):
                row["error"] = "could not fetch"
                return row
            agents_db = tmp / f"{name}.agents.db"
            try:
                res = run_pipeline(dest, name, cache_path=cache_db, agents_db_path=agents_db, use_network=network, trigger="bench")
            except Exception as exc:  # one repo must not stop the benchmark
                row["error"] = f"{type(exc).__name__}: {exc}"[:200]
                return row
            try:
                store = AgentStore(agents_db)
                cards = [c for c in store.open_cards(name) if c.get("kind") != "match"]
                store.close()
                sec = [c for c in cards if c.get("kind") == "security"]
                row.update({
                    "seconds": round(time.perf_counter() - t0, 1),
                    "unchecked": res.get("unchecked") or res.get("failed") or [],
                    "cards": len(cards), "security": len(sec),
                    "fix_now": sum(1 for c in sec if c.get("severity") == "critical"),
                    "fix_soon": sum(1 for c in sec if c.get("severity") == "high"),
                    "dev_only": sum(1 for c in sec if c.get("exposure") == "dev"),
                    "reach": {k: sum(1 for c in sec if _call_check(c).get("outcome") == k)
                              for k in ("called", "not_called", "unknown")},
                    "findings": [{"key": key_for(r["repo"], c), "severity": c.get("severity"), "exposure": c.get("exposure"),
                                  "headline": c.get("headline"), "call_check": _call_check(c)} for c in cards],
                })
                if do_label:
                    cache = HttpCache(cache_db)
                    try:
                        new_labels.extend(auto_label(r["repo"], sec, cache))
                    finally:
                        cache.close()
                if prove_n:
                    from app.agents.daily import attach_patch
                    from app.agents.proof import prove

                    for c in sec:  # the same step the app runs, so the same cards are fixable
                        if not c.get("patch"):
                            attach_patch(c, str(dest))
                    row["proofs"] = []
                    row["fixable"] = sum(1 for c in sec if c.get("patch"))
                    for c in [c for c in sec if c.get("patch")][:prove_n]:
                        try:
                            p = _prove_with_ai(prove, dest, c) if ai else prove(dest, c)
                        except Exception as exc:  # a failed proof must not lose the repo's scan
                            p = {"verdict": "Review needed", "reason": f"{type(exc).__name__}"}
                        row["proofs"].append({"key": key_for(r["repo"], c), "verdict": p.get("verdict"), "reason": p.get("reason"),
                                              "seconds": p.get("seconds"), "tries": len(p.get("tries") or []), "uses": (p.get("uses") or {}).get("checked"),
                                              "touched": p.get("touched"), "witness": p.get("witness"), "from": p.get("before_version"), "to": p.get("installed"), "ai_note": next((x for s in p.get("steps") or [] for x in s.get("lines") or [] if x.startswith("No test was written")), ""), "tests_written": (p.get("behaviour") or {}).get("kept") or 0, "repaired": bool(p.get("edits")), "doubts": [d["text"] for d in p.get("sceptic") or [] if not d["held"]]})
            except Exception as exc:  # a scoring problem on one repo is reported, not fatal
                row["error"] = f"scoring failed: {type(exc).__name__}: {exc}"[:200]
            finally:
                shutil.rmtree(dest, ignore_errors=True)
            if "error" in row:
                print(f"{r['repo']}: {row['error']}", flush=True)
                return row
            print(f"{r['repo']}: {row.get('security', 0)} security findings, {row.get('fix_now', 0)} fix now, "
                  f"{row.get('dev_only', 0)} build-only, {row.get('seconds')} s", flush=True)
            return row

        with ThreadPoolExecutor(max_workers=max(1, workers)) as ex:
            results = list(ex.map(one, repos))
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
    if resume:
        results = merge_rows(before, results)
        print(f"Still stopped by the AI limit: {', '.join(r['repo'] for r in results if hit_ai_limit(r)) or 'none'}", flush=True)
    (OUT / "results.jsonl").write_text("\n".join(json.dumps(x) for x in results) + "\n")
    if new_labels:
        lab_path = HERE / "labels.jsonl"
        existing = {}
        if lab_path.exists():
            for line in lab_path.read_text().splitlines():
                if line.strip():
                    d = json.loads(line)
                    existing[d["key"]] = d
        for lab in new_labels:
            if existing.get(lab["key"], {}).get("labelled_by") != "human":  # humans always win
                existing[lab["key"]] = lab
        lab_path.write_text("\n".join(json.dumps(v) for v in existing.values()) + "\n")
    summary = summarize(results, load_labels())
    (OUT / "summary.json").write_text(json.dumps(summary, indent=2))
    write_report(summary, network)
    return summary


def load_labels() -> Dict[str, Dict[str, Any]]:
    p = HERE / "labels.jsonl"
    if not p.exists():
        return {}
    return {d["key"]: d for d in (json.loads(x) for x in p.read_text().splitlines() if x.strip())}


def _count(items) -> Dict[str, int]:
    out: Dict[str, int] = {}
    for x in items:
        out[x] = out.get(x, 0) + 1
    return dict(sorted(out.items(), key=lambda kv: -kv[1]))


def report_only() -> Dict[str, Any]:
    """Rewrite docs/BENCHMARK.md from the last saved run (no scan, no network)."""
    rows = [json.loads(x) for x in (OUT / "results.jsonl").read_text(encoding="utf-8").splitlines() if x.strip()]
    s = summarize(rows, load_labels())
    (OUT / "summary.json").write_text(json.dumps(s, indent=2))
    write_report(s, True)
    return s


def summarize(results: List[Dict[str, Any]], labels: Dict[str, Dict[str, Any]]) -> Dict[str, Any]:
    ok = [r for r in results if "error" not in r]
    sec = sum(r["security"] for r in ok)
    urgent = [f for r in ok for f in r["findings"] if f["severity"] in ("critical", "high")]
    lab_urgent = [labels[f["key"]] for f in urgent if f["key"] in labels and labels[f["key"]].get("true_problem") is not None]
    proofs = [p for r in ok for p in r.get("proofs") or []]
    return {
        "repos": len(results), "repos_scanned": len(ok), "failed": [{"repo": r["repo"], "error": r["error"]} for r in results if "error" in r],
        "security_findings": sec, "urgent_findings": len(urgent),
        "build_only_share": round(sum(r["dev_only"] for r in ok) / sec, 3) if sec else None,
        "reach": {k: sum(r["reach"][k] for r in ok) for k in ("called", "not_called", "unknown")},
        "urgent_labelled": len(lab_urgent),
        "urgent_precision": round(sum(1 for x in lab_urgent if x["true_problem"]) / len(lab_urgent), 3) if lab_urgent else None,
        "human_labelled": sum(1 for x in labels.values() if x.get("labelled_by") == "human"),
        "proofs": {v: sum(1 for p in proofs if p["verdict"] == v) for v in ("Safe to merge", "Review needed", "Breaks tests")},
        "proof_reasons": _count(p.get("reason") or "no reason recorded" for p in proofs),
        "unchecked_javascript": [r["repo"] for r in ok if any(str(u).startswith("npm") for u in r.get("unchecked") or [])],
        "fixable_findings": sum(r.get("fixable", 0) for r in ok),
        "median_seconds": sorted(r["seconds"] for r in ok)[len(ok) // 2] if ok else None,
        "repos_with_unchecked_sources": sum(1 for r in ok if r.get("unchecked")),
    }


def write_report(s: Dict[str, Any], network: bool) -> None:
    def pct(x):
        return "not measured yet" if x is None else f"{round(x * 100)} out of 100"
    lines = ["# HERMES benchmark", "",
             f"HERMES scanned {s['repos_scanned']} of {s['repos']} public repositories, each pinned to an exact commit "
             f"(list: eval/bench/repos.jsonl). Network {'on' if network else 'OFF (results are incomplete)'}.", "",
             "## Results in plain English", "",
             f"- Security findings: {s['security_findings']}; marked urgent (fix now or fix soon): {s['urgent_findings']}.",
             f"- Of all security findings, {pct(s['build_only_share'])} were moved out of the urgent list because HERMES judged that they only affect build or test tools (a person has not confirmed this yet).",
             f"- Function-level check: the vulnerable function was called in {s['reach']['called']} findings, never called in "
             f"{s['reach']['not_called']} (this alone never lowers the urgency), and could not be decided in {s['reach']['unknown']}.",
             f"- Accuracy of urgent findings (share that are real problems for the exact version used): {pct(s['urgent_precision'])}, "
             f"based on {s['urgent_labelled']} checked findings ({s['human_labelled']} checked by a person; the rest re-checked automatically against OSV version ranges).",
             f"- Fix tests: {s['proofs']['Safe to merge']} safe to merge, {s['proofs']['Review needed']} need review, {s['proofs']['Breaks tests']} break tests "
             f"(out of {s.get('fixable_findings', 0)} findings with an automatic fix).",
             f"- Typical time per repository: {s['median_seconds']} seconds.",
             f"- Repositories where some source could not be reached: {s['repos_with_unchecked_sources']} (their numbers may be low).", ""]
    if s.get("proof_reasons"):
        lines += ["## Why the fix tests ended the way they did", ""] + [f"- {n} time{'s' if n != 1 else ''}: {r}" for r, n in s["proof_reasons"].items()] + [""]
    if s.get("unchecked_javascript"):
        lines += ["## Repositories whose JavaScript was not fully checked", "", ", ".join(s["unchecked_javascript"]) + ". Their numbers are too low.", ""]
    if s["failed"]:
        lines += ["## Not scanned", ""] + [f"- {f['repo']}: {f['error']}" for f in s["failed"]] + [""]
    lines += ["## How to reproduce", "", "```", "python -m eval.bench.run_bench --auto-label --prove 1", "```", "",
              "Automatic labels only check whether the advisory's version range includes the version used. "
              "Whether code is shipped or build-only, and whether the vulnerable function is reached, must be checked by a person "
              "for a sample (set labelled_by to human in eval/bench/labels.jsonl)."]
    (HERE.parent.parent / "docs" / "BENCHMARK.md").write_text("\n".join(lines) + "\n", encoding="utf-8")


if __name__ == "__main__":
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--limit", type=int)
    ap.add_argument("--only", help="only repositories whose name contains one of these (comma separated)")
    ap.add_argument("--offline", action="store_true", help="no network (structure check only; numbers will be empty)")
    ap.add_argument("--auto-label", action="store_true")
    ap.add_argument("--prove", type=int, default=0)
    ap.add_argument("--ai", action="store_true", help="let the fix tests use your AI key (uses free quota)")
    ap.add_argument("--resume", action="store_true", help="only redo the fix tests that the free AI limit stopped, and keep every other row")
    ap.add_argument("--workers", type=int, default=4, help="repositories scanned side by side")
    ap.add_argument("--report", action="store_true", help="only rewrite docs/BENCHMARK.md from the last run")
    a = ap.parse_args()
    print(json.dumps(report_only(), indent=2) if a.report else json.dumps(run(a.limit, not a.offline, a.auto_label, a.prove, a.workers, a.only or "", a.ai, a.resume), indent=2))
