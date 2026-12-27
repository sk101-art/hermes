"""Critic: rule-based validation of every card (no LLM). A card that fails is
returned to its producer once (re-built with template wording) and then dropped
with a logged reason."""
from __future__ import annotations

import json
import re
from typing import List, Tuple

from app.agents.cards.models import Card

BANNED = re.compile(r"\b(may impact|potentially relevant|synergy|synergies|leverag\w*|game[- ]changer|cutting[- ]edge)\b", re.I)
PERCENT = re.compile(r"\d\s*%|\bpercent\b", re.I)
NUMBER = re.compile(r"(?<![\w.])\d+(?:\.\d+)*(?![\w.])")
TEXT_FIELDS = ("headline", "your_project", "found", "why_it_matters", "do_this")


def _corpus(card: Card) -> str:
    parts = [json.dumps(card.facts, default=str), json.dumps([i.model_dump() for i in card.items]),
             " ".join(e.title for e in card.evidence), " ".join(card.call_sites)]
    return " ".join(parts)


def critique(card: Card) -> List[str]:
    """Return the list of violations (empty = pass)."""
    problems: List[str] = []
    for f in TEXT_FIELDS:
        if not str(getattr(card, f) or "").strip():
            problems.append(f"empty field: {f}")
    if not card.evidence:
        problems.append("no evidence")
    for e in card.evidence:
        if not e.url.startswith("https://"):
            problems.append(f"evidence not resolvable: {e.url}")
    corpus = _corpus(card)
    corpus_nums = set(NUMBER.findall(corpus))
    for f in TEXT_FIELDS:
        text = str(getattr(card, f) or "")
        if BANNED.search(text):
            problems.append(f"banned phrase in {f}: {BANNED.search(text).group(0)}")
        if PERCENT.search(text):
            problems.append(f"percentage in {f}")
        if f == "do_this":
            continue  # actions quote versions/commands that come from fields already
        for n in NUMBER.findall(text):
            if n not in corpus_nums:
                problems.append(f"number {n} in {f} not found in any source field")
    return problems


def review(cards: List[Card]) -> Tuple[List[Card], List[dict]]:
    """Split into (passed, rejected-with-reasons)."""
    ok: List[Card] = []
    rejected: List[dict] = []
    for c in cards:
        probs = critique(c)
        if probs:
            rejected.append({"card_id": c.id, "project": c.project, "headline": c.headline, "reasons": probs})
        else:
            ok.append(c)
    return ok, rejected
