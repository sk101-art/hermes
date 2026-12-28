"""Missions: HERMES picks its own work, finishes it, and has the result waiting.

A mission is one fix, taken from "found" to "proved, press to keep". It starts when you ask, when a file changes, when
a new flaw appears, or at night. How far HERMES may go is set per project:

  watch    look only; you start every fix test yourself (this is how every project begins)
  prepare  test fixes in private copies without being asked, and have them ready
  notify   the same, and tell you when one is ready

At no level does it merge, push, or change a file in your folder. A branch is made only when you press the button.

Memory: what happened to earlier fixes (failed, kept, thrown away, undone) is written down as lessons and read before
the next plan, so the same dead end is not walked twice."""
from __future__ import annotations

import json
import re
import threading
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Tuple

LEVELS = ("watch", "prepare", "notify")
WORK_LOCK = threading.Lock()  # one test at a time: they are heavy
MAX_PER_DAY = 12
QUIET_STATES = ("queued", "running")


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _iso() -> str:
    return _now().isoformat()


def code_key(root: str | Path) -> str:
    """Changes when the project's code or package lists change. A proof only counts for the code it was made from."""
    from app.agents.synchronizer import fingerprints

    fp = fingerprints(root)
    return fp["tree"] + fp["manifests"] if not fp.get("missing") else ""


def _row(r: Any) -> Dict[str, Any]:
    d = dict(r)
    d["steps"] = json.loads(d.pop("steps_json") or "[]")
    d["result"] = json.loads(d.pop("result_json") or "{}")
    return d


class Missions:
    def __init__(self, store: Any):
        self.st, self.db = store, store.conn

    # --- how far HERMES may go
    def level(self, project: str) -> str:
        v = self.st.get_fact(project, "level").get("note")
        return v if v in LEVELS else "watch"

    def set_level(self, project: str, level: str) -> str:
        if level not in LEVELS:
            raise ValueError("unknown level")
        self.st.put_fact(project, "level", note=level, computed_at=_iso())
        return level

    # --- the list
    def get(self, mid: str) -> Optional[Dict[str, Any]]:
        r = self.db.execute("SELECT * FROM missions WHERE id = ?", (mid,)).fetchone()
        return _row(r) if r else None

    def for_card(self, card_id: str) -> Optional[Dict[str, Any]]:
        r = self.db.execute("SELECT * FROM missions WHERE card_id = ? ORDER BY created_at DESC LIMIT 1", (card_id,)).fetchone()
        return _row(r) if r else None

    def recent(self, limit: int = 30, project: Optional[str] = None) -> List[Dict[str, Any]]:
        q, a = "SELECT * FROM missions", ()  # type: ignore[var-annotated]
        if project:
            q, a = q + " WHERE project = ?", (project,)
        return [_row(r) for r in self.db.execute(q + " ORDER BY updated_at DESC LIMIT ?", (*a, limit)).fetchall()]

    def queue(self, card: Dict[str, Any], by: str, key: str) -> Dict[str, Any]:
        cur = self.for_card(card["id"])
        if cur and cur["state"] in QUIET_STATES:
            return cur
        mid, p = uuid.uuid4().hex[:12], card["patch"]
        self.db.execute("INSERT INTO missions (id, project, card_id, package, title, trigger_by, state, code_key, created_at, updated_at) VALUES (?,?,?,?,?,?,?,?,?,?)",
                        (mid, card["project"], card["id"], p["package"], f"Update {p['package']} to {p['version']}", by, "queued", key, _iso(), _iso()))
        self.db.commit()
        return self.get(mid)  # type: ignore[return-value]

    def update(self, mid: str, **f: Any) -> None:
        for a, b in (("steps", "steps_json"), ("result", "result_json")):
            if a in f:
                f[b] = json.dumps(f.pop(a), default=str)
        f["updated_at"] = _iso()
        self.db.execute(f"UPDATE missions SET {', '.join(k + ' = ?' for k in f)} WHERE id = ?", (*f.values(), mid))
        self.db.commit()

    def stop(self, mid: str) -> bool:
        m = self.get(mid)
        if not m or m["state"] != "queued":
            return False
        self.update(mid, state="stopped", reason="You stopped it.")
        return True

    def rescue(self) -> int:
        """After a crash or restart: a mission left half-way gets one more go, then is put aside."""
        n = 0
        for r in self.db.execute("SELECT id, runs FROM missions WHERE state = 'running'").fetchall():
            self.update(r["id"], **({"state": "queued"} if r["runs"] < 2 else {"state": "stopped", "reason": "HERMES was closed twice while testing this, so it was put aside."}))
            n += 1
        return n

    # --- memory
    def learn(self, project: str, package: str, version: str, result: str, reason: str = "", key: str = "") -> None:
        self.db.execute("INSERT INTO lessons (project, package, to_version, result, reason, code_key, created_at) VALUES (?,?,?,?,?,?,?) "
                        "ON CONFLICT(project, package, to_version, result) DO UPDATE SET reason = excluded.reason, code_key = excluded.code_key, created_at = excluded.created_at",
                        (project, package, version, result, reason[:400], key, _iso()))
        self.db.commit()

    def lessons(self, project: str, package: str, key: str = "") -> List[Dict[str, Any]]:
        """What to remember before planning this fix, this project's own history first, in words a person can read."""
        word = {"Breaks tests": "did not work with the code", "Review needed": "needed a person to look", "Safe to merge": "was proved", "kept": "was kept by you",
                "thrown away": "was thrown away by you", "undone": "was undone after you kept it", "hidden": "was hidden by you"}
        out = []
        for r in self.db.execute("SELECT * FROM lessons WHERE package = ? ORDER BY (project = ?) DESC, created_at DESC LIMIT 12", (package, project)).fetchall():
            mine = r["project"] == project
            when = r["created_at"][:10]
            out.append({"project": r["project"], "to": r["to_version"], "result": r["result"], "reason": r["reason"], "same_code": bool(mine and key and r["code_key"] == key), "mine": mine,
                        "text": f"Remembered: on {when}, {'the safe version of ' + package if r['to_version'] == 'a safe version' else package + ' ' + r['to_version']} {word.get(r['result'], r['result'])}{'' if mine else ' in ' + r['project']}."})
        return out

    def read_back(self, project: str, root: str | Path) -> List[str]:
        """What became of the branches you approved: kept, thrown away, or kept and later undone."""
        from app.agents.approve import _git

        root = Path(root)
        rows = self.db.execute("SELECT * FROM approvals WHERE project = ? AND branch IS NOT NULL AND status IN ('created', 'kept')", (project,)).fetchall()
        news: List[str] = []
        if not rows or _git(root, "rev-parse", "--is-inside-work-tree").returncode != 0:
            return news
        for r in rows:
            m = re.match(r"hermes/fix-(.+)-(\d[\w.]*)$", r["branch"])
            card = self.st.get_card(r["card_id"]) or {}
            patch = card.get("patch") or {}
            if not m or not patch:
                continue
            f = root / patch["file"]
            text = f.read_text(encoding="utf-8", errors="ignore") if f.exists() else ""
            here = re.search(r"[\"']?" + re.escape(patch["package"]) + r"[\"']?(?:\[[^\]]*\])?\s*(?:[:=<>~!]=?)+\s*[\"']?[\^~>=v ]*(\d[\w.]*)", text, re.I)
            ver = m.group(2)
            has = bool(here and _ge(here.group(1), ver))
            exists = _git(root, "rev-parse", "--verify", "--quiet", f"refs/heads/{r['branch']}").returncode == 0
            state = r["status"]
            if state == "created" and has:
                state = "kept"
            elif state == "kept" and not has:
                state = "undone"
            elif state == "created" and not exists:
                state = "thrown away"
            if state != r["status"]:
                self.learn(project, patch["package"], ver, state, key=code_key(root))
                self.db.execute("UPDATE approvals SET status = ? WHERE card_id = ?", (state, r["card_id"]))
                self.db.commit()
                news.append(f"{patch['package']} {ver} was {state}")
        return news

    # --- choosing work
    def plan(self, projects: List[Tuple[str, str]], limit: int = 3) -> List[Dict[str, Any]]:
        """Fixes worth preparing now: allowed, not already tested on this code, not refused by you before."""
        day = (_now() - timedelta(hours=24)).isoformat()
        used = self.db.execute("SELECT COUNT(*) FROM missions WHERE created_at >= ? AND trigger_by != 'you'", (day,)).fetchone()[0]
        room = min(limit, MAX_PER_DAY - used)
        found: List[Tuple[tuple, Dict[str, Any], str]] = []
        for name, path in projects:
            if self.level(name) == "watch":
                continue
            key = code_key(path)
            if not key:
                continue
            for c in self.st.open_cards(name):
                if c.get("kind") != "security" or not c.get("patch") or c.get("status") == "approved" or c.get("severity") == "fyi":
                    continue
                last = self.for_card(c["id"])
                if last and (last["state"] in QUIET_STATES or last["code_key"] == key):
                    continue
                past = self.lessons(name, c["patch"]["package"])
                if any(x["mine"] and x["result"] in ("thrown away", "undone") and x["to"] == str(c["patch"]["version"]) for x in past):
                    continue
                call = ((c.get("facts") or {}).get("call_check") or {}).get("outcome", "")
                rank = ({"critical": 0, "high": 1, "plan": 2}.get(c["severity"], 3), c.get("exposure") == "dev", call != "called")
                found.append((rank, c, key))
        found.sort(key=lambda x: x[0])
        return [self.queue(c, "code changed" if (self.for_card(c["id"]) or {}).get("code_key") else "new flaw", key) for _r, c, key in found[:max(0, room)]]

    def next_up(self) -> Optional[Dict[str, Any]]:
        r = self.db.execute("SELECT * FROM missions WHERE state = 'queued' ORDER BY (trigger_by = 'you') DESC, created_at LIMIT 1").fetchone()
        return _row(r) if r else None

    # --- doing it
    def run(self, mid: str, root: str, client: Any = None, use_network: bool = True, prove: Optional[Callable] = None, cache: Any = None) -> Dict[str, Any]:
        """Run one mission to its end. Never raises; whatever happens is written down."""
        m = self.get(mid)
        if not m:
            return {}
        card = self.st.get_card(m["card_id"])
        if not card or not card.get("patch"):
            self.update(mid, state="stopped", reason="The problem is gone, so there is nothing to fix.")
            return self.get(mid) or {}
        key = code_key(root)
        self.update(mid, state="running", runs=m["runs"] + 1, code_key=key, steps=[])
        pk = card["patch"]["package"]
        self.st.add_sync_event(card["project"], "mission", f"Started on the fix for {pk}.")
        if prove is None:
            from app.agents.proof import prove  # type: ignore[assignment]
        assert prove is not None
        try:
            versions, notes = _versions_and_notes(card, use_network, cache)
            res = prove(root, card, client=client, on_steps=lambda s: self.update(mid, steps=s), lessons=self.lessons(card["project"], pk, key), versions=versions, notes=notes)
        except Exception as exc:
            res = {"ok": False, "verdict": "Review needed", "reason": f"The test stopped early ({type(exc).__name__}).", "steps": (self.get(mid) or {}).get("steps") or []}
        res["code_key"] = key
        res["tested_at"] = _iso()
        for t in res.get("tries") or []:
            self.learn(card["project"], pk, str(t["version"]), t["verdict"], t["reason"], key)
        state = "ready" if res.get("verdict") == "Safe to merge" else "needs you"
        self.update(mid, state=state, verdict=res.get("verdict", ""), reason=res.get("reason", ""), steps=res.pop("steps", []), result=res)
        self.st.put_fact(card["project"], f"proof:{card['id']}", note=json.dumps(res, default=str), computed_at=_iso())
        self.st.add_sync_event(card["project"], "ready" if state == "ready" and self.level(card["project"]) == "notify" else "mission", f"Fix for {pk}: {res.get('verdict')}. {res.get('reason', '')}")
        return self.get(mid) or {}


def _ge(a: str, b: str) -> bool:
    k = lambda v: tuple(int(x) for x in re.findall(r"\d+", v)[:3])  # noqa: E731
    return k(a) >= k(b)


def _versions_and_notes(card: Dict[str, Any], use_network: bool, cache: Any) -> Tuple[List[str], str]:
    """Other versions that could be tried, and what the release notes say, for the planner."""
    facts, p = card.get("facts") or {}, card["patch"]
    notes = str(facts.get("impact_summary") or "")
    if not use_network:
        return [], notes
    try:
        from app.agents.scout.meta import fetch_package_meta, fetch_release_notes

        meta = fetch_package_meta(facts.get("ecosystem", ""), p["package"], cache) or {}
        vs = list((meta.get("releases") or {}).keys()) if isinstance(meta.get("releases"), dict) else [str(meta.get("latest") or "")]
        if meta.get("repo") and not notes:
            rel = fetch_release_notes(meta["repo"], cache=cache) or []
            notes = "\n".join(f"{r.get('tag', '')}: {str(r.get('body') or '')[:600]}" for r in rel[:6] if isinstance(r, dict))
        return [v for v in vs if v], notes[:4000]
    except Exception:
        return [], notes


# --- the worker ------------------------------------------------------------------------------------------------

_thread: Optional[threading.Thread] = None
_stop, _wake = threading.Event(), threading.Event()


def wake() -> None:
    _wake.set()


def work_once(open_store: Callable[[], Any], projects: Callable[[], List[Tuple[str, str]]], make_client: Callable[[Any], Any], cache_path: str = "", choose: bool = True) -> Optional[Dict[str, Any]]:
    """One pass: read back what became of old fixes, pick new work, do the first mission in line."""
    if not WORK_LOCK.acquire(blocking=False):
        return None
    st = open_store()
    try:
        ms, projs = Missions(st), projects()
        if choose:
            for name, path in projs:
                for line in ms.read_back(name, path):
                    st.add_sync_event(name, "memory", f"Remembered: {line}.")
            ms.plan(projs)
        m = ms.next_up()
        if not m:
            return None
        root = dict(projs).get(m["project"])
        if not root:
            ms.update(m["id"], state="stopped", reason="The project folder is not listed any more.")
            return ms.get(m["id"])
        from app.agents.synchronizer import Synchronizer

        client = make_client(st) if Synchronizer._quota_ok(st) else None  # low on free AI use: carry on without it
        cache = None
        if cache_path:
            from app.agents.scout.fetcher import HttpCache

            cache = HttpCache(cache_path)
        try:
            return ms.run(m["id"], root, client=client, cache=cache)
        finally:
            if cache is not None:
                cache.close()
    finally:
        st.close()
        WORK_LOCK.release()


def start_background(open_store: Callable[[], Any], projects: Callable[[], List[Tuple[str, str]]], make_client: Callable[[Any], Any], cache_path: str = "", every_s: int = 60, choose: bool = True) -> bool:
    global _thread
    if _thread and _thread.is_alive():
        return False
    _stop.clear()
    st = open_store()
    try:
        Missions(st).rescue()
    finally:
        st.close()

    def loop() -> None:
        while not _stop.is_set():
            try:
                did = work_once(open_store, projects, make_client, cache_path, choose)
            except Exception as exc:  # the worker must outlive any one bad mission
                print(f"[HERMES] A mission stopped: {type(exc).__name__}: {exc}", flush=True)
                did = None
            if not did:
                _wake.wait(every_s)
                _wake.clear()

    _thread = threading.Thread(target=loop, name="hermes-missions", daemon=True)
    _thread.start()
    return True


def stop_background() -> None:
    _stop.set()
    _wake.set()
