"""Deterministic Impact Analyst: finds call sites (file:line) for dependencies."""
from __future__ import annotations

import os
import re
from pathlib import Path
from typing import List

from pydantic import BaseModel, Field

_IGNORE = {".git", "node_modules", "__pycache__", "dist", "build", "site-packages", "tests", "eval", "docs"}


class ImpactNote(BaseModel):
    package: str
    call_sites: List[str] = Field(default_factory=list)
    summary: str


def find_call_sites(root_path: str | Path, package: str, max_sites: int = 10) -> ImpactNote:
    root = Path(root_path)
    mod = package.replace("-", "_").lower()
    pat = re.compile(rf"^\s*(?:from\s+{re.escape(mod)}\b|import\s+{re.escape(mod)}\b)", re.I)
    sites: List[str] = []
    if root.exists():
        for dirpath, dirs, files in os.walk(root):
            dirs[:] = sorted(d for d in dirs if d not in _IGNORE and not d.startswith((".venv", "venv")))
            for fn in sorted(files):
                if not fn.endswith(".py"):
                    continue
                p = Path(dirpath) / fn
                rel = p.relative_to(root).as_posix()
                try:
                    for i, line in enumerate(p.read_text(encoding="utf-8", errors="ignore").splitlines(), 1):
                        if pat.search(line):
                            sites.append(f"{rel}:{i}")
                            if len(sites) >= max_sites:
                                break
                except Exception:
                    continue
                if len(sites) >= max_sites:
                    break
            if len(sites) >= max_sites:
                break
    summary = (
        f"{package} is imported in {len(sites)} location(s): {', '.join(sites[:3])}"
        if sites
        else f"No direct Python imports of {package} found in project source."
    )
    return ImpactNote(package=package, call_sites=sites, summary=summary)
