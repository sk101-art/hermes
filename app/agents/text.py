"""Plain-text helpers shared by every agent: no raw markdown and no words cut in half on screen."""
from __future__ import annotations

import re

_HEAD_RE = re.compile(r"^\s*#{1,6}\s*(summary|impact|description|details|overview|vulnerability details)?\s*:?\s*", re.I)
_INLINE_HEAD_RE = re.compile(r"#{1,6}\s*(summary|impact|description|details|overview|patches|workarounds|references)\b\s*:?", re.I)
_LINK_RE = re.compile(r"\[([^\]]+)\]\([^)]+\)")
_MARK_RE = re.compile(r"(\*\*|__|`+|\*(?=\S)|(?<=\S)\*)")
_WS_RE = re.compile(r"\s+")


def plain(text: object) -> str:
    """Markdown/advisory text -> one clean line of plain English."""
    s = str(text or "")
    s = _HEAD_RE.sub("", s)
    s = _INLINE_HEAD_RE.sub(" ", s)
    s = _LINK_RE.sub(r"\1", s)
    s = re.sub(r"<[^>]{1,40}>", "", s)
    s = _MARK_RE.sub("", s)
    s = s.replace("#", "")
    return _WS_RE.sub(" ", s).strip(" -:;,")


def short(text: object, limit: int = 160) -> str:
    """Clean text trimmed to ``limit`` characters at a sentence or word boundary, never mid-word."""
    s = plain(text)
    if len(s) <= limit:
        return s
    cut = s[:limit]
    end = max(cut.rfind(". "), cut.rfind("? "), cut.rfind("! "))
    if end >= limit * 0.5:
        return cut[: end + 1]
    sp = cut.rfind(" ")
    return (cut[:sp] if sp > 0 else cut).rstrip(" ,;:-(") + "…"


def plural(n: int, one: str, many: str = "") -> str:
    return f"{n} {one if n == 1 else (many or one + 's')}"
