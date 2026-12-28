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

CREATE TABLE IF NOT EXISTS dossiers (
    project TEXT PRIMARY KEY,
    run_id TEXT,
    repo_hash TEXT,
    body_json TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS cards (
    id TEXT NOT NULL,
    project TEXT NOT NULL,
    run_id TEXT NOT NULL,
    severity TEXT NOT NULL,
    body_json TEXT NOT NULL,
    first_seen TEXT NOT NULL,
    last_seen TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'open',
    PRIMARY KEY (id, project)
);

CREATE TABLE IF NOT EXISTS chart_specs (
    id TEXT NOT NULL,
    project TEXT NOT NULL,
    run_id TEXT,
    body_json TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    PRIMARY KEY (id, project)
);

CREATE TABLE IF NOT EXISTS package_meta (
    project TEXT NOT NULL,
    package TEXT NOT NULL,
    body_json TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    PRIMARY KEY (project, package)
);

CREATE TABLE IF NOT EXISTS briefs (
    date TEXT PRIMARY KEY,
    body_json TEXT NOT NULL,
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS matches (
    id TEXT PRIMARY KEY,
    project TEXT NOT NULL,
    body_json TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS approvals (
    card_id TEXT PRIMARY KEY,
    project TEXT NOT NULL,
    branch TEXT,
    status TEXT NOT NULL,
    detail TEXT,
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS notified_cards (
    card_id TEXT PRIMARY KEY,
    severity TEXT NOT NULL,
    notified_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS facts (
    project TEXT NOT NULL,
    node TEXT NOT NULL,
    input_hash TEXT NOT NULL DEFAULT '',
    output_hash TEXT NOT NULL DEFAULT '',
    computed_at TEXT,
    pending_since TEXT,
    fail_count INTEGER NOT NULL DEFAULT 0,
    next_due TEXT,
    note TEXT,
    PRIMARY KEY (project, node)
);

CREATE TABLE IF NOT EXISTS sync_events (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    project TEXT NOT NULL,
    kind TEXT NOT NULL,
    message TEXT NOT NULL,
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS missions (
    id TEXT PRIMARY KEY,
    project TEXT NOT NULL,
    card_id TEXT NOT NULL,
    package TEXT NOT NULL,
    title TEXT NOT NULL,
    trigger_by TEXT NOT NULL,
    state TEXT NOT NULL,
    code_key TEXT NOT NULL DEFAULT '',
    runs INTEGER NOT NULL DEFAULT 0,
    verdict TEXT NOT NULL DEFAULT '',
    reason TEXT NOT NULL DEFAULT '',
    steps_json TEXT NOT NULL DEFAULT '[]',
    result_json TEXT NOT NULL DEFAULT '{}',
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS lessons (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    project TEXT NOT NULL,
    package TEXT NOT NULL,
    to_version TEXT NOT NULL,
    result TEXT NOT NULL,
    reason TEXT NOT NULL DEFAULT '',
    code_key TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL,
    UNIQUE(project, package, to_version, result)
);

CREATE INDEX IF NOT EXISTS idx_missions_state ON missions(state, updated_at);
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

    def start_run(self, run_id: str, trigger: str = "manual", project: Optional[str] = None) -> None:
        self.conn.execute(
            "INSERT OR REPLACE INTO agent_runs (id, status, trigger, started_at, summary_json) VALUES (?, 'running', ?, ?, ?)",
            (run_id, trigger, _now(), json.dumps({"project": project} if project else {})),
        )
        self.conn.commit()

    def get_run(self, run_id: str) -> Optional[Dict[str, Any]]:
        r = self.conn.execute("SELECT * FROM agent_runs WHERE id = ?", (run_id,)).fetchone()
        if not r:
            return None
        d = dict(r)
        d["summary"] = json.loads(d.pop("summary_json") or "{}")
        return d

    def expire_stale_runs(self, max_age_s: int = 3600) -> int:
        """Lease: a run left 'running' longer than ``max_age_s`` is marked expired."""
        cutoff = (datetime.now(timezone.utc).timestamp() - max_age_s)
        n = 0
        for r in self.conn.execute("SELECT id, started_at FROM agent_runs WHERE status = 'running'").fetchall():
            try:
                if datetime.fromisoformat(r["started_at"]).timestamp() < cutoff:
                    self.conn.execute("UPDATE agent_runs SET status = 'expired', finished_at = ? WHERE id = ?", (_now(), r["id"]))
                    n += 1
            except ValueError:
                continue
        self.conn.commit()
        return n

    # --- v2 artifacts -------------------------------------------------------
    def save_dossier(self, project: str, body: Dict[str, Any], run_id: str) -> None:
        self.conn.execute(
            "INSERT OR REPLACE INTO dossiers (project, run_id, repo_hash, body_json, updated_at) VALUES (?, ?, ?, ?, ?)",
            (project, run_id, body.get("repo_hash", ""), json.dumps(body, default=str), _now()),
        )
        self.conn.commit()

    def get_dossier(self, project: str) -> Optional[Dict[str, Any]]:
        r = self.conn.execute("SELECT body_json, updated_at FROM dossiers WHERE project = ?", (project,)).fetchone()
        if not r:
            return None
        d = json.loads(r["body_json"])
        d["updated_at"] = r["updated_at"]
        return d

    def list_dossier_projects(self) -> List[str]:
        return [r[0] for r in self.conn.execute("SELECT project FROM dossiers ORDER BY project").fetchall()]

    def save_cards(self, project: str, run_id: str, cards: List[Dict[str, Any]]) -> None:
        """Upsert this run's cards; cards not seen in this run are marked resolved.
        ``first_seen`` survives across runs so the UI can say "open since"."""
        now = _now()
        ids = []
        for c in cards:
            ids.append(c["id"])
            row = self.conn.execute("SELECT first_seen, status FROM cards WHERE id = ? AND project = ?", (c["id"], project)).fetchone()
            first = row["first_seen"] if row else now
            status = row["status"] if row and row["status"] in ("approved", "dismissed") else "open"
            c["first_seen"] = first
            self.conn.execute(
                "INSERT OR REPLACE INTO cards (id, project, run_id, severity, body_json, first_seen, last_seen, status) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                (c["id"], project, run_id, c["severity"], json.dumps(c, default=str), first, now, status),
            )
        q = "UPDATE cards SET status = 'resolved' WHERE project = ? AND status = 'open'"
        if ids:
            q += " AND id NOT IN (%s)" % ",".join("?" * len(ids))
        self.conn.execute(q, (project, *ids))
        self.conn.commit()

    def open_cards(self, project: Optional[str] = None) -> List[Dict[str, Any]]:
        q = "SELECT body_json, first_seen, status FROM cards WHERE status IN ('open', 'approved')"
        args: tuple = ()
        if project:
            q += " AND project = ?"
            args = (project,)
        out = []
        for r in self.conn.execute(q, args).fetchall():
            d = json.loads(r["body_json"])
            d["first_seen"] = r["first_seen"]
            d["status"] = r["status"]
            out.append(d)
        return out

    def get_card(self, card_id: str) -> Optional[Dict[str, Any]]:
        r = self.conn.execute("SELECT body_json, status FROM cards WHERE id = ?", (card_id,)).fetchone()
        if not r:
            return None
        d = json.loads(r["body_json"])
        d["status"] = r["status"]
        return d

    def save_cards_patch(self, card_id: str, project: str, patch: Dict[str, Any]) -> None:
        r = self.conn.execute("SELECT body_json FROM cards WHERE id = ? AND project = ?", (card_id, project)).fetchone()
        if not r:
            return
        body = json.loads(r[0])
        body["patch"] = patch
        self.conn.execute("UPDATE cards SET body_json = ? WHERE id = ? AND project = ?", (json.dumps(body, default=str), card_id, project))
        self.conn.commit()

    def set_card_status(self, card_id: str, status: str) -> None:
        self.conn.execute("UPDATE cards SET status = ? WHERE id = ?", (status, card_id))
        self.conn.commit()

    def save_charts(self, project: str, run_id: str, charts: List[Dict[str, Any]]) -> None:
        for c in charts:
            self.conn.execute(
                "INSERT OR REPLACE INTO chart_specs (id, project, run_id, body_json, updated_at) VALUES (?, ?, ?, ?, ?)",
                (c["id"], project, run_id, json.dumps(c, default=str), _now()),
            )
        self.conn.commit()

    def charts_for(self, project: str) -> List[Dict[str, Any]]:
        return [json.loads(r[0]) for r in self.conn.execute(
            "SELECT body_json FROM chart_specs WHERE project = ? ORDER BY id", (project,)).fetchall()]

    def save_metas(self, project: str, metas: Dict[str, Dict[str, Any]]) -> None:
        for pkg, body in metas.items():
            self.conn.execute(
                "INSERT OR REPLACE INTO package_meta (project, package, body_json, updated_at) VALUES (?, ?, ?, ?)",
                (project, pkg, json.dumps(body, default=str), _now()),
            )
        self.conn.commit()

    def metas_for(self, project: str) -> Dict[str, Dict[str, Any]]:
        return {r[0]: json.loads(r[1]) for r in self.conn.execute(
            "SELECT package, body_json FROM package_meta WHERE project = ?", (project,)).fetchall()}

    def save_brief(self, date: str, body: Dict[str, Any]) -> None:
        self.conn.execute("INSERT OR REPLACE INTO briefs (date, body_json, created_at) VALUES (?, ?, ?)",
                          (date, json.dumps(body, default=str), _now()))
        self.conn.commit()

    def latest_brief(self) -> Optional[Dict[str, Any]]:
        r = self.conn.execute("SELECT body_json FROM briefs ORDER BY date DESC LIMIT 1").fetchone()
        return json.loads(r[0]) if r else None

    def briefs_since(self, date: str) -> List[Dict[str, Any]]:
        """Saved daily briefs from ``date`` (YYYY-MM-DD) on, oldest first."""
        rows = self.conn.execute("SELECT date, body_json FROM briefs WHERE date >= ? ORDER BY date", (date,)).fetchall()
        return [{"date": r[0], **json.loads(r[1])} for r in rows]

    def save_matches(self, project: str, matches: List[Dict[str, Any]]) -> None:
        self.conn.execute("DELETE FROM matches WHERE project = ?", (project,))
        for m in matches:
            self.conn.execute("INSERT OR REPLACE INTO matches (id, project, body_json, updated_at) VALUES (?, ?, ?, ?)",
                              (m["id"], project, json.dumps(m, default=str), _now()))
        self.conn.commit()

    def matches_for(self, project: Optional[str] = None) -> List[Dict[str, Any]]:
        q, args = "SELECT body_json FROM matches", ()
        if project:
            q, args = q + " WHERE project = ?", (project,)
        return [json.loads(r[0]) for r in self.conn.execute(q, args).fetchall()]

    def record_approval(self, card_id: str, project: str, status: str, branch: Optional[str] = None, detail: str = "") -> None:
        self.conn.execute(
            "INSERT OR REPLACE INTO approvals (card_id, project, branch, status, detail, created_at) VALUES (?, ?, ?, ?, ?, ?)",
            (card_id, project, branch, status, detail, _now()),
        )
        self.conn.commit()

    # --- change-only notifications -------------------------------------------
    def new_or_worse(self, cards: List[Dict[str, Any]]) -> List[str]:
        rank = {"critical": 0, "high": 1, "plan": 2, "fyi": 3}
        out = []
        for c in cards:
            r = self.conn.execute("SELECT severity FROM notified_cards WHERE card_id = ?", (c["id"],)).fetchone()
            if not r or rank.get(c["severity"], 9) < rank.get(r[0], 9):
                out.append(c["id"])
        return out

    def mark_notified(self, cards: List[Dict[str, Any]]) -> None:
        for c in cards:
            self.conn.execute("INSERT OR REPLACE INTO notified_cards (card_id, severity, notified_at) VALUES (?, ?, ?)",
                              (c["id"], c["severity"], _now()))
        self.conn.commit()

    # --- Synchronizer fact graph ---------------------------------------------
    def get_fact(self, project: str, node: str) -> Dict[str, Any]:
        r = self.conn.execute("SELECT * FROM facts WHERE project = ? AND node = ?", (project, node)).fetchone()
        return dict(r) if r else {"project": project, "node": node, "input_hash": "", "output_hash": "",
                                  "computed_at": None, "pending_since": None, "fail_count": 0, "next_due": None, "note": None}

    def put_fact(self, project: str, node: str, **fields: Any) -> None:
        cur = self.get_fact(project, node)
        cur.update(fields)
        self.conn.execute(
            "INSERT OR REPLACE INTO facts (project, node, input_hash, output_hash, computed_at, pending_since, fail_count, next_due, note) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (project, node, cur["input_hash"] or "", cur["output_hash"] or "", cur["computed_at"], cur["pending_since"],
             int(cur["fail_count"] or 0), cur["next_due"], cur["note"]),
        )
        self.conn.commit()

    def facts_for(self, project: Optional[str] = None) -> List[Dict[str, Any]]:
        q, a = "SELECT * FROM facts", ()
        if project:
            q, a = q + " WHERE project = ?", (project,)
        return [dict(r) for r in self.conn.execute(q + " ORDER BY project, node", a).fetchall()]

    def add_sync_event(self, project: str, kind: str, message: str) -> int:
        cur = self.conn.execute("INSERT INTO sync_events (project, kind, message, created_at) VALUES (?, ?, ?, ?)",
                                (project, kind, message, _now()))
        self.conn.commit()
        return int(cur.lastrowid)

    def sync_events_since(self, after_id: int = 0, limit: int = 50) -> List[Dict[str, Any]]:
        return [dict(r) for r in self.conn.execute(
            "SELECT * FROM sync_events WHERE id > ? ORDER BY id ASC LIMIT ?", (int(after_id), int(limit))).fetchall()]

    def recent_sync_events(self, limit: int = 30) -> List[Dict[str, Any]]:
        return [dict(r) for r in self.conn.execute(
            "SELECT * FROM sync_events ORDER BY id DESC LIMIT ?", (int(limit),)).fetchall()]

    def llm_calls_today(self) -> Dict[str, int]:
        day = datetime.now(timezone.utc).date().isoformat()
        r = self.conn.execute(
            "SELECT COUNT(*), COALESCE(SUM(prompt_tokens + completion_tokens), 0) FROM llm_usage WHERE created_at >= ?",
            (day,),
        ).fetchone()
        return {"calls": int(r[0]), "tokens": int(r[1])}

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


class LiveOnly:
    """The same store, without projects that are no longer in the list. Their records stay in the file, unseen."""

    def __init__(self, store: AgentStore, names: List[str]):
        self._store, self._names = store, set(names)

    def __getattr__(self, k: str) -> Any:
        return getattr(self._store, k)

    def open_cards(self, project: Optional[str] = None) -> List[Dict[str, Any]]:
        return [c for c in self._store.open_cards(project) if not self._names or c.get("project") in self._names]

    def list_dossier_projects(self) -> List[str]:
        return [n for n in self._store.list_dossier_projects() if not self._names or n in self._names]
