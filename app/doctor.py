"""``python -m app.doctor``: one-screen health check for HERMES v2.

Prints the status of every data source, every LLM provider (keys are reported as
set/not set, never printed), local tools, the API, n8n and the last agent run.
``--ping`` sends one tiny request to each configured LLM provider (uses quota).
Exit code is 0 when the core path works (PyPI + npm + agents DB writable)."""
from __future__ import annotations

import argparse
import os
import shutil
import sys
import time
from typing import Callable, List, Optional, Tuple

import requests

OK, WARN, FAIL = "ok", "warn", "FAIL"


def _probe(url: str, timeout: float = 6.0, method: str = "GET", **kw) -> Tuple[str, str]:
    t0 = time.perf_counter()
    try:
        r = requests.request(method, url, timeout=timeout, **kw)
        ms = round((time.perf_counter() - t0) * 1000)
        if r.status_code < 400:
            return OK, f"HTTP {r.status_code} in {ms} ms"
        return WARN, f"HTTP {r.status_code}"
    except Exception as exc:
        return FAIL, type(exc).__name__


def check_sources() -> List[Tuple[str, str, str]]:
    gh_headers = {"Authorization": f"Bearer {os.environ['GITHUB_TOKEN']}"} if os.environ.get("GITHUB_TOKEN") else {}
    rows = [
        ("PyPI advisories", *_probe("https://pypi.org/pypi/requests/2.31.0/json")),
        ("npm registry", *_probe("https://registry.npmjs.org/left-pad")),
        ("OSV (Maven/npm details)", *_probe("https://api.osv.dev/v1/vulns/GHSA-9wx4-h78v-vm56")),
        ("Maven Central", *_probe("https://repo1.maven.org/maven2/org/springframework/boot/spring-boot-dependencies/maven-metadata.xml")),
        ("OpenSSF Scorecard", *_probe("https://api.securityscorecards.dev/projects/github.com/psf/requests")),
        ("deps.dev", *_probe("https://api.deps.dev/v3/systems/pypi/packages/requests")),
        ("FIRST EPSS (exploit forecast)", *_probe("https://api.first.org/data/v1/epss?cve=CVE-2021-44228")),
        ("CISA KEV (exploited list)", *_probe("https://www.cisa.gov/sites/default/files/feeds/known_exploited_vulnerabilities.json", timeout=10, method="HEAD")),
    ]
    st, detail = _probe("https://api.github.com/rate_limit", headers=gh_headers)
    if st == OK:
        try:
            rem = requests.get("https://api.github.com/rate_limit", headers=gh_headers, timeout=6).json()["resources"]["core"]
            detail = f"{rem['remaining']} of {rem['limit']} requests left" + ("" if gh_headers else " (set GITHUB_TOKEN for 5000/h)")
            if rem["remaining"] < 20:
                st = WARN
        except Exception:
            pass
    rows.append(("GitHub API (releases, search)", st, detail))
    return rows


def check_providers(ping: bool) -> List[Tuple[str, str, str]]:
    from app.llm.client import PROVIDERS, LLMClient, load_llm_env

    loaded = load_llm_env()
    rows = []
    client = LLMClient()
    for name, cfg in PROVIDERS.items():
        if name == "ollama":
            st, detail = _probe("http://127.0.0.1:11434/api/tags", timeout=2)
            rows.append(("LLM ollama (local)", OK if st == OK else WARN, detail if st == OK else "not running (optional)"))
            continue
        has = bool((os.environ.get(cfg["key"]) or "").strip())
        if not has:
            rows.append((f"LLM {name}", WARN, f"{cfg['key']} not set (optional)"))
            continue
        if not ping:
            rows.append((f"LLM {name}", OK, f"{cfg['key']} set; run with --ping to test"))
            continue
        model_var = f"HERMES_{name.upper()}_MODEL"
        prov_env = {cfg["key"]: os.environ[cfg["key"]]}
        if os.environ.get(model_var):
            prov_env[model_var] = os.environ[model_var]
        c = LLMClient(env=prov_env)
        try:
            text, meta = c._call(name, "Reply with JSON.", '{"ok": true}')
            used_model = meta.get("model") or os.environ.get(model_var) or cfg.get("model", "")
            rows.append((f"LLM {name}", OK if text else FAIL, f"HTTP {meta.get('status')} model {used_model}".strip()))
        except Exception as exc:
            rows.append((f"LLM {name}", FAIL, type(exc).__name__))
    any_llm = client.available()
    rows.append(("LLM mode", OK, "free-tier wording on" if any_llm else "deterministic (no keys): everything still works"))
    if loaded:
        rows.append(("config/llm.env", OK, f"{len(loaded)} variable(s) loaded"))
    return rows


def check_local() -> List[Tuple[str, str, str]]:
    rows = []
    rows.append(("Python", OK if sys.version_info >= (3, 10) else FAIL, sys.version.split()[0]))
    npm = shutil.which("npm") or shutil.which("npm.cmd")
    rows.append(("npm (for npm audit)", OK if npm else WARN, npm or "not found: JS advisories will be unchecked"))
    git = shutil.which("git")
    rows.append(("git (for Approve fix)", OK if git else WARN, git or "not found"))
    try:
        import importlib.metadata as md

        tv = md.version("torch")
        rows.append(("torch build", OK if "+cu" in tv or "cpu" not in tv else WARN, f"{tv} (HERMES never reinstalls torch)"))
    except Exception:
        rows.append(("torch build", OK, "not installed (not required by v2)"))
    return rows


def check_runtime() -> List[Tuple[str, str, str]]:
    from app.storage.db import resolve_db_path

    rows = []
    base = os.path.dirname(os.path.abspath(resolve_db_path(None)))
    try:
        from app.agents.store import AgentStore

        s = AgentStore(os.path.join(base, "agents.db"))
        runs = [r for r in s.recent_runs(30) if r["id"].startswith("batch:")]
        if runs:
            r = runs[0]
            rows.append(("Last agent run", OK if r["status"] == "completed" else WARN, f"{r['status']} at {r.get('finished_at') or r['started_at']}"))
        else:
            rows.append(("Last agent run", WARN, "never: press Sync in the UI or run python -m app.agents.daily"))
        used = s.llm_calls_today()
        rows.append(("LLM usage today", OK, f"{used['calls']} calls, {used['tokens']} tokens"))
        s.close()
    except Exception as exc:
        rows.append(("agents.db", FAIL, f"{type(exc).__name__}: {exc}"))
    st, d = _probe("http://127.0.0.1:8765/health", timeout=2)
    rows.append(("HERMES API", OK if st == OK else WARN, d if st == OK else "not running (start.bat starts it)"))
    if st == OK:
        try:
            import requests as _rq

            from app.api.v2_routes import CODE_VERSION as local
            running = (_rq.get("http://127.0.0.1:8765/v2/version", timeout=3).json() or {}).get("version", "unknown")
            same = running == local
            rows.append(("Running API code", OK if same else FAIL,
                         f"{running} (matches your files)" if same else
                         f"running {running} but your files are {local}: an OLD server is still answering. Run stop.bat, then start.bat"))
        except Exception:
            rows.append(("Running API code", WARN, "could not read the version (server older than this check: restart it)"))
    rows.append(telegram_row())
    hook = os.environ.get("HERMES_N8N_EVENTS_WEBHOOK") or ""
    if hook:
        rows.append(("n8n (optional)", *_probe(hook.rsplit("/webhook", 1)[0] + "/healthz", timeout=2)))
    else:
        st, d = _probe("http://127.0.0.1:5678/healthz", timeout=2)
        rows.append(("n8n", OK if st == OK else WARN, (d + "; start.bat connects it") if st == OK else "not running (optional)"))
    return rows


def telegram_row() -> Tuple[str, str, str]:
    """Asks Telegram who the bot is. Only words come back: the address holds the token, so it is never printed."""
    token = (os.environ.get("TELEGRAM_BOT_TOKEN") or "").strip()
    if not token:
        return ("Telegram bot", WARN, "not set up: put TELEGRAM_BOT_TOKEN in config/llm.env (optional)")
    try:
        import requests as _rq

        r = _rq.get(f"https://api.telegram.org/bot{token}/getMe", timeout=8)
    except Exception as exc:
        return ("Telegram bot", FAIL, f"Telegram could not be reached ({type(exc).__name__})")
    if r.status_code != 200:
        return ("Telegram bot", FAIL, "Telegram refused the token: copy it again from BotFather")
    if not (os.environ.get("TELEGRAM_CHAT_ID") or "").strip():
        return ("Telegram bot", WARN, "the token works. Send /start to your bot and put the number it answers in TELEGRAM_CHAT_ID")
    return ("Telegram bot", OK, "the token works and your chat is set")


def main(argv: Optional[List[str]] = None) -> int:
    ap = argparse.ArgumentParser(description="HERMES doctor")
    ap.add_argument("--ping", action="store_true", help="send one tiny request to each configured LLM provider")
    args = ap.parse_args(argv)
    sections: List[Tuple[str, Callable[[], List[Tuple[str, str, str]]]]] = [
        ("Local tools", check_local), ("Data sources", check_sources),
        ("LLM providers", lambda: check_providers(args.ping)), ("Runtime", check_runtime),
    ]
    core_ok = True
    for title, fn in sections:
        print(f"\n{title}")
        for name, st, detail in fn():
            mark = {"ok": "  [ok]  ", "warn": "  [warn]", "FAIL": "  [FAIL]"}[st]
            print(f"{mark} {name:<32} {detail}")
            if name in ("PyPI advisories", "npm registry", "agents.db", "Python") and st == FAIL:
                core_ok = False
    print("\nCore path:", "ready" if core_ok else "BROKEN (see FAIL lines)")
    return 0 if core_ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
