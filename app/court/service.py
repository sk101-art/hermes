"""Public entry points used by the CLI, the REST API, the MCP server and n8n."""
from __future__ import annotations

import hashlib
import json
import sqlite3
import time
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional

from app.court.agents import extract_claims
from app.court.graph import run_trial
from app.court.llm import LLM, pick_llm
from app.court.models import ClaimSpec, Verdict
from app.court.tools import EvidenceTools

SCHEMA = """
CREATE TABLE IF NOT EXISTS court_verdicts (
  id TEXT PRIMARY KEY,
  created_at TEXT NOT NULL,
  subject TEXT,
  claim_text TEXT NOT NULL,
  kind TEXT,
  label TEXT NOT NULL,
  confidence REAL,
  method TEXT,
  source_url TEXT,
  payload TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_court_label ON court_verdicts(label);
CREATE INDEX IF NOT EXISTS idx_court_created ON court_verdicts(created_at);
"""


class VerdictStore:
    def __init__(self, path: str = "data/court.db"):
        import os
        os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
        self.conn = sqlite3.connect(path, check_same_thread=False)
        self.conn.row_factory = sqlite3.Row
        self.conn.executescript(SCHEMA)

    def save(self, v: Verdict) -> str:
        vid = "verdict:" + hashlib.sha256(f"{v.claim.subject}|{v.claim.text}".encode()).hexdigest()[:12]
        self.conn.execute(
            "INSERT OR REPLACE INTO court_verdicts VALUES (?,?,?,?,?,?,?,?,?,?)",
            (vid, datetime.now(timezone.utc).isoformat(), v.claim.subject, v.claim.text, v.claim.kind.value,
             v.label.value, v.confidence, v.method, v.claim.source_url, v.model_dump_json()),
        )
        self.conn.commit()
        return vid

    def recent(self, limit: int = 50, label: Optional[str] = None) -> List[Dict[str, Any]]:
        q, args = "SELECT id, created_at, payload FROM court_verdicts", []
        if label:
            q += " WHERE label = ?"
            args.append(label)
        q += " ORDER BY created_at DESC LIMIT ?"
        args.append(limit)
        return [{"id": r["id"], "created_at": r["created_at"], **json.loads(r["payload"])} for r in self.conn.execute(q, args)]


def audit_text(text: str, subject: Optional[str] = None, source_url: Optional[str] = None,
               artifact_refs: Optional[Dict[str, str]] = None, llm: Optional[LLM] = None,
               tools: Optional[EvidenceTools] = None, store: Optional[VerdictStore] = None,
               human_review: bool = False) -> Dict[str, Any]:
    """Extract every checkable claim from `text` and put each one on trial."""
    llm = llm or pick_llm()
    tools = tools or EvidenceTools()
    t0 = time.perf_counter()
    claims, method = extract_claims(text, llm, subject, source_url, artifact_refs)
    verdicts, traces, ids = [], [], []
    for i, claim in enumerate(claims):
        res = run_trial(claim, llm, tools, human_review=human_review, thread_id=f"t{i}-{int(t0)}")
        v: Verdict = res["verdict"]
        verdicts.append(v)
        traces.append(res["trace"])
        if store:
            ids.append(store.save(v))
    return {
        "model": llm.name,
        "extraction": method,
        "claims": len(claims),
        "verdicts": [v.model_dump(mode="json") for v in verdicts],
        "ids": ids,
        "traces": traces,
        "llm_calls": llm.stats.calls,
        "llm_failures": llm.stats.failures,
        "elapsed_ms": round((time.perf_counter() - t0) * 1000, 1),
    }


def audit_claim(claim: ClaimSpec, **kw) -> Verdict:
    llm = kw.get("llm") or pick_llm()
    return run_trial(claim, llm, kw.get("tools") or EvidenceTools())["verdict"]
