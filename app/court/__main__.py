"""python -m app.court "NovaCoder-7B scores 71% on SWE-bench Pro" --subject NovaCoder-7B --hf org/model

Puts every checkable claim in the text on trial and prints the verdicts.
"""
from __future__ import annotations

import argparse
import json
import sys

from app.court.llm import pick_llm
from app.court.service import VerdictStore, audit_text

COLORS = {"supported": "32", "overstated": "33", "contradicted": "31", "unsupported": "90", "needs_review": "35"}


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(prog="python -m app.court", description="HERMES Claim Court")
    ap.add_argument("text", help="announcement text or a single claim")
    ap.add_argument("--subject", help="model / product the claim is about")
    ap.add_argument("--url", help="where the claim was published")
    ap.add_argument("--github", help="owner/repo the vendor points to")
    ap.add_argument("--hf", help="Hugging Face model id the vendor points to")
    ap.add_argument("--llm", default="auto", choices=["auto", "rules", "ollama", "gemini"])
    ap.add_argument("--save", action="store_true", help="store verdicts in data/court.db (feeds the Hype Ledger)")
    ap.add_argument("--json", action="store_true")
    a = ap.parse_args(argv)

    refs = {k: v for k, v in (("github", a.github), ("huggingface", a.hf)) if v}
    res = audit_text(a.text, a.subject, a.url, refs, llm=pick_llm(a.llm), store=VerdictStore() if a.save else None)
    if a.json:
        print(json.dumps(res, indent=2, default=str))
        return 0
    print(f"model={res['model']}  claims={res['claims']}  llm_calls={res['llm_calls']}  {res['elapsed_ms']} ms")
    tty = sys.stdout.isatty()
    for v in res["verdicts"]:
        lab = v["label"]
        tag = f"\033[{COLORS[lab]}m{lab.upper()}\033[0m" if tty else lab.upper()
        print(f"\n{tag}  ({v['confidence']:.2f})  {v['claim']['text']}")
        print(f"  {v['rationale']}")
        for c in v["checks"]:
            print(f"  [{c['status']:>7}] {c['check']}: {c['note']}")
        for e in v["evidence"]:
            if e["stance"] != "neutral":
                print(f"  {e['id']} {e['stance']:>11} ({e['party']}) {e['url']}")
    if not res["verdicts"]:
        print("No checkable claim found (needs a number, a benchmark, an availability or a comparison).")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
