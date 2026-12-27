"""Claim Court inside the HERMES daily cycle.

Every daily refresh (and every "Sync Data" on the Claim Court view) runs
`run_court_audit`:

1. Take events HERMES ingested recently.
2. Keep only those that make a checkable AI claim (a score, a speed-up, "open weights",
   a head-to-head comparison).
3. Put each claim on trial with live tools (GitHub, Hugging Face, arXiv, HN) plus
   everything already in the HERMES index.
4. Store the verdict next to the operational DB, keyed by claim, and link it to its
   source event. Verdicts older than `recheck_days` are tried again, so a claim
   can move from "unsupported" to "contradicted" when a replication appears.

The stage is isolated: any failure is logged and reported, never raised, so the
daily briefing is never lost because an outside API was down.
"""
from __future__ import annotations

import json
import logging
import os
import re
import sqlite3
from datetime import datetime, timedelta, timezone
from typing import Any, Dict, List, Optional, Tuple

from app.court.agents import extract_claims, extract_claims_rules
from app.court.graph import run_trial
from app.court.llm import LLM, NoLLM, pick_llm
from app.court.service import VerdictStore
from app.court.tools import EvidenceTools

logger = logging.getLogger("hermes.court")

CLAIM_HINT = re.compile(
    r"(\d+(?:\.\d+)?\s?%|\d+(?:\.\d+)?\s?[x×]\s|state[- ]of[- ]the[- ]art|\bSOTA\b|open[- ]weights?|open[- ]source[sd]?\b|"
    r"outperform|beats?\b|surpass|faster than|benchmark|leaderboard)", re.I)
GH = re.compile(r"github\.com/([\w.-]+/[\w.-]+)", re.I)
HF = re.compile(r"huggingface\.co/(?!datasets/|spaces/|papers/|docs/|blog/)([\w.-]+/[\w.-]+)", re.I)


def court_db_path(db) -> str:
    """Verdicts live beside the operational DB (data/court.db in normal runs, a
    temp folder in tests), never inside the immutable baseline file."""
    base = getattr(db, "db_path", None) or "data/tech_intel.db"
    return os.path.join(os.path.dirname(os.path.abspath(base)), "court.db")


def _refs(text: str) -> Dict[str, str]:
    refs: Dict[str, str] = {}
    if m := GH.search(text):
        refs["github"] = m.group(1).rstrip(".").removesuffix(".git")
    if m := HF.search(text):
        refs["huggingface"] = m.group(1).rstrip(".")
    return refs


def candidate_claims(events, llm: Optional[LLM] = None) -> List[Tuple[Any, Any]]:
    """(event, ClaimSpec) pairs for events that contain a checkable claim."""
    out = []
    for ev in events:
        if not ev.url:
            continue  # the ledger only publishes claims we can trace to a source
        body = f"{ev.title}. {(ev.text or '')[:1500]}"
        if not CLAIM_HINT.search(body):
            continue
        refs = _refs(f"{ev.url} {body}")
        if llm is not None and not isinstance(llm, NoLLM):
            found, _ = extract_claims(body, llm, None, ev.url, refs)  # LLM proposes, grounding guard filters
        else:
            found = extract_claims_rules(body, None, ev.url, refs)
        for c in found[:2]:
            # A repository describing itself ("X is an open-source database") checked against
            # that same repository proves nothing: circular. Skip it.
            if c.kind.value == "availability" and any(ref and ref.lower() in (ev.url or "").lower()
                                                     for ref in refs.values()):
                continue
            if c.subject and c.subject != "unknown system":
                c.artifact_refs = {**c.artifact_refs, "hermes_event": ev.id}
                c.source_party = ev.source
                out.append((ev, c))
    return out


def _fresh(store: VerdictStore, claim, recheck_days: int, now: datetime) -> bool:
    row = store.conn.execute(
        "SELECT created_at FROM court_verdicts WHERE subject = ? AND claim_text = ?",
        (claim.subject, claim.text)).fetchone()
    if not row:
        return False
    try:
        return now - datetime.fromisoformat(row["created_at"]) < timedelta(days=recheck_days)
    except Exception:
        return False


def _record_run(store: VerdictStore, summary: Dict[str, Any]) -> None:
    store.conn.execute("""CREATE TABLE IF NOT EXISTS court_runs (
        id INTEGER PRIMARY KEY AUTOINCREMENT, started_at TEXT, finished_at TEXT, status TEXT, payload TEXT)""")
    store.conn.execute("INSERT INTO court_runs (started_at, finished_at, status, payload) VALUES (?,?,?,?)",
                       (summary["started_at"], summary["finished_at"], summary["status"], json.dumps(summary)))
    store.conn.commit()


def last_run(path: str) -> Optional[Dict[str, Any]]:
    if not os.path.exists(path):
        return None
    try:
        conn = sqlite3.connect(path)
        row = conn.execute("SELECT payload FROM court_runs ORDER BY id DESC LIMIT 1").fetchone()
        conn.close()
        return json.loads(row[0]) if row else None
    except sqlite3.Error:
        return None


def notify_n8n(flagged: List[Dict[str, Any]], summary: Dict[str, Any], url: Optional[str] = None,
               post=None) -> str:
    """Push newly flagged verdicts to an n8n webhook (HERMES_N8N_WEBHOOK). Never raises."""
    url = url or os.getenv("HERMES_N8N_WEBHOOK")
    if not url:
        return "disabled"
    if not flagged:
        return "nothing_flagged"
    try:
        if post is None:
            import requests
            post = requests.post
        payload = {
            "source": "hermes-claim-court",
            "flagged": len(flagged),
            "summary": {k: summary.get(k) for k in ("audited", "skipped_fresh", "failed", "labels", "finished_at")},
            "verdicts": [{
                "label": v["label"], "confidence": v["confidence"], "claim": v["claim"]["text"],
                "subject": v["claim"].get("subject"), "source_url": v["claim"].get("source_url"),
                "rationale": v["rationale"],
            } for v in flagged],
        }
        r = post(url, json=payload, timeout=5)
        return "sent" if getattr(r, "status_code", 500) < 300 else f"http_{r.status_code}"
    except Exception as e:
        return f"failed:{type(e).__name__}"


def run_court_audit(db, dry_run: bool = False, now: Optional[datetime] = None, days: int = 3,
                    max_claims: int = 25, recheck_days: int = 7, llm: Optional[LLM] = None,
                    tools: Optional[EvidenceTools] = None, store: Optional[VerdictStore] = None) -> Dict[str, Any]:
    now = now or datetime.now(timezone.utc)
    started = datetime.now(timezone.utc)
    summary: Dict[str, Any] = {"started_at": started.isoformat(), "status": "completed", "candidates": 0,
                               "audited": 0, "skipped_fresh": 0, "failed": 0, "labels": {}}
    try:
        store = store or (None if dry_run else VerdictStore(court_db_path(db)))
        if store is not None and store.conn.execute("SELECT COUNT(*) FROM court_verdicts").fetchone()[0] == 0:
            days = max(days, 30)  # first run: backfill a month so the ledger is useful on day one
        summary["window_days"] = days
        llm = llm or (pick_llm() if os.getenv("HERMES_COURT_LLM") else NoLLM())
        events = db.get_recent_events(days=days, limit=400)
        pairs = candidate_claims(events, llm)
        summary["candidates"] = len(pairs)
        if dry_run:
            summary["status"] = "dry_run"
            return summary
        tools = tools or EvidenceTools(db=db)
        summary["model"] = llm.name
        flagged: List[Dict[str, Any]] = []
        for ev, claim in pairs:
            if summary["audited"] >= max_claims:
                break
            if _fresh(store, claim, recheck_days, now):
                summary["skipped_fresh"] += 1
                continue
            try:
                v = run_trial(claim, llm, tools, thread_id=f"daily-{ev.id}")["verdict"]
                store.save(v)
                if v.label.value in ("overstated", "contradicted"):
                    flagged.append(v.model_dump(mode="json"))
                summary["audited"] += 1
                summary["labels"][v.label.value] = summary["labels"].get(v.label.value, 0) + 1
            except Exception as e:  # one bad claim never stops the rest
                summary["failed"] += 1
                logger.warning("Claim Court failed on %s: %s", ev.id, type(e).__name__)
        summary["n8n"] = notify_n8n(flagged, summary)
        if summary["failed"] and not summary["audited"]:
            summary["status"] = "failed"
        elif summary["failed"]:
            summary["status"] = "partial"
    except Exception as e:
        summary["status"] = "failed"
        summary["error"] = type(e).__name__
        logger.warning("Claim Court stage failed: %s", type(e).__name__)
    summary["finished_at"] = datetime.now(timezone.utc).isoformat()
    if store is not None and summary["status"] != "dry_run":
        try:
            _record_run(store, summary)
        except Exception:
            pass
    logger.info("Claim Court: %s audited, %s fresh, %s failed", summary["audited"], summary["skipped_fresh"], summary["failed"])
    return summary
