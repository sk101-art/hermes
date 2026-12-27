"""Run every active project through the v2 pipeline, then Matchmaker, Editor
(Daily Brief) and the cross-project heatmap. Used by the API, the daily runner,
n8n and ``python -m app.agents.daily``."""
from __future__ import annotations

import argparse
import json
import os
import re
import sqlite3
import time
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

import requests

from app.agents import matchmaker as mm
from app.agents.cards import visualizer
from app.agents.cards.critic import critique
from app.agents.cards.editor import build_brief
from app.agents.cards.models import SEV_RANK, Card, Evidence
from app.agents.cartographer.synthesis import synthesize
from app.agents.interpreter import interpret
from app.agents.conductor import run_pipeline
from app.agents.scout.fetcher import HttpCache
from app.agents.store import AgentStore
from app.llm.client import LLMClient, load_llm_env
from app.llm.router import DailyBudgetGuard

_PATCH_RE = re.compile(r"^(?:upgrade|update) (\S+) to >?=?\s*([0-9][\w.\-+]*)", re.I)
_FLOOR_RE = re.compile(r"^raise the floor in (\S+) to >=([0-9][\w.\-+]*)", re.I)


def list_projects(db_path: Optional[str]) -> List[Tuple[str, str]]:
    """(name, path) of active projects. ``HERMES_V2_PROJECTS="name=path;name=path"`` overrides."""
    env = os.environ.get("HERMES_V2_PROJECTS", "").strip()
    if env:
        out = []
        for part in env.split(";"):
            if "=" in part:
                n, p = part.split("=", 1)
                out.append((n.strip(), p.strip()))
        return out
    if not db_path or not os.path.exists(db_path):
        return []
    try:
        con = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True)
        rows = con.execute("SELECT name, path FROM projects WHERE is_active = 1 AND COALESCE(status, 'active') != 'archived' ORDER BY name").fetchall()
        con.close()
        return [(r[0], r[1]) for r in rows if r[1] and os.path.isdir(r[1])]
    except sqlite3.Error:
        return []


def make_client(store: AgentStore) -> LLMClient:
    load_llm_env()
    used = store.llm_calls_today()
    budget = DailyBudgetGuard()
    budget.used_requests, budget.used_tokens = used["calls"], used["tokens"]
    return LLMClient(budget=budget, usage_logger=store.record_llm_usage)


def _can_write(path: Path, package: str) -> bool:
    """A fix is only offered when the line to change is really in the file."""
    from app.agents.approve import apply_patch_text

    try:
        apply_patch_text(path.read_text(encoding="utf-8", errors="ignore"), {"type": "pip-floor", "file": path.name, "package": package, "version": "999999.0"})
        return True
    except (OSError, ValueError):
        return False


def attach_patch(card: Dict[str, Any], root: str) -> None:
    """Mark cards whose fix is a one-line manifest edit (eligible for "Approve fix")."""
    act = card.get("do_this", "")
    m = _PATCH_RE.match(act)
    f = _FLOOR_RE.match(act)
    eco = (card.get("facts") or {}).get("ecosystem")
    manifest = (card.get("facts") or {}).get("manifest") or ""
    if f and _can_write(Path(root) / f.group(1), card["items"][0]["package"]):
        card["patch"] = {"type": "pip-floor", "file": f.group(1), "package": card["items"][0]["package"], "version": f.group(2)}
        return
    if act.lower().startswith("run `npm audit fix`") and eco == "npm" and manifest.endswith("package.json") and (Path(root) / manifest).with_name("package-lock.json").exists():
        names = [i["package"] for i in card.get("items") or []]
        if names:
            card["patch"] = {"type": "npm-audit-fix", "file": manifest, "package": names[0], "packages": names, "version": "a safe version"}
        return
    if not m or "major upgrade" in act.lower() or (card.get("facts") or {}).get("crosses_major"):
        return
    pkg, ver = m.group(1), m.group(2)
    p = Path(root) / manifest
    if eco == "npm" and p.name == "package.json" and p.exists():
        txt = p.read_text(encoding="utf-8", errors="ignore")
        if re.search(r'"' + re.escape(pkg) + r'"\s*:', txt):
            card["patch"] = {"type": "npm-version", "file": manifest, "package": pkg, "version": ver}
    elif eco == "pypi" and p.exists() and p.suffix == ".toml":
        if _can_write(p, pkg):
            card["patch"] = {"type": "pip-floor", "file": manifest, "package": pkg, "version": ver}
    elif eco == "pypi" and p.exists() and p.suffix == ".txt":
        txt = p.read_text(encoding="utf-8", errors="ignore")
        if re.search(r"^\s*" + re.escape(pkg) + r"\b", txt, re.I | re.M):
            card["patch"] = {"type": "pip-floor", "file": manifest, "package": pkg, "version": ver}


def match_cards(project: str, matches: List[mm.Match]) -> List[Card]:
    cards = []
    for m in matches[:2]:
        your = m.your_side[0] if m.your_side else ", ".join(m.shared[:2])
        theirs = m.their_side[0] if m.their_side else m.candidate.name
        do = (f"read {m.candidate.name} for: {m.worth_borrowing[0]}" if m.worth_borrowing
              else f"open {m.candidate.name} and compare its approach to your {', '.join(m.shared[:2])}")
        c = Card(id=f"match-{m.id}", project=project, kind="match", severity="fyi",
                 headline=f"{m.candidate.name} is close to {project}",
                 your_project=f"{project}: {your}", found=theirs, why_it_matters=m.reason or f"Both mention {', '.join(m.shared[:3])}.",
                 do_this=do, evidence=[Evidence(title=m.candidate.name, url=m.candidate.url, source=m.candidate.source)],
                 effort="~30 min", exposure="unknown", facts={"shared": m.shared, "their_side": m.their_side,
                                                            "worth_borrowing": m.worth_borrowing, "counts": []},
                 produced_by=f"matchmaker:{m.judged_by}")
        if not critique(c) and c.evidence[0].url.startswith("https://"):
            cards.append(c)
    return cards


def heat_row(project: str, cards: List[Dict[str, Any]], metas: Dict[str, Dict[str, Any]]) -> Dict[str, Any]:
    def worst(kind: str, shipped_only: bool = True) -> str:
        sev = "ok"
        for c in cards:
            if c.get("kind") != kind or (shipped_only and c.get("exposure") == "dev"):
                continue
            if sev == "ok" or SEV_RANK[c["severity"]] < SEV_RANK[sev]:
                sev = c["severity"]
        return sev
    stale = 0
    for m in metas.values():
        lr = m.get("last_release")
        if lr:
            try:
                d = datetime.fromisoformat(str(lr).replace("Z", "+00:00"))
                if (datetime.now(timezone.utc) - d).days > 365:
                    stale += 1
            except ValueError:
                pass
    fresh = "ok" if stale == 0 else "fyi" if stale <= 2 else "plan"

    def why(kind: str) -> List[Dict[str, Any]]:
        return [{"id": c["id"], "severity": c["severity"], "headline": c["headline"], "do_this": c["do_this"],
                 "exposure": c.get("exposure")} for c in cards if c.get("kind") == kind][:6]

    stale_list = []
    for name, m in metas.items():
        lr = m.get("last_release")
        try:
            if lr and (datetime.now(timezone.utc) - datetime.fromisoformat(str(lr).replace("Z", "+00:00"))).days > 365:
                stale_list.append({"headline": f"{name}: last release {str(lr)[:10]}", "severity": "fyi"})
        except ValueError:
            pass
    return {"project": project, "security": worst("security"), "freshness": fresh,
            "maintenance": worst("maintenance"), "license": worst("license"),
            "why": {"security": why("security"), "freshness": stale_list[:6], "maintenance": why("maintenance"), "license": why("license")},
            # One counting rule everywhere: a cell counts only the problems that set its rating (what ships);
            # build/test-only problems are counted separately so "Healthy" never sits next to "2 findings".
            "counts": {**{k: sum(1 for c in cards if c.get("kind") == k and c.get("exposure") != "dev")
                          for k in ("security", "maintenance", "license")},
                       "freshness": stale, "dependencies": len(metas),
                       "dev": {k: sum(1 for c in cards if c.get("kind") == k and c.get("exposure") == "dev")
                               for k in ("security", "maintenance", "license")}},
            "checked": True}


def notify_n8n(brief: Dict[str, Any], base_url: str = "http://127.0.0.1:5173") -> bool:
    url = (os.environ.get("HERMES_N8N_BRIEF_WEBHOOK") or "").strip()
    if not url:
        return False
    payload = {
        "type": "hermes_daily_brief",
        "date": brief["date"],
        "greeting": brief["greeting"],
        "actions": [
            {"card_id": c["id"], "severity": c["severity"], "project": c["project"], "headline": c["headline"],
             "do_this": c["do_this"], "patch": bool(c.get("patch")), "url": f"{base_url}/#/today?card={c['id']}"}
            for c in brief["do_today"]
        ],
        "worth_knowing": len(brief["worth_knowing"]),
        "unchecked": brief.get("partial_reasons", []),
    }
    try:
        r = requests.post(url, json=payload, timeout=10)
        return r.status_code < 300
    except Exception:
        return False


def sceptic_look(store: AgentStore, client: LLMClient, name: str, root: Path) -> Optional[Dict[str, Any]]:
    """Only when nothing urgent was found: the Sceptic goes through the code by itself for a hole in that claim.
    Once per state of the code, and what it says is a note to read, never a verdict."""
    from app.agents.missions import code_key
    from app.agents.sceptic import investigate

    key, old = code_key(root), store.get_fact(name, "sceptic-look")
    if old.get("input_hash") != key:
        if client is None or not client.available():
            return None
        res = investigate(client, root, f"Nothing urgent is wrong in the packages that {name} runs, and every package it uses was checked.")
        store.put_fact(name, "sceptic-look", input_hash=key, note=json.dumps(res["objection"]), computed_at=datetime.now(timezone.utc).isoformat())
        old = store.get_fact(name, "sceptic-look")
    obj = json.loads(old.get("note") or "null")
    return {"text": f"{obj['text'].rstrip('.')} ({obj['evidence']}). Found by AI, so check it yourself.", "held": False, "serious": False} if obj else None


def process_project(store: AgentStore, client: LLMClient, name: str, path: str, cache_db, agents_db,
                    use_network: bool = True, trigger: str = "manual", batch_id: str = "") -> Dict[str, Any]:
    """Cartographer..Visualizer for one project, then Interpreter and patch eligibility."""
    res = run_pipeline(path, name, cache_path=cache_db, agents_db_path=agents_db, use_network=use_network, trigger=trigger)
    d = store.get_dossier(name)
    if d:
        t_i = time.perf_counter()
        d["synthesis"] = synthesize(d, client, previous=d.get("synthesis"), run_id=batch_id)
        d["interpretation"] = interpret(d, client, previous=d.get("interpretation"), run_id=batch_id)
        store.record_step(res["run_id"], "interpreter", "ok", duration_ms=(time.perf_counter() - t_i) * 1000,
                          items_in=len(d.get("capabilities") or []), items_out=len(d["interpretation"]["features"]),
                          meta={"produced_by": d["interpretation"]["produced_by"]})
        store.save_dossier(name, {k: v for k, v in d.items() if k != "updated_at"}, res["run_id"])
    for c in store.open_cards(name):
        if not c.get("patch"):
            attach_patch(c, path)
            if c.get("patch"):
                store.save_cards_patch(c["id"], name, c["patch"])
    try:  # the Sceptic goes last: it doubts whatever the others concluded
        from app.agents.sceptic import challenge_safe

        cards = store.open_cards(name)
        doubts = challenge_safe(Path(path), store.get_dossier(name) or {}, cards, [u for u in res.get("unchecked") or [] if str(u).split(":", 1)[0] in ("npm", "npm_audit", "pypi", "osv")])
        if not any(c.get("severity") in ("critical", "high") and c.get("exposure") != "dev" for c in cards) and store.get_dossier(name):
            seen = sceptic_look(store, client, name, Path(path))
            if seen:
                doubts.append(seen)
        store.put_fact(name, "sceptic", note=json.dumps(doubts), computed_at=datetime.now(timezone.utc).isoformat())
    except Exception as exc:  # never blocks a scan
        store.add_sync_event(name, "failed", f"The Sceptic could not finish ({type(exc).__name__}).")
    return {k: res.get(k) for k in ("run_id", "project", "severities", "unchecked", "duration_ms", "dossier_status",
                                     "failure_reason", "rejected")}


def run_matchmaker(store: AgentStore, client: LLMClient, projs: List[Tuple[str, str]], db_path: Optional[str], cache_db,
                   use_network: bool, batch_id: str, unchecked: List[str]) -> List[Dict[str, Any]]:
    cache = HttpCache(cache_db)
    radar: List[Dict[str, Any]] = []
    try:
        db_cands = mm.candidates_from_db(db_path)
        own = [n for n, _ in projs]
        for name, _path in projs:
            d = store.get_dossier(name) or {}
            cands = list(db_cands)
            if use_network:
                for q in mm.search_queries(d):
                    found = mm.github_search(q, cache=cache)
                    if found is None:
                        unchecked.append(f"{name}: github search ({q})")
                    else:
                        cands += found
            uniq = {c.id: c for c in cands}
            t_m = time.perf_counter()
            scored = mm.rerank(d, mm.score_candidates(d, list(uniq.values()), own_names=own))
            accepted, rejected = mm.judge(scored, d, client=client)
            store.record_step(batch_id, "matchmaker", "ok", duration_ms=(time.perf_counter() - t_m) * 1000,
                              items_in=len(uniq), items_out=len(accepted), meta={"project": name, "rejected": len(rejected)})
            store.save_matches(name, [m.model_dump() | {"comparison": None} for m in accepted]
                               + [{**r, "id": f"rej:{name}:{r['id']}", "rejected": True} for r in rejected[:30]])
            d["comparison"] = mm.comparison_matrix(d, accepted)
            store.save_dossier(name, {k: v for k, v in d.items() if k != "updated_at"}, batch_id)
            existing = store.open_cards(name)
            mc = [c.model_dump() for c in match_cards(name, accepted)]
            store.save_cards(name, batch_id, [c for c in existing if c.get("kind") != "match"] + mc)
            radar += mm.radar_entries(accepted[:6], d)
    finally:
        cache.close()
    return radar


def build_and_save_brief(store: AgentStore, client: LLMClient, projs: List[Tuple[str, str]], batch_id: str, t0: float,
                         per_project: List[Dict[str, Any]], unchecked: List[str],
                         radar: Optional[List[Dict[str, Any]]] = None, notify: bool = True) -> Dict[str, Any]:
    prev_run = (store.latest_brief() or {}).get("run") or {}
    fresh_names = {r.get("project") for r in per_project}
    # Projects not re-run in this pass keep their last known status (never claim "all checked" by omission).
    unchecked = list(unchecked) + [u for u in prev_run.get("unchecked") or [] if u.split(":", 1)[0] not in fresh_names]
    per_project = list(per_project) + [p for p in prev_run.get("projects") or [] if p.get("project") not in fresh_names]
    live = {n for n, _ in projs}
    # A deleted or removed project disappears everywhere at once: its cards never reach the brief again.
    per_project = [p for p in per_project if p.get("project") in live]
    unchecked = [u for u in unchecked if u.split(":", 1)[0] in live]
    all_cards = [Card(**{k: v for k, v in c.items() if k in Card.model_fields})
                 for c in store.open_cards() if c.get("project") in live]
    rows = [heat_row(n, [c.model_dump() for c in all_cards if c.project == n], store.metas_for(n)) for n, _ in projs]
    charts = [visualizer.health_heatmap(rows).model_dump()]
    if radar is not None:
        charts.append(visualizer.radar_quadrant(radar).model_dump())
    store.save_charts("*", batch_id, charts)
    tiles = []
    for n, p in projs:
        pc = [c for c in all_cards if c.project == n]
        d = store.get_dossier(n) or {}
        from app.agents.status import project_status

        tiles.append({"project": n, "path": p, "deploy": project_status(store, n), "critical": sum(1 for c in pc if c.severity == "critical" and c.exposure != "dev"),
                      "high": sum(1 for c in pc if c.severity == "high" and c.exposure != "dev"),
                      "cards": len(pc), "last_scan": d.get("updated_at"), "status": d.get("status", "unknown"),
                      "summary": ((d.get("interpretation") or {}).get("summary")
                                  or (d.get("synthesis") or {}).get("sentences") or d.get("summary", ""))})
    run_info = {"batch_id": batch_id, "finished_at": datetime.now(timezone.utc).isoformat(),
                "duration_ms": round((time.perf_counter() - t0) * 1000, 1), "projects": per_project,
                "unchecked": unchecked, "llm": store.llm_calls_today(),
                "llm_providers": client.providers("fast") + [p for p in client.providers("long") if p not in client.providers("fast")]}
    brief = build_brief(all_cards, tiles, run_info).model_dump()
    store.save_brief(brief["date"], brief)
    if notify:
        fresh = store.new_or_worse([{"id": c["id"], "severity": c["severity"]} for c in brief["do_today"]])
        brief["notified"] = notify_n8n({**brief, "do_today": [c for c in brief["do_today"] if c["id"] in fresh]}) if fresh else False
        if brief["notified"]:
            store.mark_notified([{"id": c["id"], "severity": c["severity"]} for c in brief["do_today"] if c["id"] in fresh])
    return brief


def run_all(db_path: Optional[str] = None, agents_db: str | Path = "data/agents.db", cache_db: str | Path = "data/cache.db",
            use_network: bool = True, trigger: str = "manual", batch_id: Optional[str] = None,
            projects: Optional[List[Tuple[str, str]]] = None) -> Dict[str, Any]:
    batch_id = batch_id or f"batch:{uuid.uuid4().hex[:10]}"
    t0 = time.perf_counter()
    store = AgentStore(agents_db)
    store.expire_stale_runs()
    if not store.get_run(batch_id):
        store.start_run(batch_id, trigger=trigger, project="*")
    client = make_client(store)
    projs = projects if projects is not None else list_projects(db_path)
    per_project: List[Dict[str, Any]] = []
    unchecked: List[str] = []
    try:
        for name, path in projs:
            r = process_project(store, client, name, path, cache_db, agents_db, use_network, trigger, batch_id)
            unchecked += [f"{name}: {u}" for u in r.get("unchecked") or []]
            per_project.append(r)
        radar = run_matchmaker(store, client, projs, db_path, cache_db, use_network, batch_id, unchecked)
        brief = build_and_save_brief(store, client, projs, batch_id, t0, per_project, unchecked, radar)
        store.finish_run(batch_id, status="completed", summary={"projects": len(projs), "do_today": len(brief["do_today"]),
                                                                "worth_knowing": len(brief["worth_knowing"]),
                                                                "unchecked": unchecked[:50]})
        return {"batch_id": batch_id, "brief": brief}
    except Exception as exc:
        store.finish_run(batch_id, status="failed", summary={"error": f"{type(exc).__name__}: {exc}"[:400]})
        raise
    finally:
        store.close()


def main(argv: Optional[List[str]] = None) -> int:
    ap = argparse.ArgumentParser(description="Run the HERMES v2 agent pipeline over your projects.")
    ap.add_argument("--project", action="append", default=[], help="name=path (repeatable); default: active projects in the DB")
    ap.add_argument("--offline", action="store_true", help="no network (deterministic, cached data only)")
    args = ap.parse_args(argv)
    from app.storage.db import resolve_db_path
    projects = [tuple(p.split("=", 1)) for p in args.project] or None
    res = run_all(db_path=resolve_db_path(None), use_network=not args.offline, trigger="cli", projects=projects)  # type: ignore[arg-type]
    b = res["brief"]
    print(b["greeting"])
    for c in b["do_today"]:
        print(f"  [{c['severity']}] {c['project']}: {c['headline']} -> {c['do_this']}")
    print(f"  worth knowing: {len(b['worth_knowing'])}; unchecked sources: {len(b['partial_reasons'])}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
