"""Projects like yours, looked for again every day.

Each project asks GitHub different questions each day: two about the best known projects and two about ones that were
active lately, so new names can appear. What was found earlier stays until something better replaces it, and a failed
search never wipes the list. Every project shows when it was last checked and what is new since then."""
from __future__ import annotations

import hashlib
import json
import os
import re
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Tuple

import requests
from pydantic import BaseModel

from app.agents import matchmaker as mm

EVERY_H = 24
KEEP = 12
NEW_DAYS = 7
SEARCH = "https://api.github.com/search/repositories"


class SearchFailed(Exception):
    def __init__(self, say: str, wait_s: int = 600):
        super().__init__(say)
        self.wait_s = wait_s


class Phrases(BaseModel):
    phrases: List[str]


_PLAIN = set("""question questions anything something everything outside inside someone people person thing things day days week
time times way ways need needs want wants know knows see show shows tell tells ask asks give gives take takes find finds
call calls start stop open close press button click screen menu window text word words name names line lines number numbers
list lists item items value values step steps part parts place side small large long short good better best bad right wrong
old current next last same different always never again already still even well back down here now today yours mine provides provide runnable entrypoint install installation getting started license contributing build test tests local locally copy folder file files code""".split())


def phrases(dossier: Dict[str, Any], client: Any = None) -> List[str]:
    """What this project is about, as short search phrases. An AI suggests them when there is one; otherwise neighbouring
    words are taken from the project's own description, because "expense tracker" finds more than "expense" and "tracker"."""
    interp = dossier.get("interpretation") or {}
    feats = [f"{f.get('name', '')}. {f.get('description', '')}" for f in interp.get("features") or []]
    caps = [c.get("text", "") if isinstance(c, dict) else str(c) for c in dossier.get("capabilities") or []]
    about = [str(interp.get("summary") or ""), str(dossier.get("summary") or ""), *feats[:14], *caps[:14]]
    if client is not None and client.available():
        from app.llm.router import wrap_untrusted_content

        prompt = ("Give 8 search phrases of 2 or 3 plain words each for finding GitHub projects that solve the same problem as this one. Name the problem and the kind "
                  f"of product, not the programming language. No brand names.\n{wrap_untrusted_content(' '.join(x for x in about if x), 'project description', 3000)}")
        try:
            res, _p = client.structured("fast", prompt, Phrases)
        except Exception:
            res = None
        good = [re.sub(r"[^a-z0-9 -]", "", p.lower()).strip() for p in (res.phrases if res else [])]
        good = [p for p in dict.fromkeys(good) if 2 <= len(p.split()) <= 4]
        if len(good) >= 3:
            return good[:8]
    score: Dict[str, float] = {}
    ok = lambda w: len(w) > 3 and w not in mm.GENERIC and w not in _PLAIN and re.fullmatch(r"[a-z][a-z-]+", w)  # noqa: E731
    for n, text in enumerate(about):
        for sent in re.split(r"[.!?:;,()\n|]+", text.lower()):
            ws = [w.strip("'\"`*_-") for w in sent.split()]
            for x, y in zip(ws, ws[1:]):
                if ok(x) and ok(y) and x != y:
                    score[f"{x} {y}"] = score.get(f"{x} {y}", 0) + (2.0 if n < 2 else 1.0)
    own = str(dossier.get("project_name") or "").lower()
    readme = next((p for p in Path(dossier.get("root_path") or ".").glob("*") if p.name.lower() in ("readme.md", "readme.rst", "readme.txt", "readme")), None) if dossier.get("root_path") else None
    if readme is not None:  # pairs a longer description keeps coming back to
        try:
            text = re.sub(r"```.*?```|`[^`]*`|https?://\S+|<[^>]+>|!?\[[^\]]*\]\([^)]*\)|^\s*\|.*$", " . ", readme.read_text(encoding="utf-8", errors="ignore")[:20000].lower(), flags=re.S | re.M)
        except OSError:
            text = ""
        seen: Dict[str, int] = {}
        for sent in re.split(r"[.!?:;,()\n|]+", text):
            ws = [w.strip("'\"`*_-#") for w in sent.split()]
            for x, y in zip(ws, ws[1:]):
                if ok(x) and ok(y) and x != y:
                    seen[f"{x} {y}"] = seen.get(f"{x} {y}", 0) + 1
        if len(score) + sum(c > 1 for c in seen.values()) < 4:  # a short description: pair up the words it repeats most
            often: Dict[str, int] = {}
            for w in re.findall(r"[a-z][a-z-]+", text):
                if ok(w) and w != own:
                    often[w] = often.get(w, 0) + 1
            top = [w for w, c in sorted(often.items(), key=lambda kv: -kv[1]) if c > 2][:4]
            score.update({f"{x} {y}": 0.5 for i, x in enumerate(top) for y in top[i + 1:]})
        for p, c in seen.items():
            if c > 1 or p in score:
                score[p] = score.get(p, 0) + min(c, 4) * 0.8
    return [p for p, _s in sorted(score.items(), key=lambda kv: -kv[1]) if own not in p.split()][:8]


def queries(dossier: Dict[str, Any], now: datetime, words: Optional[List[str]] = None) -> List[Dict[str, str]]:
    """Four searches for today. The phrases rotate, so tomorrow asks something else."""
    ph = words if words is not None else phrases(dossier)
    if not ph:
        return []
    day = now.toordinal()
    text = list(dict.fromkeys((ph[(2 * day) % len(ph)], ph[(2 * day + 1) % len(ph)])))
    lately = (now - timedelta(days=30)).date().isoformat()
    born = (now - timedelta(days=365)).date().isoformat()
    alive = (now - timedelta(days=3 * 365)).date().isoformat()
    out = [{"q": f"{t} fork:false archived:false stars:>=25 pushed:>={alive}", "sort": "stars"} for t in text]
    out += [{"q": f"{text[0]} fork:false archived:false stars:>=5 pushed:>={lately}", "sort": "updated"},
            {"q": f"{text[-1]} fork:false archived:false stars:>=5 created:>={born}", "sort": "stars"}]
    return out


def search(q: Dict[str, str], get: Callable = requests.get) -> List[mm.Candidate]:
    headers = {"Accept": "application/vnd.github+json"}
    tok = (os.environ.get("GITHUB_TOKEN") or "").strip()
    if tok:
        headers["Authorization"] = f"Bearer {tok}"
    try:
        r = get(SEARCH, params={"q": q["q"], "sort": q["sort"], "order": "desc", "per_page": 30}, headers=headers, timeout=12)
    except requests.RequestException as exc:
        raise SearchFailed("GitHub could not be reached") from exc
    if r.status_code in (403, 429):
        reset = str(r.headers.get("X-RateLimit-Reset") or "")
        wait = int(reset) - int(datetime.now(timezone.utc).timestamp()) if reset.isdigit() else 90
        raise SearchFailed("GitHub's free search limit was reached", max(60, min(wait + 5, 3600)))
    if r.status_code == 401:
        raise SearchFailed("GitHub refused the GITHUB_TOKEN in config/llm.env", 3600)
    if r.status_code != 200:
        raise SearchFailed(f"GitHub answered with error {r.status_code}")
    out = []
    for i in r.json().get("items") or []:
        text = f"{i['full_name']}. {i.get('description') or ''} {' '.join(i.get('topics') or [])}"
        tool = re.search(r"\b(library|sdk|framework|toolkit|cli|plugin|package)\b", text, re.I)
        out.append(mm.Candidate(id=f"gh:{i['full_name']}", name=i["full_name"], url=i["html_url"], source="github", text=text, kind="tools" if tool else "projects",
                                stars=int(i.get("stargazers_count") or 0), pushed_at=str(i.get("pushed_at") or "")[:10]))
    return out


def _phrases_of(store: Any, name: str, d: Dict[str, Any], client: Any) -> List[str]:
    """Kept until the project's description changes, so the AI is asked once and not every day."""
    ai = client is not None and client.available()
    key = hashlib.sha256(json.dumps([d.get("summary"), (d.get("interpretation") or {}).get("summary"), d.get("capabilities"), ai], default=str, sort_keys=True).encode()).hexdigest()[:20]
    f = store.get_fact(name, "similar-words")
    if f.get("input_hash") != key:
        store.put_fact(name, "similar-words", input_hash=key, note=json.dumps(phrases(d, client)))
        f = store.get_fact(name, "similar-words")
    return json.loads(f.get("note") or "[]")


def due(store: Any, name: str, now: datetime) -> bool:
    nxt = store.get_fact(name, "similar").get("next_due")
    try:
        return not nxt or now >= datetime.fromisoformat(nxt)
    except ValueError:
        return True


def refresh(store: Any, name: str, own: List[str], client: Any = None, db_path: Optional[str] = None, now: Optional[datetime] = None,
            find: Callable[[Dict[str, str]], List[mm.Candidate]] = search, use_network: bool = True) -> Dict[str, Any]:
    """Look for projects like ``name`` once. Returns {"total", "new", "error"}; never throws away what was already found."""
    from app.agents.daily import match_cards

    now = now or datetime.now(timezone.utc)
    d = store.get_dossier(name) or {}
    before = store.matches_for(name)
    kept = {m["id"]: m for m in before if not m.get("rejected") and m.get("candidate")}
    refused = {str(m["id"]).split(":", 2)[-1]: m for m in before if m.get("rejected")}
    cands = {c.id: c for c in mm.candidates_from_db(db_path)}
    error, wait_s, asked = "", 0, 0
    for q in queries(d, now, _phrases_of(store, name, d, client)) if use_network else []:
        try:
            for c in find(q):
                cands[c.id] = c
            asked += 1
        except SearchFailed as exc:
            error, wait_s = str(exc), exc.wait_s
            break
    fresh = [c for c in cands.values() if c.id not in refused]
    scored = mm.rerank(d, mm.score_candidates(d, fresh, own_names=own))
    unseen = [m for m in scored if m.id not in kept][:10]
    good, bad = mm.judge(unseen, d, client=client, top=10) if unseen else ([], [])
    stamp = now.isoformat()
    first_ever = not kept
    for m in good:
        kept[m.id] = {**m.model_dump(), "comparison": None, "first_seen": stamp, "is_first_batch": first_ever}
    for m in scored:  # known ones: refresh stars and activity, keep the day they were first seen
        if m.id in kept and m.id not in {g.id for g in good}:
            kept[m.id]["candidate"], kept[m.id]["score"] = m.candidate.model_dump(), m.score
    top = sorted(kept.values(), key=lambda m: -(m.get("score") or 0))
    new_ids = {m.id for m in good}
    # new finds get a fair place: up to a third of the list, even when older ones score higher
    show = [m for m in top if m["id"] in new_ids][:KEEP // 3]
    show += [m for m in top if m["id"] not in {x["id"] for x in show}][:KEEP - len(show)]
    show.sort(key=lambda m: -(m.get("score") or 0))
    rejected = [{**r, "id": f"rej:{name}:{r['id']}", "rejected": True} for r in bad] + list(refused.values())
    store.save_matches(name, show + rejected[:200])
    accepted = [mm.Match(**{k: v for k, v in m.items() if k in mm.Match.model_fields}) for m in show]
    d["comparison"] = mm.comparison_matrix(d, accepted)
    store.save_dossier(name, {k: v for k, v in d.items() if k != "updated_at"}, f"similar:{stamp}")
    cards = [c for c in store.open_cards(name) if c.get("kind") != "match"]
    store.save_cards(name, f"similar:{stamp}", cards + [c.model_dump() for c in match_cards(name, accepted)])
    new = sum(1 for m in show if m["id"] in new_ids)
    old = store.get_fact(name, "similar")
    ok = asked > 0 or not use_network
    store.put_fact(name, "similar", computed_at=stamp if ok else old.get("computed_at"), next_due=(now + (timedelta(seconds=wait_s) if error else timedelta(hours=EVERY_H))).isoformat(),
                   note=json.dumps({"error": error, "new": new if ok else 0, "total": len(show)}))
    return {"total": len(show), "new": new, "error": error}


def overview(store: Any, names: List[str], now: Optional[datetime] = None) -> List[Dict[str, Any]]:
    """What the page shows, per project."""
    now = now or datetime.now(timezone.utc)
    out = []
    for name in names:
        d = store.get_dossier(name)
        if not d:
            continue
        f = store.get_fact(name, "similar")
        info = json.loads(f.get("note") or "{}")
        rows = []
        for m in store.matches_for(name):
            if m.get("rejected") or not m.get("candidate"):
                continue
            match = mm.Match(**{k: v for k, v in m.items() if k in mm.Match.model_fields})
            e = mm.radar_entries([match], d)[0]
            seen = str(m.get("first_seen") or "")
            is_new = bool(seen and not m.get("is_first_batch") and now - datetime.fromisoformat(seen) < timedelta(days=NEW_DAYS))
            rows.append({**e, "score": m.get("score") or 0, "first_seen": seen, "is_new": is_new, "stars": match.candidate.stars, "active": match.candidate.pushed_at})
        rows.sort(key=lambda r: (not r["is_new"], -r["score"]))
        out.append({"project": name, "checked_at": f.get("computed_at"), "error": info.get("error", ""), "new": sum(r["is_new"] for r in rows), "items": rows})
    return out


def refresh_all(store: Any, projs: List[Tuple[str, str]], client: Any = None, db_path: Optional[str] = None, use_network: bool = True) -> List[str]:
    """Every project that is due. Stops at the first search limit; the background job carries on later. Returns what failed."""
    own, failed = [n for n, _p in projs], []
    for name in own:
        if store.get_dossier(name) and due(store, name, datetime.now(timezone.utc)):
            res = refresh(store, name, own, client, db_path, use_network=use_network)
            if res["error"]:
                failed.append(f"{name}: similar projects ({res['error']})")
                break
    return failed
