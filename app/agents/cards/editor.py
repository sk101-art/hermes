"""Editor: ranks cards into the Daily Brief (max 3 "Do today" actions across all
projects), keeps first-seen dates so repeated findings read as "open since"."""
from __future__ import annotations

from datetime import datetime
from typing import Any, Dict, List, Optional

from app.agents.cards.models import SEV_RANK, Card, DailyBrief

_EFFORT = {"~5 min": 0, "~30 min": 1, "half day": 2}
MAX_ACTIONS = 3


def rank_key(c: Card):
    return (SEV_RANK[c.severity], c.exposure == "dev", _EFFORT[c.effort], -len(c.call_sites), c.project)


def build_brief(cards: List[Card], projects: List[Dict[str, Any]], run: Dict[str, Any],
                user_name: Optional[str] = None, now: Optional[datetime] = None) -> DailyBrief:
    now = now or datetime.now()
    ranked = sorted(cards, key=rank_key)
    actionable = [c for c in ranked if c.severity in ("critical", "high") and c.exposure != "dev"]
    do_today = actionable[:MAX_ACTIONS]
    chosen = {c.id for c in do_today}
    worth = [c for c in ranked if c.id not in chosen]
    part = "morning" if now.hour < 12 else ("afternoon" if now.hour < 18 else "evening")
    who = f", {user_name}" if user_name else ""
    if do_today:
        n = len(do_today)
        greet = f"Good {part}{who}. {n} thing{'s' if n != 1 else ''} worth doing today."
    elif cards:
        greet = f"Good {part}{who}. Nothing urgent today; {len(worth)} item{'s' if len(worth) != 1 else ''} worth knowing."
    else:
        greet = f"Good {part}{who}. Nothing new across your projects."
    partial = [f"{u}" for u in run.get("unchecked", [])]
    return DailyBrief(date=now.date().isoformat(), greeting=greet, do_today=do_today, worth_knowing=worth,
                      projects=projects, run=run, partial_reasons=partial)
