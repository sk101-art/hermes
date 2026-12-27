"""P4 gate: precision of accepted matches against your labels.

Copy eval/matches_gold_TEMPLATE.jsonl to eval/matches_gold.jsonl, label about 30
candidates (relevant true/false), run HERMES once, then:
    python eval/match_eval.py
"""
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from app.agents.store import AgentStore  # noqa: E402
from app.storage.db import resolve_db_path  # noqa: E402

gold_path = os.path.join(os.path.dirname(__file__), "matches_gold.jsonl")
if not os.path.exists(gold_path):
    sys.exit("Label candidates in eval/matches_gold.jsonl first (see matches_gold_TEMPLATE.jsonl).")
lines = [ln for ln in open(gold_path, encoding="utf-8") if ln.strip()]
gold = {(g["project"], g["candidate_url"]): g["relevant"] for g in map(json.loads, lines)}
store = AgentStore(os.path.join(os.path.dirname(os.path.abspath(resolve_db_path(None))), "agents.db"))
accepted = [(m["project"], m["candidate"]["url"]) for m in store.matches_for() if not m.get("rejected")]
judged = [a for a in accepted if a in gold]
if not judged:
    sys.exit("None of the accepted matches are labelled yet.")
precision = sum(1 for a in judged if gold[a]) / len(judged)
print(f"accepted {len(accepted)}, labelled {len(judged)}, precision {precision:.2f} (gate: 0.80)")
sys.exit(0 if precision >= 0.8 else 1)
