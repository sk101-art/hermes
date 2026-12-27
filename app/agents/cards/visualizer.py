"""Visualizer: deterministic ECharts option JSON from stored data. Never invents a
number; every value comes from a dossier, card, metadata record or agent step.
Each spec carries a plain-text summary (screen readers) and a table fallback."""
from __future__ import annotations

from datetime import datetime, timezone
from typing import Any, Dict, List, Optional

from app.agents.cards.models import SEV_RANK, Card, ChartSpec

# Mirrors frontend/src/styles/tokens.css (gold / ink / semantic red-amber-green).
COLORS = {
    "critical": "#b94c32",
    "high": "#26365f",
    "plan": "#4a63a3",
    "fyi": "#57617c",
    "ok": "#c3d1ec",
    "dev": "#8a94ac",
    "project": "#17203a",
    "unknown": "#dbe1ee",
}
FONT = "Inter, system-ui, sans-serif"


def _base(title: str) -> Dict[str, Any]:
    return {"textStyle": {"fontFamily": FONT, "color": "#36405c"}, "aria": {"enabled": True, "label": {"description": title}},
            "animationDuration": 400}


def dependency_graph(project: str, dossier: Dict[str, Any], cards: List[Card]) -> ChartSpec:
    status: Dict[str, str] = {}
    paths: Dict[str, List[str]] = {}
    for c in cards:
        if c.kind != "security":
            continue
        for it in c.items:
            prev = status.get(it.package)
            sev = "dev" if c.exposure == "dev" else it.severity
            if prev is None or SEV_RANK.get(sev, 9) < SEV_RANK.get(prev, 9):
                status[it.package] = sev
            if "->" in it.reach:
                paths[it.package] = [p.strip() for p in it.reach.split(":", 1)[-1].split("->") if p.strip()]
    nodes = [{"id": project, "name": project, "symbolSize": 34, "itemStyle": {"color": COLORS["project"]},
              "label": {"show": True, "position": "right", "fontWeight": "bold"}, "category": 0}]
    links: List[Dict[str, Any]] = []
    seen = {project}
    table: List[Dict[str, Any]] = []
    deps = dossier.get("dependencies") or []
    for d in deps[:80]:
        name = d.get("name")
        if not name or name in seen:
            continue
        seen.add(name)
        st = status.get(name) or ("dev" if d.get("dev") else "ok")
        ver = d.get("locked_version") or d.get("installed_version") or d.get("floor_version") or "?"
        nodes.append({"id": name, "name": name, "value": ver, "symbolSize": 16 if st in ("critical", "high") else 11,
                      "itemStyle": {"color": COLORS.get(st, COLORS["ok"])},
                      "label": {"show": st in ("critical", "high", "plan"), "position": "right"},
                      "tooltip": {"formatter": f"{name}@{ver} · {st}"}})
        links.append({"source": project, "target": name})
        table.append({"package": name, "version": ver, "status": st, "via": "direct"})
    for pkg, chain in paths.items():
        prev = project
        for hop in chain:
            if hop not in seen:
                seen.add(hop)
                st = status.get(hop, "ok")
                nodes.append({"id": hop, "name": hop, "symbolSize": 14 if hop == pkg else 9,
                              "itemStyle": {"color": COLORS.get(st, COLORS["ok"])},
                              "label": {"show": hop == pkg, "position": "right"}})
                table.append({"package": hop, "version": "", "status": st, "via": " -> ".join(chain)})
            if prev != hop:
                links.append({"source": prev, "target": hop})
            prev = hop
    for pkg, st in status.items():
        if pkg not in seen:
            seen.add(pkg)
            nodes.append({"id": pkg, "name": pkg, "symbolSize": 12, "itemStyle": {"color": COLORS.get(st, COLORS["ok"])},
                          "label": {"show": st in ("critical", "high"), "position": "right"}})
            links.append({"source": project, "target": pkg, "lineStyle": {"type": "dashed"}})
            table.append({"package": pkg, "version": "", "status": st, "via": "transitive"})
    flagged = sum(1 for r in table if r["status"] in ("critical", "high"))
    opt = _base(f"Dependency map of {project}")
    opt.update({
        "tooltip": {},
        "series": [{"type": "graph", "layout": "force", "roam": True, "draggable": True,
                    "force": {"repulsion": 220, "edgeLength": [40, 120], "gravity": 0.08},
                    "labelLayout": {"hideOverlap": True}, "data": nodes, "links": links,
                    "lineStyle": {"color": "#c3cfe6", "width": 1}, "emphasis": {"focus": "adjacency"}}],
    })
    return ChartSpec(id=f"{project}:deps", kind="graph", title="Dependency map",
                     summary=f"{project} has {len(deps)} direct dependencies; {flagged} need attention now.",
                     option=opt, table=table)


def advisory_bars(project: str, cards: List[Card]) -> ChartSpec:
    rows: Dict[str, Dict[str, int]] = {}
    for c in cards:
        if c.kind != "security":
            continue
        for it in c.items:
            sev = "dev" if c.exposure == "dev" else it.severity
            r = rows.setdefault(it.package, {"critical": 0, "high": 0, "plan": 0, "fyi": 0, "dev": 0})
            r[sev] = r.get(sev, 0) + max(1, len(it.advisory_ids))
    order = sorted(rows, key=lambda p: (-rows[p]["critical"], -rows[p]["high"], -sum(rows[p].values())))[:20]
    series = []
    for sev in ("critical", "high", "plan", "fyi", "dev"):
        series.append({"name": "build/test only" if sev == "dev" else sev, "type": "bar", "stack": "adv",
                       "itemStyle": {"color": COLORS[sev]}, "data": [rows[p][sev] for p in order]})
    opt = _base(f"Known problems by package in {project}")
    opt.update({"tooltip": {"trigger": "axis"}, "legend": {"top": 0},
                "grid": {"left": 140, "right": 24, "top": 32, "bottom": 24},
                "xAxis": {"type": "value", "name": "problems", "minInterval": 1},
                "yAxis": {"type": "category", "data": order, "inverse": True}, "series": series})
    total = sum(sum(r.values()) for r in rows.values())
    return ChartSpec(id=f"{project}:advisories", kind="bar", title="Known problems by package",
                     summary=f"{total} known problem{'' if total == 1 else 's'} in {len(rows)} package{'' if len(rows) == 1 else 's'} of {project}.",
                     option=opt, table=[{"package": p, **rows[p]} for p in order])


def freshness_timeline(project: str, metas: Dict[str, Dict[str, Any]], now: Optional[datetime] = None) -> ChartSpec:
    now = now or datetime.now(timezone.utc)
    points = []
    table = []
    for name, m in sorted(metas.items()):
        last = m.get("last_release")
        if not last:
            continue
        try:
            d = datetime.fromisoformat(str(last).replace("Z", "+00:00"))
        except ValueError:
            continue
        months = (now.year - d.year) * 12 + now.month - d.month
        color = COLORS["critical"] if months >= 18 else COLORS["plan"] if months >= 6 else COLORS["ok"]
        points.append({"value": [d.date().isoformat(), name], "itemStyle": {"color": color}})
        table.append({"package": name, "last_release": d.date().isoformat(), "months_ago": months,
                      "latest": m.get("latest")})
    stale = sum(1 for r in table if r["months_ago"] >= 18)
    opt = _base(f"Last release date of each dependency in {project}")
    opt.update({"tooltip": {"trigger": "item"}, "grid": {"left": 150, "right": 24, "top": 16, "bottom": 32},
                "xAxis": {"type": "time"}, "yAxis": {"type": "category", "data": [r["package"] for r in table]},
                "series": [{"type": "scatter", "symbolSize": 10, "data": points}]})
    return ChartSpec(id=f"{project}:freshness", kind="timeline", title="How old your packages are",
                     summary=f"{len(table)} dependencies checked; {stale} with no release in 18 or more months.",
                     option=opt, table=table)


def upgrade_path(package: str, current: Optional[str], target: Optional[str], releases: Dict[str, str],
                 breaking_tags: Optional[List[str]] = None) -> ChartSpec:
    import re

    def key(v: str):
        return tuple(int(n) for n in re.findall(r"\d+", v.split("+", 1)[0])[:3]) or (0,)

    finals = sorted((v for v in releases if not re.search(r"[a-z]", v.split("+", 1)[0].lstrip("v"), re.I)), key=key)
    lo = key(current or "0")
    hi = key(target) if target else (10 ** 6,)
    window = [v for v in finals if lo <= key(v) <= hi][-40:]
    breaking = set(breaking_tags or [])
    data = []
    table = []
    prev_major = key(current or "0")[0]
    for v in window:
        major = key(v)[0]
        is_break = major > prev_major or v in breaking
        prev_major = major
        data.append({"value": [releases[v][:10], v], "symbolSize": 14 if is_break else 8,
                     "itemStyle": {"color": COLORS["critical"] if is_break else COLORS["plan"]}})
        table.append({"version": v, "released": releases[v][:10], "breaking": is_break})
    opt = _base(f"Upgrade path for {package}")
    opt.update({"tooltip": {}, "xAxis": {"type": "time"}, "yAxis": {"type": "category", "data": [r["version"] for r in table]},
                "grid": {"left": 90, "right": 24, "top": 16, "bottom": 32},
                "series": [{"type": "line", "step": "end", "data": data, "lineStyle": {"color": "#c3cfe6"}}]})
    n_break = sum(1 for r in table if r["breaking"])
    return ChartSpec(id=f"upgrade:{package}", kind="upgrade", title=f"Upgrade path: {package}",
                     summary=f"{len(table)} releases from {current} to {target or 'latest'}; {n_break} marked breaking.",
                     option=opt, table=table)


def health_heatmap(rows: List[Dict[str, Any]]) -> ChartSpec:
    """rows: {project, security, freshness, maintenance, license} each in ok|fyi|plan|high|critical."""
    dims = ["security", "freshness", "maintenance", "license"]
    level = {"ok": 0, "fyi": 1, "plan": 2, "high": 3, "critical": 4}
    projects = [r["project"] for r in rows]
    data = []
    for yi, r in enumerate(rows):
        for xi, dim in enumerate(dims):
            v = r.get(dim, "ok")
            data.append({"value": [xi, yi, level.get(v, 0)], "label": {"show": True, "formatter": v}})
    opt = _base("Health of every project by dimension")
    opt.update({"tooltip": {}, "grid": {"left": 120, "right": 24, "top": 24, "bottom": 40},
                "xAxis": {"type": "category", "data": dims}, "yAxis": {"type": "category", "data": projects},
                "visualMap": {"show": False, "min": 0, "max": 4, "inRange": {"color": [COLORS["ok"], "#c3d1ec", "#9db0d8", COLORS["high"], COLORS["critical"]]}},
                "series": [{"type": "heatmap", "data": data, "label": {"show": True, "color": "#fff"}}]})
    worst = [r["project"] for r in rows if any(r.get(d) in ("critical", "high") for d in dims)]
    return ChartSpec(id="health:heatmap", kind="heatmap", title="Project health",
                     summary=(f"{len(worst)} of {len(rows)} projects need attention: {', '.join(worst)}." if worst
                              else f"All {len(rows)} projects are healthy."),
                     option=opt, table=rows)


def trace_gantt(steps: List[Dict[str, Any]]) -> ChartSpec:
    t = 0.0
    data = []
    table = []
    agents = []
    for s in steps:
        dur = float(s.get("duration_ms") or 0)
        agents.append(s["agent"])
        color = COLORS["ok"] if s.get("status") == "ok" else COLORS["high"] if s.get("status") == "partial" else COLORS["critical"]
        data.append({"value": [len(agents) - 1, round(t), round(t + max(dur, 1)), round(dur)], "itemStyle": {"color": color}})
        table.append({"agent": s["agent"], "status": s.get("status"), "ms": round(dur), "in": s.get("items_in"),
                      "out": s.get("items_out"), "error": s.get("error")})
        t += dur
    opt = _base("Agent trace of the last run")
    opt.update({"tooltip": {}, "grid": {"left": 170, "right": 40, "top": 16, "bottom": 32},
                "xAxis": {"type": "value", "name": "ms"}, "yAxis": {"type": "category", "data": agents},
                "series": [{"type": "custom", "renderItem": "__gantt__", "encode": {"x": [1, 2], "y": 0}, "data": data}]})
    failed = [r["agent"] for r in table if r["status"] not in ("ok",)]
    return ChartSpec(id="trace:gantt", kind="gantt", title="Agent trace",
                     summary=f"{len(table)} agent steps in {round(t)} ms" + (f"; not fully ok: {', '.join(failed)}." if failed else "; all ok."),
                     option=opt, table=table)


def radar_quadrant(entries: List[Dict[str, Any]]) -> ChartSpec:
    """entries: {name, ring: adopt|trial|assess|hold, quadrant: tools|libraries|research|projects, reason, url}"""
    rings = ["adopt", "trial", "assess", "hold"]
    quads = ["tools", "libraries", "research", "projects"]
    data = []
    for i, e in enumerate(entries):
        r = rings.index(e.get("ring", "assess")) if e.get("ring") in rings else 2
        q = quads.index(e.get("quadrant", "projects")) if e.get("quadrant") in quads else 3
        angle = q * 90 + 15 + (i * 37) % 60
        data.append({"name": e["name"], "value": [r + 0.5, angle], "reason": e.get("reason", ""), "url": e.get("url")})
    opt = _base("Radar of tools and research for your stack")
    opt.update({"polar": {}, "angleAxis": {"type": "value", "min": 0, "max": 360, "interval": 90, "axisLabel": {"show": False}},
                "radiusAxis": {"type": "value", "min": 0, "max": 4, "interval": 1, "axisLabel": {"show": False}},
                "tooltip": {}, "series": [{"type": "scatter", "coordinateSystem": "polar", "symbolSize": 12,
                                            "itemStyle": {"color": COLORS["plan"]}, "label": {"show": True, "position": "right", "formatter": "{b}"},
                                            "data": data}]})
    return ChartSpec(id="radar", kind="radar", title="Radar", summary=f"{len(entries)} items placed on the radar.",
                     option=opt, table=entries)
