"""HERMES v2 API: agent runs, Daily Brief, project pages, charts, Ask, approvals.

All v2 state lives in ``agents.db`` / ``cache.db`` next to the operational DB
(never in the immutable ``data/tech_intel.db``)."""
from __future__ import annotations

import json
import os
import threading
import time
import uuid
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional

from fastapi import APIRouter, HTTPException, Query, Request
from pydantic import BaseModel

from app.api.security import require_client_header, require_loopback

router = APIRouter()
from app.agents.synchronizer import RUN_LOCK as _RUN_LOCK  # noqa: E402  (one lock for manual and automatic runs)


def _paths() -> Dict[str, str]:
    from app.storage.db import resolve_db_path

    db = resolve_db_path(None)
    base = os.path.dirname(os.path.abspath(db))
    return {"db": db, "agents": os.path.join(base, "agents.db"), "cache": os.path.join(base, "cache.db")}


def _store():
    from app.agents.store import AgentStore

    return AgentStore(_paths()["agents"])


def _elapsed(started: Optional[str], finished: Optional[str]) -> Optional[float]:
    try:
        a = datetime.fromisoformat(started)  # type: ignore[arg-type]
        b = datetime.fromisoformat(finished) if finished else datetime.now(timezone.utc)
        return round((b - a).total_seconds(), 1)
    except (TypeError, ValueError):
        return None


class RunRequest(BaseModel):
    project: Optional[str] = None
    offline: bool = False


def _run_batch(batch_id: str, project: Optional[str], offline: bool) -> None:
    from app.agents.daily import list_projects, run_all

    p = _paths()
    projs = list_projects(p["db"])
    if project:
        projs = [x for x in projs if x[0] == project]
    try:
        run_all(db_path=p["db"], agents_db=p["agents"], cache_db=p["cache"], use_network=not offline,
                trigger="api", batch_id=batch_id, projects=projs)
    except Exception:
        pass  # run_all already recorded the failure on the batch row
    finally:
        _RUN_LOCK.release()


@router.post("/agents/run", status_code=202, summary="Start the v2 agent pipeline (all projects or one)")
def start_agents_run(req: RunRequest):
    store = _store()
    try:
        store.expire_stale_runs()
        if not _RUN_LOCK.acquire(blocking=False):
            running = [r for r in store.recent_runs(10) if r["id"].startswith("batch:") and r["status"] == "running"]
            if running:  # idempotent: hand back the run already in flight (never a dead end)
                r = running[0]
                return {"batch_id": r["id"], "status": "running", "already_running": True,
                        "elapsed_s": _elapsed(r["started_at"], None)}
            raise HTTPException(status_code=409, detail="A run is finishing; try again in a few seconds.")
        batch_id = f"batch:{uuid.uuid4().hex[:10]}"
        store.start_run(batch_id, trigger="api", project=req.project or "*")
    finally:
        store.close()
    if os.environ.get("HERMES_API_INLINE_WORKER", "1") == "0":
        _RUN_LOCK.release()
        return {"batch_id": batch_id, "status": "queued", "worker": "disabled"}
    threading.Thread(target=_run_batch, args=(batch_id, req.project, req.offline), daemon=True).start()
    return {"batch_id": batch_id, "status": "running"}


@router.get("/agents/runs", summary="Recent v2 agent runs")
def list_agent_runs(limit: int = Query(20, ge=1, le=200)):
    store = _store()
    try:
        runs = store.recent_runs(limit)
        for r in runs:
            r["elapsed_s"] = _elapsed(r.get("started_at"), r.get("finished_at"))
        return {"runs": runs}
    finally:
        store.close()


@router.get("/agents/runs/{run_id:path}", summary="One run: status, elapsed time, agent steps")
def get_agent_run(run_id: str):
    store = _store()
    try:
        r = store.get_run(run_id)
        if not r:
            raise HTTPException(status_code=404, detail="run not found")
        r["elapsed_s"] = _elapsed(r.get("started_at"), r.get("finished_at"))
        r["steps"] = store.steps_for_run(run_id)
        if run_id.startswith("batch:"):
            child = [x for x in store.recent_runs(200) if x["id"].startswith("run:") and
                     (x.get("started_at") or "") >= (r.get("started_at") or "")]
            r["project_runs"] = [{"id": x["id"], "status": x["status"], "project": x["summary"].get("project"),
                                  "steps": store.steps_for_run(x["id"])} for x in child]
        return r
    finally:
        store.close()


@router.get("/brief/today", summary="Daily Brief: at most 3 actions, then worth knowing")
def brief_today():
    store = _store()
    try:
        b = store.latest_brief()
        if not b:
            return {"empty": True, "reason": "HERMES has not run yet. Press Sync (or wait for the 07:15 run) to scan your projects.",
                    "do_today": [], "worth_knowing": [], "projects": []}
        open_ids = {c["id"]: c for c in store.open_cards()}
        for key in ("do_today", "worth_knowing"):
            b[key] = [c for c in b.get(key, []) if c["id"] in open_ids]  # dismissed/resolved since the run
            for c in b[key]:
                if c["id"] in open_ids:
                    c["first_seen"] = open_ids[c["id"]].get("first_seen")
                    c["status"] = open_ids[c["id"]].get("status")
                    c["patch"] = open_ids[c["id"]].get("patch")
                    if c["patch"]:
                        c["proof"] = _load_proof(store, c)
        b["projects"] = [r["tile"] for r in project_rows(store)]  # same numbers as Project Health
        return b
    finally:
        store.close()


def project_rows(store) -> List[Dict[str, Any]]:
    """The ONE place project numbers come from: live open findings + the latest package metadata.

    Tiles, the health matrix, Ask and the sync panel all use this, so a number can never differ between pages."""
    from app.agents.daily import heat_row, list_projects

    try:
        live = [n for n, _ in list_projects(_paths()["db"])]
    except Exception:
        live = []
    names = live or store.list_dossier_projects()
    heat = next((c for c in store.charts_for("*") if c["id"] == "health:heatmap"), None) or {}
    snap = {r.get("project"): r for r in (heat.get("table") or [])}
    rows = []
    for name in names:
        cards = [c for c in store.open_cards(name) if c.get("kind") != "match"]
        row = heat_row(name, cards, {})
        old = snap.get(name) or {}
        if old:  # package freshness needs registry data from the last full run; everything else is live
            row["freshness"] = old.get("freshness", "ok")
            row["why"]["freshness"] = (old.get("why") or {}).get("freshness") or []
            row["counts"]["freshness"] = (old.get("counts") or {}).get("freshness", 0)
            row["counts"]["dependencies"] = (old.get("counts") or {}).get("dependencies", 0)
        else:
            row["checked"] = bool(store.get_dossier(name))
        d = store.get_dossier(name) or {}
        shipped = [c for c in cards if c.get("exposure") != "dev"]
        interp = d.get("interpretation") or {}
        summary = interp.get("summary") or d.get("summary") or ""
        from app.agents.status import project_status

        row["deploy"] = project_status(store, name)
        row["tile"] = {"project": name, "deploy": row["deploy"], "critical": sum(1 for c in shipped if c.get("severity") == "critical"),
                       "high": sum(1 for c in shipped if c.get("severity") == "high"), "cards": len(cards),
                       "summary": summary, "last_scan": d.get("updated_at")}
        rows.append(row)
    return rows


@router.get("/v2/projects", summary="Project health tiles and matrix (computed live, one counting rule)")
def v2_projects():
    store = _store()
    try:
        rows = project_rows(store)
        return {"projects": [r["tile"] for r in rows],
                "heatmap": {"id": "health:heatmap", "table": [{k: v for k, v in r.items() if k != "tile"} for r in rows]}}
    finally:
        store.close()


@router.get("/v2/history", summary="Deploy verdict per project per day (only days HERMES really recorded)")
def v2_history(days: int = Query(21, ge=1, le=90)):
    from datetime import timedelta

    store = _store()
    try:
        today = datetime.now().date()
        dates = [(today - timedelta(days=i)).isoformat() for i in range(days - 1, -1, -1)]
        seen: Dict[str, Dict[str, str]] = {}
        for b in store.briefs_since(dates[0]):
            for t in b.get("projects") or []:
                word = (t.get("deploy") or {}).get("word")
                if not word and ((t.get("critical") or 0) or (t.get("high") or 0)):
                    word = "Fix before deploy"  # older records kept only the count of urgent problems
                if word:
                    seen.setdefault(t.get("project"), {})[b["date"]] = word
        rows = []
        for r in project_rows(store):
            name = r["tile"]["project"]
            by_day = {**seen.get(name, {}), dates[-1]: r["deploy"]["word"]}
            rows.append({"project": name, "days": [{"date": d, "word": by_day.get(d)} for d in dates]})
        return {"dates": dates, "projects": rows}
    finally:
        store.close()


@router.get("/v2/projects/{name}", summary="Dossier, cards, charts and matches for one project")
def v2_project(name: str):
    store = _store()
    try:
        d = store.get_dossier(name)
        if not d:
            raise HTTPException(status_code=404, detail=f"No dossier for '{name}' yet. Run Sync to scan it.")
        matches = [m for m in store.matches_for(name) if not m.get("rejected")]
        rejected = [m for m in store.matches_for(name) if m.get("rejected")]
        metas = store.metas_for(name)
        _annotate_health(d, store.open_cards(name))
        pcards = store.open_cards(name)
        root = _project_root(name)
        for c in pcards:
            if c.get("patch"):
                c["proof"] = _load_proof(store, c)
            _attach_lines(c, root)
        from app.agents.status import project_status

        pid = None
        try:
            import sqlite3 as _sq

            con = _sq.connect(f"file:{_paths()['db']}?mode=ro", uri=True)
            r = con.execute("SELECT id FROM projects WHERE name = ? LIMIT 1", (name,)).fetchone()
            con.close()
            pid = r[0] if r else None
        except Exception:
            pid = None
        from app.agents.status import doubts_for

        return {"deploy": project_status(store, name), "sceptic": doubts_for(store, name), "level": _level(store, name), "project_id": pid, "dossier": d, "cards": sorted(pcards, key=lambda c: ("critical", "high", "plan", "fyi").index(c["severity"])),
                "charts": store.charts_for(name), "matches": matches, "rejected_matches": len(rejected),
                "comparison": d.get("comparison"), "packages": sorted(metas.keys())}
    finally:
        store.close()


def _project_root(name: Optional[str]) -> Optional[str]:
    from app.agents.daily import list_projects

    try:
        return dict(list_projects(_paths()["db"])).get(name)
    except Exception:
        return None


def _attach_lines(card: Dict[str, Any], root: Optional[str]) -> None:
    """Add the real code line and the real one-line change to a finding (nothing when they cannot be read)."""
    from app.agents.evidence import change_preview, code_line

    if root:
        card["code"] = next((x for s in (card.get("call_sites") or [])[:3] if (x := code_line(root, s))), None)
        card["change"] = change_preview(root, card.get("patch"))


def _source_lines(store, res: Dict[str, Any]) -> Dict[str, Any]:
    """Put the real code line (and one-line fix) next to every source of an answer."""
    cards = {c["id"]: c for c in store.open_cards()}
    for s in res.get("sources") or []:
        c = cards.get(s.get("id"))
        if c:
            _attach_lines(c, _project_root(c.get("project")))
            s["code"], s["change"], s["fixable"] = c.get("code"), c.get("change"), bool(c.get("patch"))
    return res


_RANK = {"critical": 0, "high": 1, "plan": 2, "fyi": 3, "ok": 4}


def _annotate_health(d: Dict[str, Any], cards: List[Dict[str, Any]]) -> None:
    """Shade architecture nodes by the worst shipped finding whose code lives there."""
    arch = (d.get("interpretation") or {}).get("architecture") or {}
    nodes = arch.get("nodes") or []
    ship = [c for c in cards if c.get("kind") in ("security", "license") and c.get("exposure") != "dev"]
    for n in nodes:
        n["health"], n["issues"] = "ok", 0
    def mark(n, c):
        n["issues"] += 1
        if _RANK.get(c["severity"], 4) < _RANK.get(n["health"], 4):
            n["health"] = c["severity"]
    for c in ship:
        placed = False
        for site in c.get("call_sites") or []:
            path = site.rsplit(":", 1)[0]
            for n in nodes:
                ev = str(n.get("detail") or "").rsplit(":", 1)[0]
                comp_path = ev if "/" in ev else ""
                if (comp_path and path.startswith(comp_path.rsplit("/", 1)[0])) or \
                   (n.get("kind") == "ui" and any(t in path for t in ("/app/", "/pages/", "/components/", "src/"))):
                    mark(n, c)
                    placed = True
                    break
            if placed:
                break
        if not placed:
            core = next((n for n in nodes if n.get("layer") in (2, 3)), None) or next((n for n in nodes if n.get("layer") == 1), None)
            if core:
                mark(core, c)


@router.get("/v2/projects/{name}/upgrade", summary="Upgrade simulator for one dependency")
def v2_upgrade(name: str, package: str):
    from app.agents.cards.visualizer import upgrade_path
    from app.agents.scout.fetcher import HttpCache
    from app.agents.scout.meta import fetch_package_meta

    store = _store()
    try:
        d = store.get_dossier(name) or {}
        dep = next((x for x in d.get("dependencies") or [] if x.get("name") == package), None)
        if not dep:
            raise HTTPException(status_code=404, detail=f"{package} is not a direct dependency of {name}")
        cards = [c for c in store.open_cards(name) if any(i.get("package") == package for i in c.get("items") or [])]
    finally:
        store.close()
    cache = HttpCache(_paths()["cache"])
    try:
        meta = fetch_package_meta(dep["ecosystem"], package, cache=cache) if dep["ecosystem"] in ("pypi", "npm") else None
    finally:
        cache.close()
    current = dep.get("locked_version") or dep.get("installed_version") or dep.get("floor_version")
    if not meta:
        return {"package": package, "current": current, "available": False,
                "reason": "Registry metadata could not be fetched; try again when online."}
    target = next((c.get("facts", {}).get("safe_version") for c in cards if c.get("facts", {}).get("safe_version")), None) or meta.get("latest")
    spec = upgrade_path(package, current, target, meta.get("releases") or {})
    sites = sorted({s for c in cards for s in c.get("call_sites") or []})
    breaking = sum(1 for r in spec.table if r["breaking"])
    effort = "half day" if breaking else ("~5 min" if spec.table and len(spec.table) <= 3 else "~30 min")
    return {"package": package, "current": current, "target": target, "latest": meta.get("latest"), "chart": spec.model_dump(),
            "call_sites": sites, "effort": effort, "breaking_releases": breaking, "available": True}


@router.get("/v2/telegram", summary="Is the Telegram bot connected? (never shows the token)")
def telegram_status():
    from app.agents import telegram

    return {**telegram.STATUS, "n8n": bool((os.environ.get("HERMES_N8N_EVENTS_WEBHOOK") or "").strip())}


class NotifyRequest(BaseModel):
    text: str


@router.post("/v2/notify", summary="Send a message to your own Telegram through HERMES (used by the n8n workflows)")
def notify(req: NotifyRequest, request: Request):
    require_loopback(request)
    require_client_header(request)
    from app.agents import telegram

    if not telegram.BOT or telegram.STATUS["state"] != "on":
        return {"ok": False, "reason": telegram.STATUS["say"]}
    return {"ok": telegram.BOT.say(telegram.esc(req.text[:3500])) is not None}


@router.get("/v2/weekly", summary="What HERMES did in the last seven days, counted")
def weekly_report():
    import re as _re

    from app.agents.telegram import weekly, weekly_text

    store = _store()
    try:
        names = [n for n, _p in _projects()]
        return {**weekly(store, names), "text": _re.sub(r"</?b>", "", weekly_text(store, names))}
    finally:
        store.close()


@router.get("/v2/gate/{project}", summary="May this project be deployed? A yes or no for scripts and pipelines")
def deploy_gate(project: str):
    from app.agents.status import project_status

    store = _store()
    try:
        if not store.get_dossier(project):
            raise HTTPException(status_code=404, detail="project not found")
        s = project_status(store, project)
        return {"project": project, "allow": s["word"] in ("Safe to deploy", "Caution"), "word": s["word"], "reason": s.get("reason", "")}
    finally:
        store.close()


@router.get("/v2/similar", summary="Projects like yours, when each was last looked for, and what is new")
def similar_projects():
    from app.agents.similar import overview

    store = _store()
    try:
        return {"projects": overview(store, [n for n, _p in _projects()])}
    finally:
        store.close()


@router.post("/v2/similar/refresh", summary="Look for projects like yours again now")
def refresh_similar(request: Request):
    require_loopback(request)
    require_client_header(request)
    from app.agents.synchronizer import wake

    store = _store()
    try:
        names = [n for n, _p in _projects()]
        for n in names:
            f = store.get_fact(n, "similar")
            store.put_fact(n, "similar", computed_at=f.get("computed_at"), next_due=None, note=f.get("note") or "")
    finally:
        store.close()
    wake("similar projects")
    return {"ok": True, "projects": len(names)}


@router.get("/v2/charts/global", summary="Cross-project heatmap and radar")
def v2_global_charts():
    store = _store()
    try:
        return {"charts": store.charts_for("*")}
    finally:
        store.close()


@router.get("/v2/runtime", summary="Agent trace, LLM usage and source health of the last run")
def v2_runtime():
    from app.agents.cards.visualizer import trace_gantt

    store = _store()
    try:
        runs = store.recent_runs(200)
        batch = next((r for r in runs if r["id"].startswith("batch:")), None)
        latest: Dict[str, Dict[str, Any]] = {}
        for r in runs:  # newest first: keep the most recent real run of every project
            if r["id"].startswith("run:") and r.get("status") == "completed":
                latest.setdefault(r["summary"].get("project", "?"), r)
        proj_runs = sorted(latest.values(), key=lambda r: r.get("started_at") or "", reverse=True)
        steps: List[Dict[str, Any]] = []
        for r in reversed(proj_runs):
            for s in store.steps_for_run(r["id"]):
                s["agent"] = f"{r['summary'].get('project', '?')}·{s['agent']}"
                steps.append(s)
        brief = store.latest_brief() or {}
        return {"batch": batch, "trace": trace_gantt(steps).model_dump() if steps else None,
                "llm_today": store.llm_calls_today(), "llm_by_provider": store.usage_summary()["providers"],
                "unchecked": (brief.get("run") or {}).get("unchecked", []),
                "providers_configured": (brief.get("run") or {}).get("llm_providers", [])}
    finally:
        store.close()


class AskRequest(BaseModel):
    question: str
    project: Optional[str] = None


def _live_store():
    from app.agents.store import LiveOnly

    return LiveOnly(_store(), [n for n, _p in _projects()])


@router.get("/v2/ask/suggestions", summary="Starter questions built from the projects' current state")
def ask_suggestions():
    store = _live_store()
    try:
        cards = store.open_cards()
        worst = {}
        rank = {"critical": 0, "high": 1, "plan": 2, "fyi": 3}
        for c in cards:
            if c.get("kind") == "match":
                continue
            p = c.get("project")
            worst[p] = min(worst.get(p, 9), rank.get(c.get("severity"), 9))
        names = sorted(worst, key=lambda n: worst[n]) or store.list_dossier_projects()
        out = []
        if names:
            out.append(f"What is wrong with {names[0]}?")
            out.append(f"What should I fix first in {names[0]}?")
        if len(names) > 1:
            out.append(f"Is {names[1]} safe to deploy?")
        out.append("Which project needs attention most?")
        return {"suggestions": out[:4], "projects": store.list_dossier_projects()}
    finally:
        store.close()


_ASK_UPGRADES: Dict[str, Dict[str, Any]] = {}


@router.post("/ask", summary="Ask HERMES: instant rules answer (verdict first) + an AI-written upgrade fetched separately")
def ask_hermes(req: AskRequest):
    import time as _t

    from app.agents.ask import ask_ai, ask_rules, enrich, thinking
    from app.agents.daily import make_client

    q = (req.question or "").strip()
    if not q:
        raise HTTPException(status_code=422, detail="Ask a question.")
    store = _live_store()
    t0 = _t.perf_counter()
    try:
        res = _source_lines(store, enrich(store, ask_rules(store, q[:1000], project=req.project), q))
        res["latency_ms"] = round((_t.perf_counter() - t0) * 1000)
        if res.get("about"):
            return res
        res["thinking"] = thinking(store, res, q)
        uid = uuid.uuid4().hex[:12]
        job = _ASK_UPGRADES[uid] = {"state": "running", "answer": None, "reason": "", "stages": []}
        res["upgrade_id"] = uid
        for k in [k for k, v in list(_ASK_UPGRADES.items()) if v["state"] != "running"][:-50]:
            _ASK_UPGRADES.pop(k, None)  # keep memory small

        def work():
            st = _live_store()
            t1 = _t.perf_counter()
            try:
                ans, why = ask_ai(st, q[:1000], make_client(st), project=req.project, progress=job["stages"].append)
                if ans:
                    ans = _source_lines(st, enrich(st, ans, q))
                    ans["latency_ms"] = round((_t.perf_counter() - t1) * 1000)
                    job.update(state="done", answer=ans)
                else:
                    job.update(state="done", reason=why)
            except Exception as exc:
                job.update(state="done", reason=f"AI step failed ({type(exc).__name__})")
            finally:
                st.close()

        threading.Thread(target=work, daemon=True, name=f"hermes-question-{uid}").start()
        return res
    finally:
        store.close()


@router.get("/ask/upgrade/{uid}", summary="The AI-written version of an Ask answer, when (and if) it is ready")
def ask_upgrade(uid: str):
    job = _ASK_UPGRADES.get(uid)
    if not job:
        raise HTTPException(status_code=404, detail="unknown answer id")
    return job


@router.post("/actions/{card_id}/approve", summary="Create a local git branch with the card's patch (never pushes)")
def approve_action(card_id: str, request: Request):
    require_loopback(request)
    require_client_header(request)
    return _approve(card_id)


def _approve(card_id: str) -> Dict[str, Any]:
    """Used by the button on screen and by the Telegram bot."""
    from app.agents.approve import create_fix_branch
    from app.agents.daily import list_projects

    store = _store()
    try:
        card = store.get_card(card_id)
        if not card:
            raise HTTPException(status_code=404, detail="card not found")
        roots = dict(list_projects(_paths()["db"]))
        root = roots.get(card["project"])
        if not root:
            raise HTTPException(status_code=404, detail=f"project folder for {card['project']} is not registered")
        proof = _load_proof(store, card)
        if proof and proof.get("code_key"):
            from app.agents.missions import code_key

            if code_key(root) != proof["code_key"]:
                proof = None if (card.get("patch") or {}).get("type") != "npm-audit-fix" else {**proof, "tested_files": []}
        res = create_fix_branch(root, card, proof=proof)
        if res.get("ok") and proof is None:
            res["note"] = "local branch only; nothing was pushed. Your code changed since the last test, so this fix is not tested."  if _load_proof(store, card) else res.get("note")
        store.record_approval(card_id, card["project"], "created" if res.get("ok") else "failed",
                              res.get("branch"), res.get("error") or res.get("note") or "")
        if res.get("ok"):
            store.set_card_status(card_id, "approved")
        return res
    finally:
        store.close()


def _code_version() -> str:
    """Git commit of the code this server process loaded (read once at start-up)."""
    from pathlib import Path as _P

    root = _P(__file__).resolve().parents[2]
    try:
        ref = (root / ".git" / "HEAD").read_text(encoding="utf-8").strip()
        if ref.startswith("ref:"):
            rp = root / ".git" / ref.split(" ", 1)[1]
            if rp.exists():
                return rp.read_text(encoding="utf-8").strip()[:7]
            packed = root / ".git" / "packed-refs"
            for line in packed.read_text(encoding="utf-8").splitlines() if packed.exists() else []:
                if line.endswith(ref.split(" ", 1)[1]):
                    return line.split(" ", 1)[0][:7]
        return ref[:7]
    except OSError:
        return "unknown"


CODE_VERSION = _code_version()


@router.get("/v2/version", summary="Which code version this running server loaded")
def code_version():
    return {"version": CODE_VERSION}


def _load_proof(store, card: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    from app.agents.status import proof_for

    return proof_for(store, card)


def _projects() -> List[Any]:
    from app.agents.daily import list_projects

    return list_projects(_paths()["db"])


def _card_and_root(store, card_id: str):
    card = store.get_card(card_id)
    if not card:
        raise HTTPException(status_code=404, detail="card not found")
    if not card.get("patch"):
        raise HTTPException(status_code=422, detail="This card has no automatic fix to test.")
    root = dict(_projects()).get(card["project"])
    if not root:
        raise HTTPException(status_code=404, detail=f"project folder for {card['project']} is not registered")
    return card, root


def _job(m: Dict[str, Any]) -> Dict[str, Any]:
    """A mission in the shape the fix-test button reads."""
    done = m["state"] not in ("queued", "running")
    now = next((s for s in reversed(m["steps"]) if s["state"] == "now"), None)
    stage = "Finished" if done else "Waiting for another test to finish" if m["state"] == "queued" else (now["lines"][-1] if now and now["lines"] else now["title"] if now else "Starting")
    return {"card_id": m["card_id"], "mission_id": m["id"], "state": "done" if done else "running", "stage": stage, "steps": m["steps"],
            "result": ({**m["result"], "steps": m["steps"]} if m["result"] else {"ok": False, "verdict": "Review needed", "reason": m["reason"]}) if done else None}


@router.post("/actions/{card_id}/prove", summary="Test the card's fix in a private copy of the project (never touches your folder)")
def prove_action(card_id: str, request: Request):
    require_loopback(request)
    require_client_header(request)
    from app.agents import missions as ms

    store = _store()
    try:
        card, root = _card_and_root(store, card_id)
        m = ms.Missions(store).queue(card, "you", ms.code_key(root))
    finally:
        store.close()

    def work():
        from app.agents.daily import make_client

        for _ in range(3600):  # another test may be running: wait for our turn
            st = _store()
            try:
                if (ms.Missions(st).get(m["id"]) or {}).get("state") != "queued":
                    return
            finally:
                st.close()
            if ms.work_once(_store, _projects, make_client, _paths()["cache"], choose=False) is None:
                time.sleep(1)

    threading.Thread(target=work, daemon=True, name=f"hermes-proof-{card_id}").start()
    return _job(m)


@router.get("/actions/{card_id}/proof", summary="Progress or result of a fix test")
def proof_status(card_id: str):
    from app.agents.missions import Missions

    store = _store()
    try:
        card = store.get_card(card_id)
        if not card:
            raise HTTPException(status_code=404, detail="card not found")
        m = Missions(store).for_card(card_id)
        if m:
            return _job(m)
        res = _load_proof(store, card)
        return {"card_id": card_id, "state": "done" if res else "none", "stage": "", "result": res, "steps": []}
    finally:
        store.close()


# --- Missions ------------------------------------------------------------------------

def _mission_view(store, m: Dict[str, Any], full: bool = False) -> Dict[str, Any]:
    r = m["result"]
    card = store.get_card(m["card_id"]) or {}
    out = {k: m[k] for k in ("id", "project", "card_id", "package", "title", "trigger_by", "state", "verdict", "reason", "created_at", "updated_at")}
    if (card.get("patch") or {}).get("type") == "npm-audit-fix":
        pk = card["patch"]["packages"]
        out["title"] = f"Update {pk[0]} to a safe version" if len(pk) == 1 else f"Move {len(pk)} packages to safe versions"
    out.update(headline=card.get("headline", ""), severity=card.get("severity", ""), card_status=card.get("status", "gone"), seconds=r.get("seconds"), tries=len(r.get("tries") or []),
               held=sum(1 for d in r.get("sceptic") or [] if d["held"]), doubts=sum(1 for d in r.get("sceptic") or [] if d["held"] or d["serious"]), repaired=bool(r.get("edits")),
               stage=_job(m)["stage"], level=_level(store, m["project"]))
    if full:
        out.update(steps=m["steps"], result={k: v for k, v in r.items() if k not in ("steps", "log_tail", "code_key")}, log_tail=str(r.get("log_tail") or "")[-3000:])
    return out


def _level(store, project: str) -> str:
    from app.agents.missions import Missions

    return Missions(store).level(project)


@router.get("/v2/missions", summary="Work HERMES picked up by itself or was asked to do")
def missions(project: Optional[str] = None, limit: int = Query(30, ge=1, le=100)):
    from app.agents.missions import Missions

    store = _store()
    try:
        ms = Missions(store)
        rows = [_mission_view(store, m) for m in ms.recent(limit, project)]
        seen, latest = set(), []
        for m in rows:  # one line per problem: the newest try stands for the older ones
            if m["card_id"] not in seen:
                seen.add(m["card_id"])
                latest.append(m)
        return {"running": [m for m in rows if m["state"] == "running"], "queued": [m for m in rows if m["state"] == "queued"],
                "ready": [m for m in latest if m["state"] == "ready" and m["card_status"] == "open"],
                "needs_you": [m for m in latest if m["state"] == "needs you" and m["card_status"] == "open"], "all": rows,
                "levels": {n: ms.level(n) for n, _p in _projects()}}
    finally:
        store.close()


@router.get("/v2/missions/{mission_id}", summary="One mission: every step, try and answer")
def mission(mission_id: str):
    from app.agents.missions import Missions

    store = _store()
    try:
        ms = Missions(store)
        m = ms.get(mission_id)
        if not m:
            raise HTTPException(status_code=404, detail="mission not found")
        out = _mission_view(store, m, full=True)
        out["remembered"] = [x["text"] for x in ms.lessons(m["project"], m["package"])[:5]]
        return out
    finally:
        store.close()


@router.post("/v2/missions/{mission_id}/stop", summary="Take a waiting mission off the list")
def stop_mission(mission_id: str, request: Request):
    require_client_header(request)
    from app.agents.missions import Missions

    store = _store()
    try:
        return {"ok": Missions(store).stop(mission_id)}
    finally:
        store.close()


class LevelRequest(BaseModel):
    level: str


@router.post("/v2/projects/{project}/level", summary="How far HERMES may go on its own here: watch, prepare or notify")
def set_level(project: str, req: LevelRequest, request: Request):
    require_loopback(request)
    require_client_header(request)
    from app.agents import missions as ms

    if project not in dict(_projects()):
        raise HTTPException(status_code=404, detail="project not found")
    store = _store()
    try:
        level = ms.Missions(store).set_level(project, req.level)
        store.add_sync_event(project, "level", {"watch": "HERMES will only look from now on.", "prepare": "HERMES may now test fixes here by itself.", "notify": "HERMES may now test fixes here by itself and tell you when one is ready."}[level])
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    finally:
        store.close()
    ms.wake()
    return {"project": project, "level": level}


@router.get("/v2/projects/{project}/sceptic", summary="What the Sceptic asked about this project, and what it found")
def sceptic_answers(project: str):
    from app.agents.status import doubts_for

    store = _store()
    try:
        return {"project": project, "answers": doubts_for(store, project)}
    finally:
        store.close()


@router.get("/v2/projects/{project}/export", summary="Findings as SARIF, or which flaws affect you as OpenVEX")
def export_project(project: str, format: str = Query("sarif", pattern="^(sarif|openvex)$")):
    from fastapi.responses import JSONResponse

    from app.agents import exports

    store = _store()
    try:
        cards = store.open_cards(project)
        if not store.get_dossier(project):
            raise HTTPException(status_code=404, detail="project not found")
        body = exports.sarif(project, cards) if format == "sarif" else exports.openvex(project, cards, {c["id"]: p for c in cards if (p := _load_proof(store, c))})
    finally:
        store.close()
    safe = "".join(ch if ch.isalnum() or ch in "-_." else "-" for ch in project)
    return JSONResponse(body, headers={"Content-Disposition": f'attachment; filename="{safe}.{"sarif" if format == "sarif" else "openvex"}.json"'})


@router.get("/v2/install-check", summary="May I install this package?")
def install_check(ecosystem: str, package: str = Query(..., min_length=1, max_length=214), version: str = "", project: Optional[str] = None):
    from app.agents.guard import may_i_install

    store = _store()
    try:
        have = [d["name"] for d in (store.get_dossier(project) or {}).get("dependencies") or [] if d.get("ecosystem") == ecosystem] if project else []
    finally:
        store.close()
    return may_i_install(ecosystem, package, version, have)


@router.get("/actions/{card_id}/report", summary="The proof as a plain text report")
def proof_report(card_id: str):
    from app.agents.prover import report_markdown

    store = _store()
    try:
        card = store.get_card(card_id)
        proof = _load_proof(store, card) if card else None
        if not proof:
            raise HTTPException(status_code=404, detail="this fix was not tested yet")
        return {"report": report_markdown(card, proof)}
    finally:
        store.close()


@router.post("/actions/{card_id}/dismiss", summary="Hide a card until it changes")
def dismiss_action(card_id: str, request: Request):
    require_client_header(request)
    store = _store()
    try:
        if not store.get_card(card_id):
            raise HTTPException(status_code=404, detail="card not found")
        store.set_card_status(card_id, "dismissed")
        c = store.get_card(card_id) or {}
        if c.get("patch"):
            from app.agents.missions import Missions

            Missions(store).learn(c["project"], c["patch"]["package"], str(c["patch"]["version"]), "hidden")
        return {"ok": True}
    finally:
        store.close()


# --- Synchronizer --------------------------------------------------------------------

def make_synchronizer():
    from app.agents.daily import list_projects
    from app.agents.synchronizer import Synchronizer

    p = _paths()
    return Synchronizer(p["db"], p["agents"], p["cache"], projects_fn=lambda: list_projects(p["db"]))


@router.on_event("startup")
def _start_synchronizer() -> None:
    if os.environ.get("HERMES_SYNC", "1") == "0" or os.environ.get("HERMES_API_INLINE_WORKER", "1") == "0":
        return
    try:
        from app.agents.synchronizer import start_background

        start_background(make_synchronizer(), interval_s=int(os.environ.get("HERMES_SYNC_INTERVAL", "10")))
    except Exception:  # auto-sync is an extra: the API and every page must work without it
        import traceback

        print("[HERMES] auto-sync could not start. Everything else works; use Check now to refresh. Reason:", flush=True)
        print(traceback.format_exc(), flush=True)


@router.on_event("startup")
def _start_missions() -> None:
    if os.environ.get("HERMES_SYNC", "1") == "0" or os.environ.get("HERMES_API_INLINE_WORKER", "1") == "0":
        return
    try:
        from app.agents.daily import make_client
        from app.agents.missions import start_background

        start_background(_store, _projects, make_client, _paths()["cache"])
        from app.agents import telegram

        def approve(card_id: str) -> Dict[str, Any]:
            try:
                return _approve(card_id)
            except HTTPException as exc:
                return {"ok": False, "error": str(exc.detail)}
        telegram.start_background(_store, _projects, make_client, approve)
    except Exception as exc:
        print(f"[HERMES] Missions could not start ({type(exc).__name__}: {exc}). You can still test fixes by hand.", flush=True)


@router.get("/v2/sync/status", summary="What is fresh, what is pending, what the Synchronizer did")
def sync_status():
    store = _store()
    try:
        return make_synchronizer().status(store)
    finally:
        store.close()


@router.post("/v2/sync/tick", summary="Run one Synchronizer pass now (only does work that is due)")
def sync_tick():
    return make_synchronizer().tick()


@router.get("/v2/events", summary="Server-sent events: what changed, as it happens", include_in_schema=False)
def sync_events(request: Request, after: int = 0):
    import asyncio
    import json as _json

    from fastapi.responses import StreamingResponse

    async def gen():
        last = after
        if not last:
            st = _store()
            try:
                ev = st.recent_sync_events(1)
                last = ev[0]["id"] if ev else 0
            finally:
                st.close()
        yield "retry: 5000\n\n"
        for _ in range(900):  # ~30 minutes, then the browser reconnects
            if await request.is_disconnected():
                break
            st = _store()
            try:
                new = st.sync_events_since(last)
            finally:
                st.close()
            for e in new:
                last = e["id"]
                yield f"id: {e['id']}\nevent: sync\ndata: {_json.dumps(e)}\n\n"
            await asyncio.sleep(2)

    return StreamingResponse(gen(), media_type="text/event-stream", headers={"Cache-Control": "no-cache"})
