"""Cached external signal fetcher for Scout (PyPI advisories, npm audit)."""
from __future__ import annotations

import json
import sqlite3
import subprocess
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional

import requests
from pydantic import BaseModel, Field


class Signal(BaseModel):
    source: str
    kind: str
    subject: str
    version: Optional[str] = None
    url: Optional[str] = None
    fetched_at: str = Field(default_factory=lambda: datetime.now(timezone.utc).isoformat())
    payload: Dict[str, Any] = Field(default_factory=dict)


class HttpCache:
    """SQLite TTL cache in data/cache.db (never touches data/tech_intel.db)."""

    def __init__(self, db_path: str | Path = "data/cache.db"):
        self.db_path = Path(db_path)
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self.conn = sqlite3.connect(str(self.db_path), check_same_thread=False)
        self.conn.execute(
            "CREATE TABLE IF NOT EXISTS http_cache (key TEXT PRIMARY KEY, expires_at REAL NOT NULL, body TEXT NOT NULL)"
        )
        self.conn.commit()

    def get(self, key: str) -> Optional[Any]:
        row = self.conn.execute("SELECT expires_at, body FROM http_cache WHERE key = ?", (key,)).fetchone()
        if not row or row[0] < time.time():
            return None
        return json.loads(row[1])

    def set(self, key: str, value: Any, ttl_seconds: int = 21600) -> None:
        self.conn.execute(
            "INSERT OR REPLACE INTO http_cache (key, expires_at, body) VALUES (?, ?, ?)",
            (key, time.time() + ttl_seconds, json.dumps(value)),
        )
        self.conn.commit()

    def close(self) -> None:
        self.conn.close()


def fetch_pypi_advisories(
    package: str,
    version: str,
    cache: Optional[HttpCache] = None,
    timeout_s: float = 8.0,
) -> Optional[Signal]:
    """Fetch OSV advisories from PyPI JSON API (fallback when api.osv.dev is blocked)."""
    url = f"https://pypi.org/pypi/{package}/{version}/json"
    cache_key = f"pypi:{package}=={version}"
    if cache:
        hit = cache.get(cache_key)
        if hit is not None:
            return Signal(source="pypi", kind="advisories", subject=package, version=version, url=url, payload=hit)
    try:
        resp = requests.get(url, timeout=timeout_s)
        if resp.status_code != 200:
            return None
        data = resp.json()
        vulns = data.get("vulnerabilities") or []
        payload = {"vulnerabilities": vulns, "latest_version": (data.get("info") or {}).get("version")}
        if cache:
            cache.set(cache_key, payload, ttl_seconds=21600)
        return Signal(source="pypi", kind="advisories", subject=package, version=version, url=url, payload=payload)
    except Exception:
        return None


def fetch_npm_audit(project_dir: str | Path, timeout_s: float = 20.0) -> Optional[Signal]:
    """Run ``npm audit --json`` inside ``project_dir`` and return structured vulnerabilities."""
    p = Path(project_dir)
    if not (p / "package-lock.json").exists():
        return None
    try:
        proc = subprocess.run(
            ["npm", "audit", "--json"],
            cwd=str(p),
            capture_output=True,
            text=True,
            timeout=timeout_s,
            shell=True,
        )
        if not proc.stdout.strip():
            return None
        data = json.loads(proc.stdout)
        return Signal(
            source="npm_audit",
            kind="advisories",
            subject=p.name,
            url=None,
            payload={"vulnerabilities": data.get("vulnerabilities") or {}, "metadata": data.get("metadata") or {}},
        )
    except Exception:
        return None
