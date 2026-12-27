"""Scores Claim Court against labelled gold sets and against baselines.

  python -m eval.run_eval                 # rules mode (no LLM), both splits
  python -m eval.run_eval --llm ollama    # agents with a local model
  python -m eval.run_eval --llm gemini

Systems compared on identical evidence:
  legacy   : original HERMES behaviour (evidence that mentions the subject = "supports")
  court    : the agent graph (rules or LLM-assisted cross-examination)

Metrics: accuracy, macro-F1, per-label precision/recall, false-"supported" rate
(how often a bad claim is waved through; the costliest error) and citation faithfulness.
"""
from __future__ import annotations

import argparse
import json
import time
from collections import Counter, defaultdict
from pathlib import Path
from typing import Dict, List

from app.court.agents import extract_claims_rules
from app.court.graph import run_trial
from app.court.llm import NoLLM, pick_llm
from app.court.models import ClaimKind, ClaimSpec, Label
from app.court.tools import EvidenceTools

LABELS = [l.value for l in Label]
HERE = Path(__file__).parent


def load(name: str) -> List[Dict]:
    return [json.loads(l) for l in open(HERE / name, encoding="utf-8")]


def claim_for(case: Dict) -> ClaimSpec:
    found = extract_claims_rules(case["text"], case["subject"])
    if found:
        return found[0]
    return ClaimSpec(text=case["text"], kind=ClaimKind.CAPABILITY, subject=case["subject"])


def legacy_label(case: Dict) -> str:
    """Original HERMES: any non-vendor event mentioning the subject counts as support."""
    subj = case["subject"].lower()
    hits = [d for d in case["docs"] if d["party"] != "vendor" and subj in d["excerpt"].lower()]
    return "supported" if hits else "unsupported"


def metrics(gold: List[str], pred: List[str]) -> Dict:
    n = len(gold)
    acc = sum(g == p for g, p in zip(gold, pred)) / n
    per = {}
    f1s = []
    for lab in LABELS:
        tp = sum(g == lab and p == lab for g, p in zip(gold, pred))
        fp = sum(g != lab and p == lab for g, p in zip(gold, pred))
        fn = sum(g == lab and p != lab for g, p in zip(gold, pred))
        if tp + fp + fn == 0:
            continue
        prec = tp / (tp + fp) if tp + fp else 0.0
        rec = tp / (tp + fn) if tp + fn else 0.0
        f1 = 2 * prec * rec / (prec + rec) if prec + rec else 0.0
        per[lab] = {"precision": round(prec, 2), "recall": round(rec, 2), "f1": round(f1, 2), "support": tp + fn}
        f1s.append(f1)
    bad = [i for i, g in enumerate(gold) if g != "supported"]
    false_sup = sum(pred[i] == "supported" for i in bad) / len(bad) if bad else 0.0
    return {"n": n, "accuracy": round(acc, 3), "macro_f1": round(sum(f1s) / len(f1s), 3),
            "false_supported_rate": round(false_sup, 3), "per_label": per}


def run(split: str, llm_pref: str) -> Dict:
    cases = load(split)
    llm = NoLLM() if llm_pref == "rules" else pick_llm(llm_pref)
    gold, legacy, court, rows = [], [], [], []
    faithful_cites = total_cites = 0
    llm_overrides = 0
    t0 = time.perf_counter()
    for case in cases:
        tools = EvidenceTools(fixtures=case["docs"])
        c = claim_for(case)
        v = run_trial(c, llm, tools, thread_id=case["id"])["verdict"]
        if llm_pref != "rules":
            v_rules = run_trial(c, NoLLM(), EvidenceTools(fixtures=case["docs"]), thread_id=f"{case['id']}:rules")["verdict"]
            r_stance = {e.id: e.stance for e in v_rules.evidence}
            llm_overrides += sum(1 for e in v.evidence if e.stance != r_stance.get(e.id))
        gold.append(case["label"])
        legacy.append(legacy_label(case))
        court.append(v.label.value)
        ev = {e.id: e for e in v.evidence}
        for ci in v.citations:
            total_cites += 1
            e = ev.get(ci)
            faithful_cites += bool(e and e.faithful and e.stance != "neutral")
        rows.append({"id": case["id"], "gold": case["label"], "legacy": legacy[-1], "court": court[-1],
                     "confidence": v.confidence, "rationale": v.rationale})
    return {
        "split": split, "model": llm.name, "elapsed_s": round(time.perf_counter() - t0, 2),
        "legacy": metrics(gold, legacy), "court": metrics(gold, court),
        "citation_faithfulness": round(faithful_cites / total_cites, 3) if total_cites else None,
        "confusion": dict(Counter(f"{g}->{p}" for g, p in zip(gold, court) if g != p)),
        "rows": rows, "llm_calls": llm.stats.calls, "llm_failures": llm.stats.failures,
        "llm_overrides": llm_overrides,
    }


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--llm", default="rules", choices=["rules", "ollama", "gemini", "auto"])
    ap.add_argument("--out", default=str(HERE / "results"))
    a = ap.parse_args()
    Path(a.out).mkdir(parents=True, exist_ok=True)
    summary = {}
    splits = ["gold_dev.jsonl", "gold_heldout.jsonl", "gold_real.jsonl"]
    if (HERE / "gold_blind.jsonl").exists():  # labelled by someone who never saw the rules
        splits.append("gold_blind.jsonl")
    for split in splits:
        r = run(split, a.llm)
        tag = split.replace("gold_", "").replace(".jsonl", "")
        summary[tag] = r
        print(f"\n== {tag} ({r['model']}, n={r['court']['n']}) ==")
        print(f"{'system':8} {'acc':>6} {'macroF1':>8} {'false-supported':>16}")
        for sysname in ("legacy", "court"):
            m = r[sysname]
            print(f"{sysname:8} {m['accuracy']:>6.2f} {m['macro_f1']:>8.2f} {m['false_supported_rate']:>16.2f}")
        print(f"citation faithfulness: {r['citation_faithfulness']}   llm_overrides: {r['llm_overrides']}   errors: {r['confusion'] or 'none'}")
    fname = Path(a.out) / f"eval_{a.llm}.json"
    fname.write_text(json.dumps(summary, indent=2))
    print(f"\nsaved {fname}")


if __name__ == "__main__":
    main()
