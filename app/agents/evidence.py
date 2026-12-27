"""Real lines from the user's own files, for the screens that show proof.

Nothing here is generated: a line is read from disk at the moment it is shown, and when the file or the
line is gone the answer is ``None``, so the page shows nothing instead of a guess."""
from __future__ import annotations

import re
from pathlib import Path
from typing import Any, Dict, Optional

MAX_LEN = 160
_LONG_TOKEN = re.compile(r"(['\"])([A-Za-z0-9_\-./+=:]{24,})\1")


def _inside(root: Path, rel: str) -> Optional[Path]:
    try:
        base = root.resolve()
        p = (base / rel).resolve()
        return p if p.is_file() and p.is_relative_to(base) and p.stat().st_size < 2_000_000 else None
    except (OSError, ValueError):
        return None


def _clean(line: str) -> str:
    """Hide long quoted values (they may be keys) and keep the line short enough to read."""
    line = _LONG_TOKEN.sub(lambda m: f"{m.group(1)}…{m.group(1)}", line.rstrip())
    return line if len(line) <= MAX_LEN else line[:MAX_LEN - 1] + "…"


def code_line(root: str | Path, site: Any) -> Optional[Dict[str, Any]]:
    """``src/app.py:19`` -> {"file", "line", "text"} read from disk."""
    m = re.match(r"^(.+?):(\d+)", str(site or ""))
    if not m:
        return None
    p = _inside(Path(root), m.group(1))
    if not p:
        return None
    try:
        lines = p.read_text(encoding="utf-8", errors="replace").splitlines()
    except OSError:
        return None
    n = int(m.group(2))
    if not 1 <= n <= len(lines) or not lines[n - 1].strip():
        return None
    return {"file": m.group(1), "line": n, "text": _clean(lines[n - 1].strip())}


def change_preview(root: str | Path, patch: Optional[Dict[str, Any]]) -> Optional[Dict[str, Any]]:
    """The exact line the fix changes, before and after (the same code that creates the fix branch)."""
    if not patch:
        return None
    from app.agents.approve import apply_patch_text

    p = _inside(Path(root), patch.get("file", ""))
    if not p:
        return None
    try:
        old = p.read_text(encoding="utf-8", errors="replace")
        new = apply_patch_text(old, patch)
    except (OSError, ValueError, KeyError):
        return None
    for i, (a, b) in enumerate(zip(old.splitlines(), new.splitlines()), 1):
        if a != b:
            return {"file": patch["file"], "line": i, "removed": _clean(a.strip()), "added": _clean(b.strip())}
    return None
