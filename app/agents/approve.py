"""Approve fix: create a LOCAL git branch with a one-line manifest patch.

Never pushes, never touches the user's working tree: the edit is made in a
temporary ``git worktree`` that is removed afterwards. Only cards with a
``patch`` (patch/minor version bumps and floor raises) are eligible."""
from __future__ import annotations

import re
import shutil
import subprocess
import tempfile
from pathlib import Path
from typing import Any, Dict


def _git(cwd: Path, *args: str) -> subprocess.CompletedProcess:
    return subprocess.run(["git", "-C", str(cwd), *args], capture_output=True, text=True, timeout=60)


def apply_patch_text(text: str, patch: Dict[str, Any]) -> str:
    pkg, ver = patch["package"], patch["version"]
    if patch["type"] == "npm-version":
        rx = re.compile(r'("' + re.escape(pkg) + r'"\s*:\s*")([^"]*)(")')
        new, n = rx.subn(lambda m: f"{m.group(1)}^{ver}{m.group(3)}", text, count=1)
    elif patch["type"] == "pip-floor":
        rx = re.compile(r"^(\s*" + re.escape(pkg) + r")(\[[^\]]*\])?\s*([<>=!~][^#\n;]*)?", re.I | re.M)
        new, n = rx.subn(lambda m: f"{m.group(1)}{m.group(2) or ''}>={ver}", text, count=1)
    else:
        raise ValueError(f"unknown patch type {patch['type']}")
    if n != 1 or new == text:
        raise ValueError(f"could not find {pkg} in the manifest")
    return new


def create_fix_branch(project_root: str | Path, card: Dict[str, Any], proof: Dict[str, Any] | None = None) -> Dict[str, Any]:
    patch = card.get("patch")
    if not patch:
        return {"ok": False, "error": "this card has no automatic patch"}
    root = Path(project_root)
    if _git(root, "rev-parse", "--is-inside-work-tree").returncode != 0:
        return {"ok": False, "error": "project folder is not a git repository"}
    safe_pkg = re.sub(r"[^A-Za-z0-9._-]+", "-", patch["package"]).strip("-")
    branch = f"hermes/fix-{safe_pkg}-{patch['version']}"
    if _git(root, "rev-parse", "--verify", "--quiet", f"refs/heads/{branch}").returncode == 0:
        return {"ok": True, "branch": branch, "note": "branch already exists"}
    tmp = Path(tempfile.mkdtemp(prefix="hermes-fix-"))
    wt = tmp / "wt"
    try:
        r = _git(root, "worktree", "add", "-b", branch, str(wt), "HEAD")
        if r.returncode != 0:
            return {"ok": False, "error": r.stderr.strip()[:300]}
        target = wt / patch["file"]
        target.write_text(apply_patch_text(target.read_text(encoding="utf-8"), patch), encoding="utf-8")
        _git(wt, "add", patch["file"])
        msg = f"chore(deps): {patch['package']} to {patch['version']} (HERMES card {card.get('id')})"
        if proof and proof.get("ok"):
            from app.agents.prover import report_markdown

            msg += "\n\n" + report_markdown(card, proof)
        c = _git(wt, "-c", "user.name=HERMES", "-c", "user.email=hermes@localhost", "commit", "-m", msg)
        if c.returncode != 0:
            _git(root, "branch", "-D", branch)
            return {"ok": False, "error": c.stderr.strip()[:300] or c.stdout.strip()[:300]}
        return {"ok": True, "branch": branch, "file": patch["file"], "verdict": (proof or {}).get("verdict"),
                "note": "local branch only; nothing was pushed"}
    except ValueError as exc:
        _git(root, "branch", "-D", branch)
        return {"ok": False, "error": str(exc)}
    finally:
        _git(root, "worktree", "remove", "--force", str(wt))
        shutil.rmtree(tmp, ignore_errors=True)
