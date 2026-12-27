"""Dedicated SQLite store for HERMES v2 agent traces and LLM usage.

Uses ``data/agents.db`` by default so the baseline ``data/tech_intel.db``
remains immutable during tests and CI.
"""
from __future__ import annotations

import json
import sqlite3
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional


SCHEMA = """
CREATE TABLE IF NOT EXISTS agent_runs (
    id TEXT PRIMARY KEY,
    status TEXT NOT NULL,
    trigger TEXT NOT NULL DEFAULT 'manual',
    started_at TEXT NOT NULL,
    finished_at TEXT,
    summary_json TEXT NOT NULL DEFAULT '{}'
);

CREATE TABLE IF NOT EXISTS agent_steps (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    run_id TEXT NOT NULL,
    agent TEXT NOT NULL,
    status TEXT NOT NULL,
    duration_ms REAL NOT NULL DEFAULT 0.0,
    items_in INTEGER NOT NULL DEFAULT 0,
    items_out INTEGER NOT NULL DEFAULT 0,
    error TEXT,
    meta_json TEXT NOT NULL DEFAULT '{}',
    created_at TEXT NOT NULL,
    FOREIGN KEY(run_id) REFERENCES agent_runs(id)
);

CREATE TABLE IF NOT EXISTS llm_usage (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    run_id TEXT,
    provider TEXT NOT NULL,
    model TEXT NOT NULL,
    task_type TEXT NOT NULL,
    prompt_tokens INTEGER NOT NULL DEFAULT 0,
    completion_tokens INTEGER NOT NULL DEFAULT 0,
    status TEXT NOT NULL DEFAULT 'ok',
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS watch_rules (
    id TEXT PRIMARY KEY,
    package TEXT NOT NULL,
    current_version TEXT NOT NULL,
    reason TEXT NOT NULL,
    created_at TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_agent_steps_run ON agent_steps(run_id);
CREATE INDEX IF NOT EXISTS idx_llm_usage_created ON llm_usage(created_at);
"""


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


class AgentStore:
    def __init__(self, db_path: str | Path = "data/agents.db"):
        self.db_path = Path(db_path)
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self.conn = sqlite3.connect(str(self.db_path), check_same_thread=False)
        self.conn.row_factory = sqlite3.Row
        self.conn.executescript(SCHEMA)
        self.conn.commit()

    def close(self) -> None:
        self.conn.close()

    def start_run(self, run_id: str, trigger: str = "manual") -> None:
        self.conn.execute(
            "INSERT INTO agent_runs (id, status, trigger, started_at, summary_json) VALUES (?, 'running', ?, ?, '{}')",
            (run_id, trigger, _now()),
        )
        self.conn.commit()

    def finish_run(self, run_id: str, status: str = "completed", summary: Optional[Dict[str, Any]] = None) -> None:
        self.conn.execute(
            "UPDATE agent_runs SET status = ?, finished_at = ?, summary_json = ? WHERE id = ?",
            (status, _now(), json.dumps(summary or {}), run_id),
        )
        self.conn.commit()

    def record_step(
        self,
        run_id: str,
        agent: str,
        status: str,
        duration_ms: float = 0.0,
        items_in: int = 0,
        items_out: int = 0,
        error: Optional[str] = None,
        meta: Optional[Dict[str, Any]] = None,
    ) -> None:
        self.conn.execute(
            """INSERT INTO agent_steps
               (run_id, agent, status, duration_ms, items_in, items_out, error, meta_json, created_at)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)""",
            (run_id, agent, status, float(duration_ms), int(items_in), int(items_out), error, json.dumps(meta or {}), _now()),
        )
        self.conn.commit()

    def record_llm_usage(
        self,
        provider: str,
        model: str,
        task_type: str,
        prompt_tokens: int = 0,
        completion_tokens: int = 0,
        status: str = "ok",
        run_id: Optional[str] = None,
    ) -> None:
        self.conn.execute(
            """INSERT INTO llm_usage
               (run_id, provider, model, task_type, prompt_tokens, completion_tokens, status, created_at)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?)""",
            (run_id, provider, model, task_type, int(prompt_tokens), int(completion_tokens), status, _now()),
        )
        self.conn.commit()

    def recent_runs(self, limit: int = 20) -> List[Dict[str, Any]]:
        rows = self.conn.execute(
            "SELECT * FROM agent_runs ORDER BY started_at DESC LIMIT ?", (int(limit),)
        ).fetchall()
        out = []
        for r in rows:
            d = dict(r)
            d["summary"] = json.loads(d.pop("summary_json") or "{}")
            out.append(d)
        return out

    def steps_for_run(self, run_id: str) -> List[Dict[str, Any]]:
        rows = self.conn.execute(
            "SELECT * FROM agent_steps WHERE run_id = ? ORDER BY id ASC", (run_id,)
        ).fetchall()
        out = []
        for r in rows:
            d = dict(r)
            d["meta"] = json.loads(d.pop("meta_json") or "{}")
            out.append(d)
        return out

    def usage_summary(self) -> Dict[str, Any]:
        rows = self.conn.execute(
            """SELECT provider, model, COUNT(*) AS calls,
                      SUM(prompt_tokens) AS prompt_tokens,
                      SUM(completion_tokens) AS completion_tokens
               FROM llm_usage GROUP BY provider, model"""
        ).fetchall()
        return {"providers": [dict(r) for r in rows]}

    def add_watch_rule(self, rule_id: str, package: str, current_version: str, reason: str) -> None:
        self.conn.execute(
            "INSERT OR REPLACE INTO watch_rules (id, package, current_version, reason, created_at) VALUES (?, ?, ?, ?, ?)",
            (rule_id, package, current_version, reason, _now()),
        )
        self.conn.commit()

    def list_watch_rules(self) -> List[Dict[str, Any]]:
        rows = self.conn.execute("SELECT * FROM watch_rules ORDER BY created_at DESC").fetchall()
        return [dict(r) for r in rows]
