"""Synchronizer (agent 10): keeps every page true without anyone pressing Sync.

It owns *when* each agent runs and *what* it re-runs, using four ideas:

1. Fingerprints, not timers. Each project gets cheap local fingerprints (source tree,
   manifests/lockfiles, README, git HEAD). Reading them costs no network and no LLM.
2. Debounce + early cutoff. A change must be stable for ``debounce_s`` before work
   starts. The Cartographer then re-reads the project locally; if the user-visible
   result (capabilities + manifests) has the same hash as before, propagation stops:
   no Scout, no Interpreter, no LLM. Only real changes reach the expensive agents.
3. Tiered-by-risk cadence. Advisories for packages that ship in a critical/high card are
   re-checked hourly (their cache entries are expired), other projects every 6 h;
   slow sources (licenses, Scorecard, registry metadata) ride on their cache TTLs.
4. Budgets everywhere. Freshness budgets per page decide what is overdue; a quota
   governor defers optional LLM work (Matchmaker) near the free limit; failures back
   off 1 h → 6 h → 24 h and never block other projects.

Every decision is written to ``sync_events`` (shown in the UI and streamed over SSE).
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import threading
import time
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Tuple

RUN_LOCK = threading.Lock()  # shared with /agents/run so a manual and an automatic run never overlap

MANIFEST_NAMES = {"package.json", "package-lock.json", "pnpm-lock.yaml", "yarn.lock", "requirements.txt", "pyproject.toml",
                  "poetry.lock", "uv.lock", "pom.xml", "build.gradle", "go.mod", "go.sum", "cargo.toml", "cargo.lock"}
SOURCE_EXT = {".py", ".js", ".jsx", ".ts", ".tsx", ".mjs", ".cjs", ".java", ".kt", ".go", ".rs", ".prisma", ".yml", ".yaml"}
IGNORED_DIRS = {"node_modules", "dist", "build", "out", "coverage", "target", "__pycache__", "site-packages", "vendor"}

PAGE_BUDGET_H = {"brief": 6, "project": 24, "radar": 48}
ADVISORY_TIER_H = {"urgent": 1, "normal": 6}
BACKOFF_H = [1, 6, 24]
QUOTA_DEFER_SHARE = 0.8
FREE_DAILY_REQUESTS = 1000


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _iso(d: datetime) -> str:
    return d.isoformat()


def _parse(s: Optional[str]) -> Optional[datetime]:
    if not s:
        return None
    try:
        d = datetime.fromisoformat(s)
        return d if d.tzinfo else d.replace(tzinfo=timezone.utc)
    except ValueError:
        return None


def freshness_word(updated_at: Optional[str], budget_h: float, now: Optional[datetime] = None) -> Dict[str, Any]:
    """Plain word for how current something is, relative to its budget."""
    d = _parse(updated_at)
    if not d:
        return {"word": "Never updated", "tone": "poor", "age_min": None}
    age_h = ((now or _now()) - d).total_seconds() / 3600
    if age_h <= budget_h / 2:
        word, tone = "Fresh", "excellent"
    elif age_h <= budget_h:
        word, tone = "Current", "good"
    elif age_h <= budget_h * 2:
        word, tone = "Ageing", "fair"
    else:
        word, tone = "Stale", "poor"
    return {"word": word, "tone": tone, "age_min": round(age_h * 60)}


# --- fingerprints (local, no network) -----------------------------------------------

def fingerprints(root: str | Path, max_files: int = 25000) -> Dict[str, str]:
    root = Path(root)
    tree, man, readme = hashlib.sha256(), hashlib.sha256(), hashlib.sha256()
    n = 0
    if not root.is_dir():
        return {"tree": "", "manifests": "", "readme": "", "head": "", "missing": "1"}
    for dp, dirs, files in os.walk(root):
        dirs[:] = sorted(d for d in dirs if not d.startswith(".") and d.lower() not in IGNORED_DIRS
                         and not d.startswith(("venv", ".venv")))
        for fn in sorted(files):
            p = Path(dp) / fn
            low = fn.lower()
            try:
                stt = p.stat()
            except OSError:
                continue
            rel = p.relative_to(root).as_posix()
            if low in MANIFEST_NAMES or (low.startswith("requirements") and low.endswith(".txt")):
                try:
                    man.update(rel.encode() + b"\0" + p.read_bytes())
                except OSError:
                    pass
            elif low.startswith("readme"):
                readme.update(f"{rel}:{stt.st_size}:{stt.st_mtime_ns}".encode())
            elif p.suffix.lower() in SOURCE_EXT:
                tree.update(f"{rel}:{stt.st_size}:{stt.st_mtime_ns}".encode())
            n += 1
            if n >= max_files:
                break
    head = ""
    git_head = root / ".git" / "HEAD"
    try:
        ref = git_head.read_text(encoding="utf-8").strip()
        if ref.startswith("ref:"):
            rp = root / ".git" / ref.split(" ", 1)[1]
            head = rp.read_text(encoding="utf-8").strip() if rp.exists() else ref
        else:
            head = ref
    except OSError:
        pass
    return {"tree": tree.hexdigest()[:16], "manifests": man.hexdigest()[:16], "readme": readme.hexdigest()[:16], "head": head[:16]}


def visible_hash(dossier: Dict[str, Any]) -> str:
    """Hash of what a person would notice: capabilities, stack, README summary."""
    payload = {"caps": [(c.get("text"), c.get("status")) for c in dossier.get("capabilities") or []],
               "infra": dossier.get("infra"), "summary": dossier.get("summary"), "deps": len(dossier.get("dependencies") or [])}
    return hashlib.sha256(json.dumps(payload, sort_keys=True, default=str).encode()).hexdigest()[:16]


# --- the agent ---------------------------------------------------------------------

class Synchronizer:
    def __init__(self, db_path: Optional[str], agents_db: str | Path, cache_db: str | Path,
                 projects_fn: Optional[Callable[[], List[Tuple[str, str]]]] = None,
                 debounce_s: int = 20, use_network: bool = True, now_fn: Callable[[], datetime] = _now):
        self.db_path, self.agents_db, self.cache_db = db_path, str(agents_db), str(cache_db)
        self.debounce_s, self.use_network, self.now = debounce_s, use_network, now_fn
        from app.agents.daily import list_projects

        self.projects_fn = projects_fn or (lambda: list_projects(db_path))

    # Decide ------------------------------------------------------------------------
    def plan(self, store) -> List[Dict[str, Any]]:
        """What should run now, and why. Pure decision step (no agent runs here)."""
        now = self.now()
        actions: List[Dict[str, Any]] = []
        for name, path in self.projects_fn():
            fp = fingerprints(path)
            if fp.get("missing"):
                continue
            src = store.get_fact(name, "source")
            man = store.get_fact(name, "manifests")
            adv = store.get_fact(name, "advisories")
            due_backoff = _parse(src.get("next_due")) if src.get("fail_count") else None
            if due_backoff and now < due_backoff:
                continue
            if not src["computed_at"]:
                actions.append({"project": name, "path": path, "kind": "first_scan", "why": "never scanned", "fp": fp})
                continue
            code_changed = (src["input_hash"] != fp["tree"] + fp["readme"] + fp["head"])
            man_changed = man["input_hash"] != fp["manifests"]
            if code_changed or man_changed:
                pending = _parse(src.get("pending_since"))
                if not pending:
                    store.put_fact(name, "source", pending_since=_iso(now))
                    store.add_sync_event(name, "change_seen", "Change detected; waiting for edits to settle.")
                    continue
                if (now - pending).total_seconds() < self.debounce_s:
                    continue
                actions.append({"project": name, "path": path, "kind": "manifests" if man_changed else "code",
                                "why": "dependencies changed" if man_changed else "code changed", "fp": fp})
                continue
            nxt = _parse(adv.get("next_due"))
            if nxt and now >= nxt:
                actions.append({"project": name, "path": path, "kind": "advisories", "why": adv.get("note") or "advisory check due", "fp": fp})
        brief = store.latest_brief()
        b_age = freshness_word((brief or {}).get("run", {}).get("finished_at"), PAGE_BUDGET_H["brief"], now)
        if actions or b_age["tone"] in ("fair", "poor"):
            actions.append({"project": "*", "kind": "brief", "why": "projects changed" if actions else f"brief is {b_age['word'].lower()}"})
        from app.agents.similar import due

        waiting = [n for n, _p in self.projects_fn() if self.use_network and store.get_dossier(n) and due(store, n, now)]
        if waiting:  # one project per pass: GitHub allows only a few free searches a minute
            waiting.sort(key=lambda n: store.get_fact(n, "similar").get("computed_at") or "")
            actions.append({"project": waiting[0], "kind": "similar", "why": "daily look for projects like this one"})
        return actions

    @staticmethod
    def _quota_ok(store) -> bool:
        return store.llm_calls_today()["calls"] < FREE_DAILY_REQUESTS * QUOTA_DEFER_SHARE

    # Act ---------------------------------------------------------------------------
    def tick(self) -> Dict[str, Any]:
        """One pass: plan, then run what is needed. Never raises."""
        from app.agents.store import AgentStore

        if not RUN_LOCK.acquire(blocking=False):
            return {"skipped": "a run is already in progress", "actions": []}
        store = AgentStore(self.agents_db)
        done: List[Dict[str, Any]] = []
        try:
            actions = self.plan(store)
            if not actions:
                return {"actions": []}
            # New projects first, then dependency changes, then code, then scheduled checks: what a person just did shows up first.
            prio = {"first_scan": 0, "manifests": 1, "code": 2, "advisories": 3, "similar": 4, "brief": 5}
            actions.sort(key=lambda a: prio.get(a["kind"], 9))
            from app.agents.daily import build_and_save_brief, make_client

            client = make_client(store)
            batch_id = f"batch:sync-{uuid.uuid4().hex[:8]}"
            t0 = time.perf_counter()
            store.start_run(batch_id, trigger="sync", project="*")
            per_project, unchecked, radar, touched = [], [], None, False
            for a in actions:
                name = a["project"]
                try:
                    if a["kind"] in ("first_scan", "manifests", "code", "advisories"):
                        res = self._project(store, client, a, batch_id)
                        if res is not None:
                            per_project.append(res)
                            unchecked += [f"{name}: {u}" for u in res.get("unchecked") or []]
                            touched = True
                    elif a["kind"] == "similar":
                        from app.agents.similar import refresh

                        res = refresh(store, name, [n for n, _p in self.projects_fn()], client if self._quota_ok(store) else None, self.db_path, now=self.now(), use_network=self.use_network)
                        if res["new"]:
                            store.add_sync_event(name, "similar", f"Found {res['new']} new project{'s' if res['new'] != 1 else ''} like {name}.")
                    done.append({**{k: v for k, v in a.items() if k not in ("fp", "path")}, "status": "ok"})
                except Exception as exc:  # isolate failures per project
                    self._failed(store, name, exc)
                    done.append({"project": name, "kind": a["kind"], "status": "failed", "error": f"{type(exc).__name__}: {exc}"[:200]})
            if touched or any(a["kind"] == "brief" for a in actions):
                brief = build_and_save_brief(store, client, self.projects_fn(), batch_id, t0, per_project, unchecked, radar)
                store.add_sync_event("*", "brief", f"Daily Brief refreshed: {len(brief['do_today'])} to do, {len(brief['worth_knowing'])} worth knowing.")
            store.finish_run(batch_id, status="completed", summary={"sync_actions": done})
            if touched:
                from app.agents.missions import wake as wake_missions

                wake_missions()  # new facts may mean new work
            return {"batch_id": batch_id, "actions": done}
        finally:
            store.close()
            RUN_LOCK.release()

    def _project(self, store, client, a: Dict[str, Any], batch_id: str) -> Optional[Dict[str, Any]]:
        from app.agents.cartographer import build_dossier
        from app.agents.daily import process_project

        name, path, fp, now = a["project"], a["path"], a["fp"], self.now()
        if a["kind"] == "code":
            # Early cutoff: re-read locally; stop if nothing a person would notice changed.
            fresh = build_dossier(path, project_name=name).model_dump()
            old = store.get_dossier(name) or {}
            if visible_hash(fresh) == visible_hash(old):
                store.put_fact(name, "source", input_hash=fp["tree"] + fp["readme"] + fp["head"], computed_at=_iso(now),
                               pending_since=None, fail_count=0, note="code changed; nothing visible changed")
                store.add_sync_event(name, "early_cutoff", "Code changed, but no feature, dependency or README change: nothing else re-ran.")
                return None
        if a["kind"] == "advisories":
            self._expire_urgent_advisories(store, name)
        res = process_project(store, client, name, path, self.cache_db, self.agents_db, self.use_network, "sync", batch_id)
        d = store.get_dossier(name) or {}
        store.put_fact(name, "source", input_hash=fp["tree"] + fp["readme"] + fp["head"], output_hash=visible_hash(d),
                       computed_at=_iso(now), pending_since=None, fail_count=0, next_due=None, note=a["why"])
        store.put_fact(name, "manifests", input_hash=fp["manifests"], computed_at=_iso(now))
        urgent = [c for c in store.open_cards(name) if c.get("kind") == "security" and c.get("exposure") != "dev"
                  and c.get("severity") in ("critical", "high")]
        tier = "urgent" if urgent else "normal"
        store.put_fact(name, "advisories", computed_at=_iso(now), next_due=_iso(now + timedelta(hours=ADVISORY_TIER_H[tier])),
                       note=f"{'hourly' if tier == 'urgent' else '6-hourly'} check ({len(urgent)} urgent shipped finding{'s' if len(urgent) != 1 else ''})")
        sev = res.get("severities") or {}
        msg = {"first_scan": "Read for the first time", "manifests": "Packages changed, so security was checked again",
               "code": "Features changed, so the description was rewritten", "advisories": "Regular security check"}[a["kind"]]
        crit, high = sev.get("critical", 0), sev.get("high", 0)
        result = ("nothing urgent" if not (crit or high) else
                  ", ".join(x for x in (f"{crit} to fix now" if crit else "", f"{high} to fix soon" if high else "") if x))
        store.put_fact(name, "source", note=f"{msg}: {result}")
        store.add_sync_event(name, a["kind"], f"{msg}: {result}.")
        return res

    def _expire_urgent_advisories(self, store, project: str) -> None:
        """Force a real re-fetch for packages in urgent shipped cards (bypass the 6 h cache)."""
        import sqlite3

        pkgs = {i.get("package") for c in store.open_cards(project) if c.get("kind") == "security"
                and c.get("exposure") != "dev" and c.get("severity") in ("critical", "high") for i in c.get("items") or []}
        if not pkgs or not os.path.exists(self.cache_db):
            return
        con = sqlite3.connect(self.cache_db)
        try:
            for p in pkgs:
                con.execute("DELETE FROM http_cache WHERE key LIKE ? OR key LIKE ?", (f"pypi:{p}==%", f"osv_vuln:%"))
            con.commit()
        finally:
            con.close()

    def _failed(self, store, project: str, exc: Exception) -> None:
        f = store.get_fact(project, "source")
        n = int(f.get("fail_count") or 0) + 1
        wait = BACKOFF_H[min(n - 1, len(BACKOFF_H) - 1)]
        store.put_fact(project, "source", fail_count=n, next_due=_iso(self.now() + timedelta(hours=wait)),
                       note=f"failed: {type(exc).__name__}")
        store.add_sync_event(project, "failed", f"{type(exc).__name__}: {str(exc)[:120]}. Retrying in {wait} h.")

    # Report ------------------------------------------------------------------------
    def status(self, store) -> Dict[str, Any]:
        now = self.now()
        projects = []
        for name, _path in self.projects_fn():
            d = store.get_dossier(name) or {}
            src, adv = store.get_fact(name, "source"), store.get_fact(name, "advisories")
            seen = src.get("computed_at") or d.get("updated_at")
            fresh = (freshness_word(seen, PAGE_BUDGET_H["project"], now) if seen
                     else {"word": "Not read yet", "tone": "unknown", "age_min": None})
            projects.append({
                "project": name,
                "freshness": fresh,
                "updated_at": seen,
                "last_reason": src.get("note") if src.get("computed_at") else "waiting for its first read (a few seconds)",
                "pending": bool(src.get("pending_since")),
                "next_advisory_check": adv.get("next_due"),
                "advisory_cadence": adv.get("note"),
                "failures": int(src.get("fail_count") or 0),
            })
        brief = store.latest_brief() or {}
        radar_fact = {"computed_at": min((store.get_fact(n, "similar").get("computed_at") or "" for n, _p in self.projects_fn()), default="") or None}
        return {
            "enabled": os.environ.get("HERMES_SYNC", "1") != "0",
            "mode": "instant (file watcher)" if getattr(self, "watching", False) else "every few seconds",
            "brief": freshness_word((brief.get("run") or {}).get("finished_at"), PAGE_BUDGET_H["brief"], now),
            "radar": freshness_word(radar_fact.get("computed_at"), PAGE_BUDGET_H["radar"], now),
            "projects": projects,
            "events": store.recent_sync_events(20),
            "quota_ok": self._quota_ok(store),
        }


# --- background loop ---------------------------------------------------------------

_thread: Optional[threading.Thread] = None
_stop = threading.Event()


_wake = threading.Event()
_observer = None
WATCH_IGNORE = re.compile(r"(^|[\\/])(\.[^\\/]+|node_modules|__pycache__|venv|env|dist|build|out|coverage|target)([\\/]|$)")


def wake(reason: str = "") -> None:
    """Ask the Synchronizer to look right now (file saved, project added or removed)."""
    _wake.set()


def _start_watcher(sync: "Synchronizer") -> bool:
    """Instant updates via OS file events when the optional ``watchdog`` package is installed; else polling only."""
    global _observer
    try:
        from watchdog.events import FileSystemEventHandler
        from watchdog.observers import Observer
    except Exception:
        return False

    class _Handler(FileSystemEventHandler):
        def on_any_event(self, event):  # noqa: D401
            path = str(getattr(event, "dest_path", "") or getattr(event, "src_path", ""))
            if path and not WATCH_IGNORE.search(path):
                _wake.set()

    obs = Observer()
    obs.daemon = True
    obs.start()  # started first, so a folder the system refuses fails alone below, not all of them together
    watched = 0
    for _name, path in sync.projects_fn():
        if os.path.isdir(path):
            try:
                obs.schedule(_Handler(), path, recursive=True)
                watched += 1
            except Exception as exc:
                print(f"[HERMES] Cannot watch {path} for changes ({exc}). It is still checked on a timer.", flush=True)
    if not watched:
        obs.stop()
        return False
    _observer = obs
    return True


def start_background(sync: Synchronizer, interval_s: int = 10) -> bool:
    """Start the watch loop once per process.

    With ``watchdog``: a file save wakes the loop at once; events are gathered for up to 2 s of quiet
    (a burst of saves = one re-scan), then the change is processed with no extra debounce wait.
    Without it: fingerprints are polled every ``interval_s`` seconds (cheap, dependency-free)."""
    global _thread
    if _thread and _thread.is_alive():
        return False
    _stop.clear()
    try:
        watching = _start_watcher(sync)
    except Exception as exc:
        print(f"[HERMES] Instant updates are off ({type(exc).__name__}: {exc}). Checking on a timer instead.", flush=True)
        watching = False
    if watching:
        sync.debounce_s = 0  # the quiet window below is the debounce
    sync.watching = watching
    known = {n for n, _ in sync.projects_fn()}

    def loop() -> None:
        nonlocal known
        while not _stop.is_set():
            woke = _wake.wait(interval_s)
            if _stop.is_set():
                break
            if woke:
                t_end = time.time() + 10  # never hold a change back more than 10 s
                _wake.clear()
                while time.time() < t_end and _wake.wait(2):
                    _wake.clear()
            try:
                now_known = {n for n, _ in sync.projects_fn()}
                if watching and now_known - known:  # a new project folder: start watching it too
                    _restart_watcher(sync)
                known = now_known
                sync.tick()
            except Exception:
                pass

    _thread = threading.Thread(target=loop, name="hermes-synchronizer", daemon=True)
    _thread.start()
    return True


def _restart_watcher(sync: "Synchronizer") -> None:
    global _observer
    try:
        if _observer:
            _observer.stop()
    except Exception:
        pass
    _observer = None
    _start_watcher(sync)


def stop_background() -> None:
    global _observer
    _stop.set()
    _wake.set()
    try:
        if _observer:
            _observer.stop()
    except Exception:
        pass
    _observer = None
