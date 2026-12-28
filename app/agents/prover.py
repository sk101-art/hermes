"""Proven Fix: apply a card's patch to a private copy of the project and prove whether it breaks anything.

Never touches the user's folder. The copy gets its own environment, no API keys, a private HOME, and the
network is cut for the build and test steps (it is only needed to install packages). The verdict is decided
by rules from real command results:

  Safe to merge  install + build + tests pass after the change, and tests are no worse than before
  Breaks tests   tests that passed before fail after (failing test names and log tail attached)
  Review needed  no tests, tests already failing before, install failed, or something took too long
"""
from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Tuple

from app.agents.approve import apply_patch_text
from app.agents.scout.lockfiles import find_js_lock

SKIP = {".git", "node_modules", ".venv", "venv", "env", "__pycache__", "dist", "build", ".next", "out", "coverage",
        ".pytest_cache", ".mypy_cache", ".tox", "target"}
SECRET_RE = re.compile(r"KEY|TOKEN|SECRET|PASSWORD|PASSWD|CREDENTIAL|COOKIE|SESSION", re.I)
DEAD_PROXY = "http://127.0.0.1:9"  # nothing listens here: blocks network for build/test steps
TIMEOUT_S = int(os.environ.get("HERMES_PROOF_TIMEOUT", "600"))

Runner = Callable[[List[str], Path, Dict[str, str], int], Tuple[int, str]]


def default_runner(cmd: List[str], cwd: Path, env: Dict[str, str], timeout: int) -> Tuple[int, str]:
    try:
        p = subprocess.run(cmd, cwd=str(cwd), env=env, capture_output=True, text=True, timeout=timeout,
                           shell=(os.name == "nt" and cmd[0] in ("npm", "npx")))
        return p.returncode, (p.stdout or "") + (p.stderr or "")
    except subprocess.TimeoutExpired:
        return 124, f"timed out after {timeout} s"
    except FileNotFoundError as exc:
        return 127, f"command not found: {exc}"


def clean_env(home: Path, offline: bool) -> Dict[str, str]:
    """Environment for every proof step: no secrets of any kind, private HOME, optional network cut."""
    env = {k: v for k, v in os.environ.items() if not SECRET_RE.search(k) and not k.startswith(("HERMES_", "GEMINI", "OPENROUTER", "GROQ", "NVIDIA", "CEREBRAS", "TELEGRAM", "GITHUB"))}
    env.update({"HOME": str(home), "USERPROFILE": str(home), "PIP_DISABLE_PIP_VERSION_CHECK": "1",
                "PYTHONDONTWRITEBYTECODE": "1", "CI": "1", "npm_config_audit": "false", "npm_config_fund": "false"})
    if offline:
        env.update({"HTTP_PROXY": DEAD_PROXY, "HTTPS_PROXY": DEAD_PROXY, "http_proxy": DEAD_PROXY,
                    "https_proxy": DEAD_PROXY, "NO_PROXY": "127.0.0.1,localhost", "PIP_NO_INDEX": "1",
                    "npm_config_offline": "true"})
    return env


def copy_project(src: Path, dst: Path) -> None:
    def ignore(d: str, names: List[str]) -> List[str]:
        # Hidden folders (.agents, .claude, .idea...) are tool files, not the app; they also often hold broken links.
        return [n for n in names if n in SKIP or n == "llm.env" or (n.startswith(".env") and n not in ENV_TEMPLATES)
                or (n.startswith(".") and (Path(d) / n).is_dir())]

    try:
        shutil.copytree(src, dst, ignore=ignore, symlinks=False, ignore_dangling_symlinks=True)
    except shutil.Error:
        # One unreadable file (a link Windows cannot follow, a locked log) must not stop the test; the
        # rest was copied. If something that matters is missing, the "before" run shows it.
        if not dst.is_dir() or not any(dst.iterdir()):
            raise


def tree_hash(root: Path) -> str:
    import hashlib

    h = hashlib.sha256()
    for dp, dirs, files in os.walk(root):
        dirs[:] = sorted(d for d in dirs if d not in SKIP)
        for fn in sorted(files):
            p = Path(dp) / fn
            try:
                st = p.stat()
                h.update(f"{p.relative_to(root).as_posix()}:{st.st_size}:{st.st_mtime_ns}".encode())
            except OSError:
                pass
    return h.hexdigest()[:16]


# --- what to run -----------------------------------------------------------------------

def _other_installer(lock: Path) -> List[str]:
    """yarn and pnpm projects are installed with their own tool, in the version their lockfile was written by."""
    text = lock.read_text(encoding="utf-8", errors="ignore")[:4000]
    if lock.name == "pnpm-lock.yaml":
        m = re.search(r"lockfileVersion:\s*'?(\d+)", text)
        major = {5: "7", 6: "8"}.get(int(m.group(1)) if m else 9, "10")
        return ["npx", "--yes", f"pnpm@{major}", "install", "--ignore-scripts", "--no-frozen-lockfile"]
    if "__metadata:" in text:
        return ["npx", "--yes", "@yarnpkg/cli-dist@4", "install", "--mode=skip-build"]
    return ["npx", "--yes", "yarn@1.22.22", "install", "--ignore-scripts", "--ignore-engines", "--non-interactive"]


def _test_needs(pyproject: Path) -> Tuple[List[str], List[str]]:
    """(extras, packages) a pyproject.toml lists for its tests, so its own test run can start."""
    try:
        import tomllib
    except ModuleNotFoundError:
        import tomli as tomllib  # type: ignore[no-redef]
    try:
        d = tomllib.loads(pyproject.read_text(encoding="utf-8", errors="ignore"))
    except (OSError, tomllib.TOMLDecodeError):
        return [], []
    rx = re.compile(r"^(tests?|testing|dev|development)$", re.I)
    extras = [k for k in ((d.get("project") or {}).get("optional-dependencies") or {}) if rx.match(k)]
    groups = d.get("dependency-groups") or {}
    pk: List[str] = []

    def add(name: str, seen: tuple = ()) -> None:
        for x in groups.get(name) or []:
            if isinstance(x, str):
                pk.append(x)
            elif isinstance(x, dict) and x.get("include-group") and x["include-group"] not in seen:
                add(x["include-group"], (*seen, name))
    for g in groups:
        if rx.match(g):
            add(g)
    return extras, list(dict.fromkeys(pk))


def plan_commands(root: Path, ecosystem: str, manifest: str) -> Dict[str, Any]:
    """Install / build / test commands for the sub-project that owns ``manifest`` (general rules, no project names)."""
    mdir = (root / manifest).parent if manifest else root
    eco = (ecosystem or "").lower()
    if eco in ("npm", "node", "javascript") or (mdir / "package.json").exists() and eco not in ("pypi", "python"):
        pkg = {}
        try:
            pkg = json.loads((mdir / "package.json").read_text(encoding="utf-8"))
        except Exception:
            pass
        scripts = pkg.get("scripts") or {}
        test = scripts.get("test", "")
        has_test = bool(test) and "no test specified" not in test
        has_lock = (mdir / "package-lock.json").exists()
        other = None if has_lock else find_js_lock(mdir, root)
        if other is not None:
            return {"kind": "node", "cwd": mdir, "install": _other_installer(other), "install_cwd": other.parent, "lock": other,
                    "build": ["npm", "run", "build"] if "build" in scripts else None, "test": ["npm", "test", "--silent"] if has_test else None}
        return {"kind": "node", "cwd": mdir,
                "install": ["npm", "ci" if has_lock else "install", "--ignore-scripts", "--no-audit", "--no-fund"],
                "build": ["npm", "run", "build"] if "build" in scripts else None,
                "test": ["npm", "test", "--silent"] if has_test else None}
    venv_py = "Scripts/python.exe" if os.name == "nt" else "bin/python"
    reqs = [p.name for p in sorted(mdir.glob("requirements*.txt"))]
    has_tests = any((mdir / d).is_dir() for d in ("tests", "test")) or any(mdir.glob("test_*.py"))
    install = [["{venv}/" + venv_py, "-m", "pip", "install", "-q", "-r", r] for r in reqs]
    if not install and (mdir / "pyproject.toml").exists():
        extras, pk = _test_needs(mdir / "pyproject.toml") if has_tests else ([], [])
        install = [["{venv}/" + venv_py, "-m", "pip", "install", "-q", "-e", f".[{','.join(extras)}]" if extras else ".", *pk]]
    return {"kind": "python", "cwd": mdir, "venv_py": venv_py,
            "install": install,
            "build": ["{venv}/" + venv_py, "-m", "compileall", "-q", "."],
            "test": (["{venv}/" + venv_py, "-m", "pytest", "-q", "-p", "no:cacheprovider", "--maxfail=50"] if has_tests else None),
            "needs_pytest": has_tests}


# --- reading results ---------------------------------------------------------------------

_PY = re.compile(r"(\d+) (passed|failed|error|errors)\b")
_FAILED_NAMES = re.compile(r"^(?:FAILED|ERROR) (\S+)", re.M)
_NODE_PASS, _NODE_FAIL = re.compile(r"^# pass (\d+)", re.M), re.compile(r"^# fail (\d+)", re.M)
_JEST = re.compile(r"Tests:\s+(?:(\d+) failed, )?(?:\d+ skipped, )?(\d+) passed", re.I)
_VITEST = re.compile(r"Tests\s+(?:(\d+) failed \| )?(\d+) passed", re.I)


def parse_tests(out: str) -> Dict[str, Any]:
    passed = failed = None
    if _PY.search(out or ""):
        passed = failed = 0
        for n, word in _PY.findall(out):
            if word == "passed":
                passed += int(n)
            else:
                failed += int(n)
    elif _NODE_PASS.search(out or ""):
        passed = int(_NODE_PASS.findall(out)[-1])
        failed = int((_NODE_FAIL.findall(out) or ["0"])[-1])
    else:
        m = _JEST.search(out or "") or _VITEST.search(out or "")
        if m:
            failed, passed = int(m.group(1) or 0), int(m.group(2))
    names = _FAILED_NAMES.findall(out or "")[:20]
    return {"passed": passed, "failed": failed, "failed_names": names}


def verdict(before: Dict[str, Any], after: Dict[str, Any]) -> Tuple[str, str]:
    """Rule-based verdict word + one plain sentence explaining it."""
    if after.get("install_rc", 0) != 0 and before.get("install_rc", 0) != 0:
        return "Review needed", "The project could not be installed in a clean copy even before the update, so the fix could not be tested."
    if after.get("install_rc", 0) != 0:
        return "Review needed", "The upgraded version could not be installed in a clean copy, so HERMES could not test it."
    if after.get("timed_out") or before.get("timed_out"):
        return "Review needed", f"The tests took longer than {TIMEOUT_S // 60} minutes, so HERMES stopped them."
    if after.get("build_rc", 0) != 0 and before.get("build_rc", 0) != 0:
        return "Review needed", "The project did not build before the update either, so the fix could not be judged."
    if after.get("build_rc", 0) != 0:
        return "Breaks tests", "The project no longer builds after the upgrade."
    bt, at = before.get("tests") or {}, after.get("tests") or {}
    if at.get("passed") is None:
        if after.get("test_cmd") is None:
            return "Review needed", "The project has no automated tests, so only install and build were checked (both passed)."
        return "Review needed", "The tests ran but HERMES could not read their results."
    if bt.get("passed") is not None and (bt.get("failed") or 0) > 0 and (at.get("failed") or 0) >= (bt.get("failed") or 0):
        newly = sorted(set(at.get("failed_names") or []) - set(bt.get("failed_names") or []))
        if newly:
            return "Breaks tests", f"{len(newly)} test{'s' if len(newly) != 1 else ''} that passed before now fail."
        return "Review needed", "Some tests were already failing before the upgrade; none got worse."
    if (at.get("failed") or 0) > 0 or (bt.get("passed") is not None and (at.get("passed") or 0) < (bt.get("passed") or 0)):
        n = at.get('failed') or 0
        return "Breaks tests", (f"{n} test{'s' if n != 1 else ''} {'fail' if n != 1 else 'fails'} after the upgrade." if n
                                else "Fewer tests pass after the upgrade than before.")
    return "Safe to merge", "Installs, builds and passes every test, the same as before."


# --- the proof run --------------------------------------------------------------------------

def _resolve(cmd: Optional[List[str]], venv: Path) -> Optional[List[str]]:
    return [c.replace("{venv}", str(venv)) for c in cmd] if cmd else None


def own_setup(cwd: Path) -> bool:
    """Packages may never run install scripts here. The project's own postinstall (such as `prisma generate`) is the user's code, like its build."""
    try:
        return bool((json.loads((cwd / "package.json").read_text(encoding="utf-8")).get("scripts") or {}).get("postinstall"))
    except (OSError, ValueError, AttributeError):
        return False


ENV_TEMPLATES = (".env.example", ".env.sample", ".env.template")


def env_from_template(cwd: Path) -> None:
    """Real .env files are never copied. The placeholder file a project ships for newcomers is, so a build that only checks the names can run."""
    src = next((cwd / n for n in ENV_TEMPLATES if (cwd / n).is_file()), None)
    for name in (".env", ".env.local") if src else ():
        if not (cwd / name).exists():
            shutil.copyfile(src, cwd / name)


def _phase(plan: Dict[str, Any], cwd: Path, venv: Path, home: Path, run: Runner, progress, label: str,
           test_env: Optional[Dict[str, str]] = None, shared: Optional[Path] = None) -> Dict[str, Any]:
    res: Dict[str, Any] = {"install_rc": 0, "build_rc": 0, "timed_out": False}
    online = clean_env(home, offline=False)
    offline = clean_env(home, offline=True)
    # Private copies have no git history, and an updated package list no longer matches its lockfile: both are expected.
    online.update({"SETUPTOOLS_SCM_PRETEND_VERSION": "1.0.0", "PBR_VERSION": "1.0.0", "YARN_ENABLE_IMMUTABLE_INSTALLS": "false", "YARN_ENABLE_TELEMETRY": "0",
                   "COREPACK_ENABLE_STRICT": "0", "npm_config_manage_package_manager_versions": "false"})
    if shared is not None:  # downloads are kept between proofs, so the second one is quick
        online.update({"PIP_CACHE_DIR": str(shared / "pip"), "npm_config_cache": str(shared / "npm")})
    marker = venv / ".hermes-ready"
    installs: List[Any] = []
    if plan["kind"] == "python" and marker.exists():
        progress(f"Reusing the environment from an earlier test ({label})")
    elif plan["kind"] == "python":
        if not venv.exists():
            progress(f"Creating a clean Python environment ({label})")
            rc, out = run([sys.executable, "-m", "venv", str(venv)], cwd, online, TIMEOUT_S)
            if rc != 0:
                res["install_rc"], res["install_log"] = rc, out[-2000:]
                return res
        installs = [_resolve(c, venv) for c in plan["install"]]
        if plan.get("needs_pytest"):
            installs.append(_resolve(["{venv}/" + plan["venv_py"], "-m", "pip", "install", "-q", "pytest"], venv))
    else:
        installs = [plan["install"]]
    for cmd in installs:
        progress(f"Installing packages ({label})")
        rc, out = run(cmd, plan.get("install_cwd") or cwd, online, TIMEOUT_S)
        if rc != 0:
            res.update(install_rc=rc, install_log=out[-2000:], timed_out=rc == 124)
            return res
    if plan["kind"] == "python" and venv.exists() and shared is not None:
        marker.write_text("ok", encoding="utf-8")
    if plan["kind"] == "node":
        env_from_template(cwd)
        if own_setup(cwd):
            progress(f"Running your project's own setup step ({label})")
            cmd = ["npm", "run", "postinstall"]
            rc, out = run(cmd, cwd, offline, TIMEOUT_S)
            if rc != 0:  # some tools (Prisma) download a file here; no keys are in this environment
                rc, out = run(cmd, cwd, online, TIMEOUT_S)
            res.update(setup_rc=rc, setup_log=out[-2000:])  # a failure is not fatal: the build shows whether it mattered
    if plan.get("build"):
        progress(f"Building ({label}, network off)")
        rc, out = run(_resolve(plan["build"], venv), cwd, offline, TIMEOUT_S)
        res.update(build_rc=rc, build_log=out[-2000:])
        if rc == 124:
            res["timed_out"] = True
            return res
    res["test_cmd"] = plan.get("test")
    if plan.get("test"):
        progress(f"Running your tests ({label}, network off)")
        rc, out = run(_resolve(plan["test"], venv), cwd, {**offline, **(test_env or {})}, TIMEOUT_S)
        res.update(test_rc=rc, tests=parse_tests(out), test_log=out[-4000:], timed_out=rc == 124)
    return res


def prove_fix(project_root: str | Path, card: Dict[str, Any], run: Runner = default_runner,
              progress: Callable[[str], None] = lambda _m: None) -> Dict[str, Any]:
    patch = card.get("patch")
    if not patch:
        return {"ok": False, "verdict": "Review needed", "reason": "This card has no automatic fix to test."}
    src = Path(project_root)
    t0 = time.time()
    before_hash = tree_hash(src)
    tmp = Path(tempfile.mkdtemp(prefix="hermes-proof-"))
    try:
        work, home = tmp / "project", tmp / "home"
        home.mkdir()
        progress("Copying your project to a private folder")
        try:
            copy_project(src, work)
        except (OSError, shutil.Error):
            return {"ok": False, "verdict": "Review needed", "reason": "HERMES could not copy the project to test it."}
        facts = card.get("facts") or {}
        plan = plan_commands(work, facts.get("ecosystem", ""), patch.get("file", ""))
        cwd = plan["cwd"]
        before = _phase(plan, cwd, tmp / "venv-before", home, run, progress, "before the fix")
        target = work / patch["file"]
        try:
            target.write_text(apply_patch_text(target.read_text(encoding="utf-8"), patch), encoding="utf-8")
        except (OSError, ValueError) as exc:
            return {"ok": False, "verdict": "Review needed", "reason": f"Could not apply the fix: {exc}"}
        if plan["kind"] == "node" and (cwd / "package-lock.json").exists():
            progress("Updating the lockfile for the new version")
            run(["npm", "install", "--package-lock-only", "--ignore-scripts", "--no-audit", "--no-fund"], cwd, clean_env(home, False), TIMEOUT_S)
            plan = {**plan, "install": ["npm", "ci", "--ignore-scripts", "--no-audit", "--no-fund"]}
        after = _phase(plan, cwd, tmp / "venv-after", home, run, progress, "after the fix")
        word, why = verdict(before, after)
        untouched = tree_hash(src) == before_hash
        bt, at = before.get("tests") or {}, after.get("tests") or {}
        return {
            "ok": True, "verdict": word, "reason": why, "package": patch["package"], "version": patch["version"],
            "file": patch["file"], "seconds": round(time.time() - t0, 1), "original_untouched": untouched,
            "tests_before": {"passed": bt.get("passed"), "failed": bt.get("failed")},
            "tests_after": {"passed": at.get("passed"), "failed": at.get("failed")},
            "newly_failing": sorted(set(at.get("failed_names") or []) - set(bt.get("failed_names") or [])),
            "build_before": "passed" if before.get("build_rc", 0) == 0 else "failed",
            "build_after": "passed" if after.get("build_rc", 0) == 0 else "failed",
            "install_after": "passed" if after.get("install_rc", 0) == 0 else "failed",
            "log_tail": (after.get("test_log") or after.get("build_log") or after.get("install_log") or "")[-3000:],
            "commands": {"install": plan["install"], "build": plan.get("build"), "test": plan.get("test")},
        }
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def report_markdown(card: Dict[str, Any], proof: Dict[str, Any]) -> str:
    """Plain-English proof report used as the fix branch's commit body / pull request description."""
    tb, ta = proof.get("tests_before") or {}, proof.get("tests_after") or {}
    def t(x):
        return "no tests" if x.get("passed") is None else f"{x['passed']} passed, {x.get('failed') or 0} failed"
    lines = [(f"Update {proof['packages'][0]} to a safe version" if len(proof["packages"]) == 1 else f"Move {len(proof['packages'])} packages to safe versions") if proof.get("packages") else f"Update {proof.get('package')} to {proof.get('version')}", "",
             f"Why: {card.get('headline', '')}. {card.get('why_it_matters', '')}", "",
             f"Verdict: {proof.get('verdict')}: {proof.get('reason')}",
             f"Tests: {t(tb)} before, {t(ta)} after", f"Build after the change: {proof.get('build_after')}",
             "Checked by HERMES in a private copy with no API keys and the network turned off for build and tests."]
    if (proof.get("uses") or {}).get("checked"):
        u = proof["uses"]
        lines.append(f"Ways your code uses it that still work: {u['checked'] - len(u.get('lost') or [])} of {u['checked']}")
    if (proof.get("compared") or {}).get("compared"):
        lines.append(f"Recorded calls with the same result as before: {proof['compared']['same']} of {proof['compared']['compared']}")
    if (proof.get("behaviour") or {}).get("kept"):
        lines += ["", f"Tests HERMES wrote ({proof['behaviour']['kept']}). They fail when the package is broken on purpose:"] + [f"- {x}" for x in proof["behaviour"].get("checks") or []]
    if proof.get("edits"):
        lines += ["", "Repairs to your code:"] + [f"- {e['file']}: {e['why']}" for e in proof["edits"]]
    if proof.get("sceptic"):
        lines += ["", "What the Sceptic asked:"] + [f"- {'Holds' if d['held'] else 'Does not hold' if d['serious'] else 'Note'}: {d['text']}" for d in proof["sceptic"]]
    if proof.get("newly_failing"):
        lines += ["", "Tests that now fail:"] + [f"- {n}" for n in proof["newly_failing"]]
    for e in (card.get("evidence") or [])[:4]:
        lines.append(f"Source: {e.get('title', '')} {e.get('url', '')}")
    return "\n".join(lines)
