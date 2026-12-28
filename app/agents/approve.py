"""Approve fix: create a LOCAL git branch with a one-line manifest patch.

Never pushes, never touches the user's working tree: the edit is made in a
temporary ``git worktree`` that is removed afterwards. Only cards with a
``patch`` (patch/minor version bumps and floor raises) are eligible."""
from __future__ import annotations

import hashlib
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
    elif patch["type"] == "pip-floor" and str(patch.get("file", "")).endswith(".toml"):
        name = re.sub(r"[-_.]+", "[-_.]+", re.escape(pkg).replace(r"\-", "-").replace(r"\.", "."))
        # [project] style: "jinja2[i18n]>=3.0; python_version>'3.8'"  and  poetry style: jinja2 = "^3.0"
        rx = re.compile(r"""(["'])(""" + name + r""")(\[[^\]]*\])?\s*([<>=!~][^"';]*?)?(\s*;[^"]*)?\1(?!\s*[=:])""", re.I)
        new, n = rx.subn(lambda m: f"{m.group(1)}{m.group(2)}{m.group(3) or ''}>={ver}{m.group(5) or ''}{m.group(1)}", text)
        if not n:
            rx = re.compile(r"""^(\s*["']?""" + name + r"""["']?\s*=\s*(?:\{[^}\n]*?version\s*=\s*)?["'])([^"']*)(["'])""", re.I | re.M)
            new, n = rx.subn(lambda m: f"{m.group(1)}>={ver}{m.group(3)}", text)
        n = min(n, 1)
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
    ver = str((proof or {}).get("version") or patch["version"])
    group = patch["type"] == "npm-audit-fix"
    tested = (proof or {}).get("tested_files") or []
    if group and not tested:
        return {"ok": False, "error": "Test this fix first. The branch is made from the tested package list."}
    branch = f"hermes/fix-{len(patch['packages'])}-packages" if group else f"hermes/fix-{safe_pkg}-{ver}"
    if _git(root, "rev-parse", "--verify", "--quiet", f"refs/heads/{branch}").returncode == 0:
        return {"ok": True, "branch": branch, "note": "branch already exists"}
    tmp = Path(tempfile.mkdtemp(prefix="hermes-fix-"))
    wt = tmp / "wt"
    try:
        r = _git(root, "worktree", "add", "-b", branch, str(wt), "HEAD")
        if r.returncode != 0:
            return {"ok": False, "error": r.stderr.strip()[:300]}
        target = wt / patch["file"]
        if not group:
            target.write_text(apply_patch_text(target.read_text(encoding="utf-8"), {**patch, "version": ver}), encoding="utf-8")
        files = [patch["file"]]
        for t in tested:  # the exact files that were tested, not a fresh guess
            from app.agents.proof import _shared

            data = (_shared() / "kept" / re.sub(r"[^0-9a-f]", "", t["sha"])).read_bytes()
            if hashlib.sha256(data).hexdigest() != t["sha"]:
                raise ValueError("The saved test result was changed. Test the fix again.")
            (wt / t["file"]).write_bytes(data)
            files.append(t["file"])
        for e in (proof or {}).get("edits") or []:
            p = (wt / e["file"]).resolve()
            if not p.is_relative_to(wt.resolve()) or not p.is_file() or p.read_text(encoding="utf-8").count(e["find"]) != 1:
                raise ValueError(f"{e['file']} changed since the test. Test the fix again.")
            p.write_text(p.read_text(encoding="utf-8").replace(e["find"], e["replace"], 1), encoding="utf-8")
            files.append(e["file"])
        _git(wt, "add", *dict.fromkeys(files))
        msg = (f"chore(deps): move {len(patch['packages'])} package{'s' if len(patch['packages']) != 1 else ''} to safe versions (HERMES card {card.get('id')})" if group
               else f"chore(deps): {patch['package']} to {ver} (HERMES card {card.get('id')})")
        if proof and proof.get("ok"):
            from app.agents.prover import report_markdown

            msg += "\n\n" + report_markdown(card, proof)
        c = _git(wt, "-c", "user.name=HERMES", "-c", "user.email=hermes@localhost", "commit", "-m", msg)
        if c.returncode != 0:
            _git(root, "branch", "-D", branch)
            return {"ok": False, "error": c.stderr.strip()[:300] or c.stdout.strip()[:300]}
        return {"ok": True, "branch": branch, "file": patch["file"], "verdict": (proof or {}).get("verdict"),
                "note": "local branch only; nothing was pushed"}
    except (ValueError, OSError) as exc:
        _git(root, "worktree", "remove", "--force", str(wt))
        _git(root, "branch", "-D", branch)
        return {"ok": False, "error": str(exc) if isinstance(exc, ValueError) else "The tested files are gone. Test the fix again."}
    finally:
        _git(root, "worktree", "remove", "--force", str(wt))
        shutil.rmtree(tmp, ignore_errors=True)
