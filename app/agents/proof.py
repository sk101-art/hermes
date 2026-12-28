"""The Proof agent: takes one risky package and works until the fix is proved, or says why it cannot be.

plan -> try it in a private copy -> prove -> learn why it failed -> plan again (at most three tries)

An AI may write tests and propose small repairs. It never decides: the verdict comes from the rules in ``judge``,
fed only by things that really ran. Without any AI key the agent still installs, builds, runs your tests, checks every
use of the package against the real new version, and compares what your code got back before and after."""
from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import sys
import tempfile
import time
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional

from app.agents import behaviour, usecheck, witness
from app.agents.approve import apply_patch_text
from app.agents.guardian.reach import _pkg_modules
from app.agents.prover import TIMEOUT_S, Runner, _phase, clean_env, copy_project, default_runner, parse_tests, plan_commands, tree_hash

MAX_TRIES = 3
KEEP_ENVS = 10


class Steps:
    """What the agent did, as it happens. Each step is shown to the user, so it holds results, never plans or promises."""

    def __init__(self, on_change: Callable[[List[Dict[str, Any]]], None] = lambda _s: None):
        self.items: List[Dict[str, Any]] = []
        self.on_change = on_change

    def start(self, title: str, part: str = "try") -> Dict[str, Any]:
        s = {"title": title, "part": part, "state": "now", "lines": [], "t0": time.time(), "seconds": None}
        self.items.append(s)
        self.push()
        return s

    def say(self, s: Dict[str, Any], line: str) -> None:
        s["lines"].append(line)
        self.push()

    def end(self, s: Dict[str, Any], state: str = "ok", line: str = "") -> None:
        if line:
            s["lines"].append(line)
        s["state"], s["seconds"] = state, round(time.time() - s["t0"], 1)
        self.push()

    def push(self) -> None:
        self.on_change([{k: v for k, v in s.items() if k != "t0"} for s in self.items])


def _shared() -> Path:
    p = Path(os.environ.get("HERMES_PROOF_CACHE") or Path(tempfile.gettempdir()) / "hermes-shared")
    (p / "envs").mkdir(parents=True, exist_ok=True)
    return p


def _env_dir(shared: Path, plan: Dict[str, Any], cwd: Path, tmp: Path, label: str) -> Path:
    """One environment per exact package list. A project that installs itself always gets a fresh one."""
    if plan["kind"] != "python" or any("-e" in c for c in plan["install"]) or not plan["install"]:
        return tmp / f"env-{label}"
    text = "\n".join(p.name + "\n" + p.read_text(encoding="utf-8", errors="ignore") for p in sorted(cwd.glob("requirements*.txt")))
    key = hashlib.sha256(f"{sys.version}|{plan.get('needs_pytest')}|{text}".encode()).hexdigest()[:20]
    envs = shared / "envs"
    old = sorted((d for d in envs.iterdir() if d.is_dir()), key=lambda d: d.stat().st_mtime)
    for d in old[:-KEEP_ENVS]:
        shutil.rmtree(d, ignore_errors=True)
    d = envs / key
    if d.exists() and not (d / ".hermes-ready").exists():
        shutil.rmtree(d, ignore_errors=True)  # an earlier install was cut off
    if d.exists():
        os.utime(d)
    return d


class Side:
    """One version of the project in its own private copy: installed, built, tested and watched."""

    def __init__(self, a: "Agent", label: str):
        self.a, self.label = a, label
        self.dir = a.tmp / label
        copy_project(a.src, self.dir)
        self.plan = plan_commands(self.dir, a.eco, a.patch["file"])
        self.cwd: Path = self.plan["cwd"]
        if self.plan["kind"] == "python" and a.client is not None and a.client.available():
            self.plan["needs_pytest"] = True  # the tests HERMES writes need it, even when the project has none
        self.env = a.tmp / f"env-{label}"
        self.res: Dict[str, Any] = {}
        self.seen: Optional[Dict[str, Any]] = None

    @property
    def python(self) -> str:
        return str(self.env / self.plan.get("venv_py", "bin/python"))

    def record_env(self, tag: str) -> Dict[str, str]:
        out = self.a.tmp / f"rec-{self.label}-{tag}"
        shutil.rmtree(out, ignore_errors=True)
        self.out = out
        return (witness.python_env(self.a.tmp / "recorder", out, _pkg_modules(self.a.package), self.dir) if self.plan["kind"] == "python"
                else witness.node_env(out))

    def read(self) -> Optional[Dict[str, Any]]:
        return witness.read_python(self.out) if self.plan["kind"] == "python" else witness.read_node(self.out, self.a.group or [self.a.package])

    def go(self, say: Callable[[str], None]) -> Dict[str, Any]:
        self.env = _env_dir(self.a.shared, self.plan, self.cwd, self.a.tmp, self.label)
        self.res = _phase(self.plan, self.cwd, self.env, self.a.home, self.a.run, say, self.label, test_env=self.record_env("t"), shared=self.a.shared)
        self.seen = self.read() if self.res.get("test_cmd") else None
        return self.res

    def test_again(self) -> Optional[Dict[str, Any]]:
        cmd = [c.replace("{venv}", str(self.env)) for c in self.plan["test"]]
        self.a.run(cmd, self.cwd, {**clean_env(self.a.home, True), **self.record_env("again")}, TIMEOUT_S)
        return self.read()

    def probe(self, found: List[Dict[str, Any]]) -> Dict[str, str]:
        if not found:
            return {}
        script, data = usecheck.probe_files(self.a.tmp / "probe", self.plan["kind"], found)
        rc, out = self.a.run([self.python if self.plan["kind"] == "python" else "node", str(script), str(data)], self.cwd, clean_env(self.a.home, True), 120)
        return usecheck.read_probe(out)

    def installed(self) -> str:
        """The version that is really there, asked of the environment itself."""
        if self.plan["kind"] == "python":
            rc, out = self.a.run([self.python, "-c", f"import importlib.metadata as m; print('V='+m.version({self.a.package!r}))"], self.cwd, clean_env(self.a.home, True), 60)
            m = re.search(r"^V=(\S+)", out or "", re.M)
            return m.group(1) if m else ""
        p = self.pkg_dir() / "package.json"
        try:
            return str(json.loads(p.read_text(encoding="utf-8")).get("version", ""))
        except (OSError, ValueError):
            return ""

    def pkg_dir(self) -> Path:
        """Where the package was installed: next to the project, or at the top of a workspace."""
        cur = self.cwd
        while True:
            if (cur / "node_modules" / self.a.package).exists():
                return cur / "node_modules" / self.a.package
            if cur == self.dir or cur.parent == cur:
                return self.cwd / "node_modules" / self.a.package
            cur = cur.parent

    def defines(self, names: List[str]) -> bool:
        """Is every one of these functions really written in the installed package?"""
        if self.plan["kind"] == "python":
            roots = [p for m in _pkg_modules(self.a.package) for sp in [*self.env.glob("lib/python*/site-packages"), *self.env.glob("Lib/site-packages")] for p in (sp / m, sp / f"{m}.py") if p.exists()]
            rx, ext = r"\bdef\s+{}\b", ("*.py",)
        else:
            roots = [p for p in [self.pkg_dir()] if p.exists()]
            rx, ext = r"\bfunction\s*\*?\s+{0}\b|(?<![\w$]){0}\s*[=:]\s*(?:async\s*)?(?:function|\(|[\w$]+\s*=>)|(?<![\w$.]){0}\s*\([^)]*\)\s*\{{", ("*.js", "*.cjs", "*.mjs")
        left = {n: re.compile(rx.format(re.escape(n))) for n in names}
        for r in roots:
            for f in ([r] if r.is_file() else [f for e in ext for f in r.rglob(e)]):
                txt = f.read_text(encoding="utf-8", errors="ignore")
                left = {n: x for n, x in left.items() if not x.search(txt)}
                if not left:
                    return True
        return False

    def copies(self) -> List[str]:
        """Every other copy of the package hidden inside node_modules, as 'version (path)'."""
        if self.plan["kind"] == "python":
            return []
        out = []
        base = self.cwd / "node_modules"
        for p in base.glob(f"**/node_modules/{self.a.package}/package.json"):
            try:
                out.append(f"{json.loads(p.read_text(encoding='utf-8')).get('version')} ({p.parent.relative_to(base).as_posix()})")
            except (OSError, ValueError):
                continue
        return out[:20]


def _all(n: int) -> str:
    return f"all {n} of your tests" if n > 2 else "both of your tests" if n == 2 else "your one test"


def _first_error(side: Dict[str, Any]) -> str:
    m = re.search(r"^E\s+((?:\w+\.)*\w*(?:Error|Exception)\b[^\n]{0,120})", side.get("test_log") or "", re.M)
    return f" ({m.group(1).strip()})" if m else ""


def _test_error(side: Dict[str, Any]) -> str:
    log = re.sub(r"\x1b\[[0-9;]*m", "", side.get("test_log") or "")
    m = re.search(r"^\W*((?:\w+\.)*\w*(?:Error|Exception)\b:?[^\n]{4,140})", log, re.M)
    return f" ({m.group(1).strip()})" if m else ""


def _build_error(side: Dict[str, Any]) -> str:
    log = re.sub(r"\x1b\[[0-9;]*m", "", side.get("build_log") or "")
    m = re.search(r"^\W*((?:Module not found|Cannot find module|Can't resolve|[\w.]*Error)\b:?[^\n]{4,140})", log, re.M)
    return f" ({m.group(1).strip()})" if m else ""


def judge(ev: Dict[str, Any]) -> Dict[str, str]:
    """The only place a verdict is made. Rules over what really ran; ``kind`` tells the agent what to try next."""
    old, new = ev["old"], ev["new"]
    pk = ev["package"]

    def out(word: str, kind: str, why: str) -> Dict[str, str]:
        return {"verdict": word, "kind": kind, "reason": why}
    if new.get("install_rc", 0) != 0:
        if old.get("install_rc", 0) != 0:
            return out("Review needed", "env", "The project could not be installed in a clean copy even before the update, so nothing could be tested.")
        return out("Review needed", "version", "The new version could not be installed together with your other packages.")
    if new.get("timed_out") or old.get("timed_out"):
        return out("Review needed", "env", f"The tests took longer than {TIMEOUT_S // 60} minutes, so HERMES stopped them.")
    if old.get("install_rc", 0) != 0:
        return out("Review needed", "env", "The current version could not be installed in a clean copy, so there is nothing to compare with.")
    # For Python the "build" only checks that every file can be read. Files that already failed (templates, samples) say nothing new.
    noise = ev.get("python") and old.get("build_rc", 0) != 0 and new.get("build_rc", 0) != 0
    if new.get("build_rc", 0) != 0 and not noise:
        if old.get("build_rc", 0) != 0:
            return out("Review needed", "env", f"The project did not build before the update either{_build_error(old)}, so the fix could not be judged.")
        return out("Breaks tests", "break", "The project no longer builds after the update.")
    lost = (ev.get("uses") or {}).get("lost") or []
    if lost:
        x = lost[0]
        return out("Breaks tests", "break", f"Your code uses {x['use']} ({x['where']}), and the new version changed it: {x['why']}.")
    bt, at = old.get("tests") or {}, new.get("tests") or {}
    newly = sorted(set(at.get("failed_names") or []) - set(bt.get("failed_names") or []))
    worse = (at.get("failed") or 0) > (bt.get("failed") or 0) or (bt.get("passed") is not None and (at.get("passed") or 0) < bt["passed"])
    if bt.get("passed") is not None and (newly or worse):
        n = len(newly) or max(1, (at.get("failed") or 0) - (bt.get("failed") or 0))
        return out("Breaks tests", "break", f"{n} of your tests passed before and fail{'s' if n == 1 else ''} after the update.")
    beh = ev.get("behaviour") or {}
    bad = beh.get("changed") or []
    if bad:
        return out("Review needed", "change", f"{len(bad)} behaviour test{'s' if len(bad) != 1 else ''} got a different answer on the new version: {bad[0]}.")
    diff = (ev.get("compared") or {}).get("changed") or []
    if diff:
        d = diff[0]
        return out("Review needed", "change", f"Your tests pass, but {d['function']} now gives {d['where'].split(':')[0]} a different result than before.")
    kept = beh.get("kept") or 0
    passed = at.get("passed") or 0
    if ev.get("installed") and not ev.get("group") and ev.get("installed") == ev.get("before_version"):
        return out("Review needed", "same", f"A new install of your project already gets {pk} {ev['installed']}, so there was no older version to compare with. The fix only stops older ones from being used.")
    if (bt.get("failed") or 0) and not kept:
        return out("Review needed", "evidence", f"{'All' if not bt.get('passed') else 'Some'} of your tests were already failing before the update{_first_error(old)}. None got worse, but that is not enough to call it safe.")
    touched = ev.get("touched")
    if passed and touched is not False:
        extra = f", {ev['compared']['compared']} recorded call{'s' if ev['compared']['compared'] != 1 else ''} gave the same result" if (ev.get("compared") or {}).get("compared") else ""
        extra += f", {kept} behaviour test{'s' if kept != 1 else ''} agree{'s' if kept == 1 else ''}" if kept else ""
        return out("Safe to merge", "ok", f"Installs{'' if noise else ', builds'} and passes {_all(passed)}, the same as before{extra}.")
    if kept:
        why = "Your own tests never run this package" if passed else "The project has no tests of its own"
        return out("Safe to merge", "ok", f"{why}, so HERMES wrote " + (f"{kept} tests. They pass on both versions, and fail when {pk} is broken on purpose." if kept != 1 else f"one test. It passes on both versions, and fails when {pk} is broken on purpose."))
    if passed:
        return out("Review needed", "evidence", f"Your tests pass, but none of them runs {pk}, so they prove nothing about this update.")
    n = (ev.get("uses") or {}).get("checked") or 0
    have = f"It installs{' and builds' if new.get('build_log') is not None else ''}" + (f", and {'all ' + str(n) + ' ways' if n > 2 else 'both ways' if n == 2 else 'the one way'} your code uses {pk} still exist{'' if n > 1 else 's'}" if n else "")
    if bt.get("passed") is None and old.get("test_cmd"):
        return out("Review needed", "evidence", f"{have}. Your own tests could not run in the private copy{_test_error(old)}, often because they need a database or a key. Run them where those exist, such as a pull request.")
    return out("Review needed", "evidence", f"{have}. There are no tests, so HERMES cannot say more without writing some" + (f", and {ev['ai_note']}." if ev.get("ai_note") else " (that needs an AI key)."))


class Agent:
    def __init__(self, root: str | Path, card: Dict[str, Any], run: Runner = default_runner, client: Any = None, steps: Optional[Steps] = None,
                 lessons: Optional[List[Dict[str, Any]]] = None, versions: Optional[List[str]] = None, notes: str = ""):
        self.src, self.card, self.run, self.client = Path(root), card, run, client
        self.steps = steps or Steps()
        self.patch = dict(card.get("patch") or {})
        self.package = self.patch.get("package", "")
        self.group: List[str] = list(self.patch.get("packages") or []) if self.patch.get("type") == "npm-audit-fix" else []
        self.eco = (card.get("facts") or {}).get("ecosystem", "")
        self.lessons, self.versions, self.notes = lessons or [], versions or [], notes
        self.shared = _shared()
        self.ai_note = ""  # why no test was written, when an AI was there

    def _pin(self, side: Side) -> str:
        """Put the version you really have in the "before" copy. A loose line like ``x>=1.0`` would install the newest
        one on both sides, and then the new version is only compared with itself."""
        have = str(((self.card.get("items") or [{}])[0] or {}).get("version") or "")
        if side.plan["kind"] != "python" or self.group or not re.fullmatch(r"\d+(\.\w+)*", have):
            return ""
        f = side.dir / self.patch["file"]
        try:
            was = f.read_text(encoding="utf-8")
            new = apply_patch_text(was, {**self.patch, "version": have}).replace(f">={have}", f"=={have}")
        except (OSError, ValueError):
            return ""
        f.write_text(new, encoding="utf-8")
        return have

    # -- plan
    def candidates(self) -> List[str]:
        """Versions worth trying: the smallest safe one first, then the newest of the same major. Past failures go last."""
        first = str(self.patch["version"])
        if self.group:
            return [first]

        def key(v: str) -> tuple:
            return tuple(int(x) for x in re.findall(r"\d+", v)[:4])
        same = sorted((v for v in self.versions if re.fullmatch(r"\d+(\.\d+)*", v) and key(v)[:1] == key(first)[:1] and key(v) > key(first)), key=key)
        out = [first, *([same[-1]] if same else [])]
        failed = {x["to"] for x in self.lessons if x.get("result") in ("Breaks tests", "undone") and x.get("same_code")}
        return [v for v in out if v not in failed] + [v for v in out if v in failed]

    def work(self) -> Dict[str, Any]:
        t0, before = time.time(), tree_hash(self.src)
        self.tmp = Path(tempfile.mkdtemp(prefix="hermes-proof-"))
        self.home = self.tmp / "home"
        self.home.mkdir()
        try:
            out = self._work()
        except (OSError, shutil.Error) as exc:
            out = {"ok": False, "verdict": "Review needed", "reason": f"HERMES could not finish the test: {type(exc).__name__}."}
        finally:
            shutil.rmtree(self.tmp, ignore_errors=True)
        out.update(seconds=round(time.time() - t0, 1), original_untouched=tree_hash(self.src) == before, steps=[{k: v for k, v in s.items() if k != "t0"} for s in self.steps.items])
        return out

    def _work(self) -> Dict[str, Any]:
        st = self.steps
        s = st.start("Made a plan", "plan")
        cands = self.candidates()
        for x in self.lessons[:3]:
            st.say(s, x["text"])
        st.end(s, "ok", (f"Let npm move {self.group[0]} to a safe version, then compare." if len(self.group) == 1 else f"Let npm move {len(self.group)} packages to safe versions, then compare.") if self.group else f"Start with {self.package} {cands[0]}" + (f", then {cands[1]} if that fails." if len(cands) > 1 else "."))

        s = st.start("Ran your project as it is now", "try")
        old = Side(self, "before")
        have = self._pin(old)
        old.go(lambda m: st.say(s, m))
        if have and old.res.get("install_rc", 0) != 0:
            st.say(s, f"{self.package} {have} cannot be installed here any more, so a normal new install is used instead.")
            shutil.rmtree(self.tmp / "before", ignore_errors=True)
            old = Side(self, "before")
            old.go(lambda m: st.say(s, m))
        t = (old.res.get("tests") or {})
        now_v = old.installed()
        st.end(s, "ok" if old.res.get("install_rc", 0) == 0 else "bad", self._summary(old))
        found = [u for p in (self.group or [self.package])[:12] for u in usecheck.uses(old.dir, old.plan["kind"], p)]
        old_uses = old.probe(found) if old.res.get("install_rc", 0) == 0 else {}
        beh = self._write_tests(old, found, now_v, cands[0]) if old.res.get("install_rc", 0) == 0 else {}

        tries: List[Dict[str, Any]] = []
        failed_repairs: List[str] = []
        best: Optional[Dict[str, Any]] = None
        plan: List[Dict[str, Any]] = [{"version": v, "repair": False} for v in cands]
        while plan and len(tries) < MAX_TRIES:
            step = plan.pop(0)
            ev = self._try(len(tries) + 1, step, old, found, old_uses, beh, tries, failed_repairs)
            tries.append({"version": step["version"], "repaired": bool(ev.get("edits")), "verdict": ev["verdict"], "reason": ev["reason"]})
            if best is None or self._rank(ev) < self._rank(best):
                best = ev
            if ev["kind"] in ("ok", "env", "evidence", "same"):
                break
            if ev["kind"] in ("break", "change") and self.client is not None and self.client.available() and len(failed_repairs) < 2:
                plan.insert(0, {"version": step["version"], "repair": True, "error": ev.get("error", ""), "lost": (ev.get("uses") or {}).get("lost") or []})
        assert best is not None
        at = best["new"].get("tests") or {}
        from app.agents.sceptic import challenge_proof

        s = st.start("The Sceptic tried to prove this wrong", "sceptic")
        doubts = challenge_proof({**best, "group": self.group, "installed": best.get("installed", ""), "before_version": now_v, "tries": tries}, self.patch.get("version", ""))
        for d in doubts:
            st.say(s, f"{'Holds' if d['held'] else 'Does not hold' if d['serious'] else 'Note'}: {d['text']}")
        broken = [d for d in doubts if not d["held"] and d["serious"]]
        if broken and best["verdict"] == "Safe to merge":
            best.update(verdict="Review needed", kind="sceptic", reason=broken[0]["text"])
        st.end(s, "bad" if broken else "ok" if doubts else "skip", "" if doubts else "Nothing was installed, so there was nothing to challenge.")
        ran = (old.seen or {}).get("ran")
        syms = [str(x).split(".")[-1] for x in (self.card.get("facts") or {}).get("vulnerable_symbols") or []]
        real = bool(syms) and not self.group and old.defines(syms)  # a name that is not in the package proves nothing by staying silent
        wit = {"watched": ran is not None and bool(t.get("passed")), "real_names": real, "package_ran": bool(ran), "vulnerable_ran": sorted(set(ran or []) & set(syms)), "looked_for": syms}
        wit["agrees"] = bool(real and wit["watched"] and wit["package_ran"] and syms and not wit["vulnerable_ran"])
        return {
            "ok": True, "verdict": best["verdict"], "reason": best["reason"], "package": self.package, "packages": self.group, "version": best["version"], "tested_files": best.get("tested_files") or [], "file": self.patch["file"],
            "tests_before": {"passed": t.get("passed"), "failed": t.get("failed")}, "tests_after": {"passed": at.get("passed"), "failed": at.get("failed")},
            "newly_failing": sorted(set(at.get("failed_names") or []) - set(t.get("failed_names") or [])),
            "build_before": "passed" if old.res.get("build_rc", 0) == 0 else "failed", "build_after": "passed" if best["new"].get("build_rc", 0) == 0 else "failed",
            "install_after": "passed" if best["new"].get("install_rc", 0) == 0 else "failed", "log_tail": best.get("error", "")[-3000:],
            "commands": {"install": old.plan["install"], "build": old.plan.get("build"), "test": old.plan.get("test")},
            "uses": best.get("uses"), "behaviour": {k: v for k, v in (best.get("behaviour") or {}).items()}, "compared": best.get("compared"),
            "touched": best.get("touched"), "tries": tries, "edits": best.get("edits") or [], "sceptic": doubts, "witness": wit,
            "installed": best.get("installed", ""), "before_version": now_v,
        }

    @staticmethod
    def _rank(ev: Dict[str, Any]) -> int:
        return {"Safe to merge": 0, "Review needed": 1}.get(ev["verdict"], 2)

    def _summary(self, side: Side) -> str:
        r, t = side.res, side.res.get("tests") or {}
        if r.get("install_rc", 0) != 0:
            return "Its packages could not be installed in a clean copy."
        if t.get("passed") == 0 and not t.get("failed"):
            return "Its test command ran, but there is no test in it."
        if t.get("passed") is None:
            return "It has no tests HERMES can run." if not r.get("test_cmd") else "The tests ran, but their results could not be read."
        ran = (side.seen or {}).get("ran")
        return (f"{t['passed']} test{'s' if t['passed'] != 1 else ''} pass{'es' if t['passed'] == 1 else ''}" + (f", {t['failed']} fail" if t.get("failed") else "") +
                ("." if side.seen is None else f". {'They run' if t['passed'] != 1 else 'It runs'} {len(ran)} functions of {self.package}." if ran else f". None of them runs {self.package}."))

    # -- write tests on the old version
    def _write_tests(self, old: Side, found: List[Dict[str, Any]], v0: str, v1: str) -> Dict[str, Any]:
        if not found:
            self.ai_note = f"your code never uses {self.package} directly, so there is nothing of yours to test"
            return {}
        if self.client is None or not self.client.available():
            return {}
        s = self.steps.start("Wrote behaviour tests for your use of it", "try")
        kind = old.plan["kind"]
        snips = behaviour.snippets(old.dir, [u["site"] for u in sorted(found, key=lambda u: not u.get("call"))])
        name = "test_hermes_behaviour.py" if kind == "python" else "hermes_behaviour.test.mjs"
        env = clean_env(self.home, True)
        notes = self.notes
        for attempt in range(2):
            d = behaviour.draft_tests(self.client, kind, self.package, v0, v1, snips, notes)
            if d is None:
                self.ai_note = getattr(self.client, "last_error", "") or "the AI gave no usable answer"
                self.steps.end(s, "skip", f"No test was written: {self.ai_note}.")
                return {}
            bad = behaviour.screen(kind, d.code, self.package, old.cwd)
            if bad:
                self.steps.say(s, f"Threw away a draft before running it: it {bad[0]}.")
                notes = f"{self.notes}\nYour last draft was refused because it {'; '.join(bad)}."
                continue
            (old.cwd / name).write_text(d.code, encoding="utf-8")
            cmd = [old.python, "-m", "pytest", "-q", "-p", "no:cacheprovider", "-rA", "--tb=short", name] if kind == "python" else ["node", "--test", "--test-reporter=tap", name]
            rc, out = self.run(cmd, old.cwd, env, 180)
            res = behaviour.results(kind, out)
            good = [n for n, ok in res.items() if ok]
            if not good:
                self.steps.say(s, "A draft did not pass on the version you have now, so it was thrown away.")
                notes = f"{self.notes}\nYour last draft failed on version {v0}:\n{out[-1500:]}"
                continue
            # break the package on purpose: a test that still passes proves nothing
            if kind == "python":
                bf = self.tmp / "break.py"
                bf.write_text(behaviour.PY_BREAK, encoding="utf-8")
                paths = sorted({u["path"] for u in found if "." in u["path"]})
                _rc, bout = self.run([old.python, str(bf), json.dumps(paths), name], old.cwd, {**env, "PYTHONPATH": str(old.cwd)}, 180)
            else:
                pkg_dir = old.pkg_dir()
                aside = next(p for p in pkg_dir.parents if p.name == "node_modules") / ("hermes-real-" + re.sub(r"[^a-z0-9]+", "-", self.package.lower()))
                shutil.move(str(pkg_dir), str(aside))
                try:
                    behaviour.js_stub(pkg_dir, aside, self.package, found, d.code)
                    _rc, bout = self.run(cmd, old.cwd, env, 180)
                finally:
                    shutil.rmtree(pkg_dir, ignore_errors=True)
                    shutil.move(str(aside), str(pkg_dir))
            broke = behaviour.results(kind, bout)
            kept = [n for n in good if broke.get(n) is False]
            dropped = len(good) - len(kept)
            if dropped:
                self.steps.say(s, f"Dropped {dropped} that still passed when {self.package} was broken on purpose.")
            if kept:
                self.steps.end(s, "ok", f"Kept {len(kept)}: they pass now and fail when {self.package} is broken.")
                return {"file": name, "code": d.code, "names": kept, "kept": len(kept), "checks": d.checks[:6]}
            notes = f"{self.notes}\nYour last tests still passed when {self.package} was broken, so they never really used it. Call it directly."
        self.ai_note = "no draft was good enough to count"
        self.steps.end(s, "skip", "No draft was good enough to count, so none is used.")
        return {}

    def _audit_fix(self, new: Side, s: Dict[str, Any], ev: Dict[str, Any]) -> Optional[Dict[str, Any]]:
        """`npm audit fix` in the copy, lockfile only. Records which flaws are left, so "fixed" is counted and not assumed."""
        env = {**clean_env(self.home, False), "npm_config_cache": str(self.shared / "npm"), "npm_config_audit": "true"}

        def flaws() -> Optional[set]:
            _rc, out = self.run(["npm", "audit", "--json"], new.cwd, env, 180)
            try:
                return set((json.loads(out[out.index("{"):out.rindex("}") + 1]).get("vulnerabilities") or {})) & set(self.group)
            except ValueError:
                return None
        lock = new.cwd / "package-lock.json"
        was = lock.read_bytes()
        self.run(["npm", "audit", "fix", "--package-lock-only", "--ignore-scripts", "--no-fund"], new.cwd, env, TIMEOUT_S)
        left = flaws()
        if left is None or lock.read_bytes() == was:
            self.steps.end(s, "bad", "npm could not move these packages to safe versions by itself.")
            return {**ev, "verdict": "Review needed", "kind": "version", "reason": "npm could not move these packages to safe versions by itself. They need a larger upgrade."}
        ev["left"] = sorted(left)
        self.steps.say(s, (f"{self.group[0]} is {'not ' if left else ''}on a safe version now." if len(self.group) == 1 else f"{len(self.group) - len(left)} of {len(self.group)} packages are now on a safe version."))
        return None

    def _keep_files(self, new: Side) -> List[Dict[str, str]]:
        """Save the tested package lists, so the branch you keep holds exactly what was tested."""
        out = []
        for p in [new.cwd / "package.json", new.cwd / "package-lock.json", *([new.plan["lock"]] if new.plan.get("lock") else [])]:
            if new.plan["kind"] != "node" or not p.exists():
                continue
            rel = p.relative_to(new.dir).as_posix()
            old_p = self.src / rel
            if old_p.exists() and old_p.read_bytes() == p.read_bytes():
                continue
            data = p.read_bytes()
            keep = self.shared / "kept"
            keep.mkdir(exist_ok=True)
            h = hashlib.sha256(data).hexdigest()
            (keep / h).write_bytes(data)
            out.append({"file": rel, "sha": h})
        return out

    # -- one try on the new version
    def _try(self, n: int, step: Dict[str, Any], old: Side, found, old_uses, beh, tries, failed_repairs) -> Dict[str, Any]:
        v = step["version"]
        s = self.steps.start(f"Try {n}: " + ((f"a safe version of {self.group[0]}" if len(self.group) == 1 else f"safe versions for {len(self.group)} packages") if self.group else f"{self.package} {v}") + (" with a small repair to your code" if step["repair"] else ""), "try")
        shutil.rmtree(self.tmp / "after", ignore_errors=True)
        new = Side(self, "after")
        ev: Dict[str, Any] = {"package": self.package, "version": v, "python": old.plan["kind"] == "python", "before_version": old.installed(), "ai_note": self.ai_note, "group": self.group, "old": old.res, "new": new.res}
        try:
            f = new.dir / self.patch["file"]
            if self.group:
                raise LookupError
            f.write_text(apply_patch_text(f.read_text(encoding="utf-8"), {**self.patch, "version": v}), encoding="utf-8")
        except LookupError:
            done = self._audit_fix(new, s, ev)
            if done:
                return done
        except (OSError, ValueError) as exc:
            self.steps.end(s, "bad", "The package list could not be changed.")
            return {**ev, "verdict": "Review needed", "kind": "env", "reason": f"Could not apply the fix: {exc}"}
        if step["repair"]:
            snips = behaviour.snippets(new.dir, [x["where"] for x in step["lost"]] + [u["site"] for u in found])
            rep = behaviour.draft_repair(self.client, self.package, old.installed(), v, step["error"], step["lost"], snips, self.notes, failed_repairs)
            try:
                if rep is None:
                    raise ValueError("the AI gave no usable answer")
                ev["edits"] = behaviour.apply_edits(new.dir, rep, self.package)
                for e in ev["edits"]:
                    self.steps.say(s, f"Changed {e['file']}: {e['why']}")
            except ValueError as exc:
                failed_repairs.append(str(exc))
                self.steps.end(s, "bad", f"The proposed repair was refused: {exc}.")
                return {**ev, "verdict": "Breaks tests", "kind": "break", "reason": tries[-1]["reason"], "error": step["error"], "uses": {"lost": step["lost"], "checked": 0}}
        if not self.group and new.plan["kind"] == "node" and (new.cwd / "package-lock.json").exists():
            self.steps.say(s, "Updating the lockfile")
            self.run(["npm", "install", "--package-lock-only", "--ignore-scripts", "--no-audit", "--no-fund"], new.cwd,
                     {**clean_env(self.home, False), "npm_config_cache": str(self.shared / "npm")}, TIMEOUT_S)
        new.go(lambda m: self.steps.say(s, m))
        bt, at = old.res.get("tests") or {}, new.res.get("tests") or {}
        if bt.get("passed") and at.get("passed") is not None and (at["passed"] < bt["passed"] or (at.get("failed") or 0) > (bt.get("failed") or 0)):
            self.steps.say(s, "Something failed. Running the tests once more, to rule out a test that fails at random.")
            cmd = [c.replace("{venv}", str(new.env)) for c in new.plan["test"]]
            _rc, out = self.run(cmd, new.cwd, {**clean_env(self.home, True), **new.record_env("t2")}, TIMEOUT_S)
            t2 = parse_tests(out)
            if (t2.get("passed") or 0) >= bt["passed"] and (t2.get("failed") or 0) <= (bt.get("failed") or 0):
                new.res.update(tests=t2, test_log=out[-4000:])
                new.seen = new.read()
                self.steps.say(s, "The second run is as good as before the update, so that failure was random.")
        ev["tested_files"] = self._keep_files(new)
        ev.update(new=new.res, installed=new.installed(), copies=new.copies())
        ev["error"] = new.res.get("test_log") or new.res.get("build_log") or new.res.get("install_log") or ""
        if new.res.get("install_rc", 0) == 0:
            now_uses = new.probe(usecheck.uses(new.dir, new.plan["kind"], self.package) if step["repair"] else found)
            ev["uses"] = usecheck.compare(found, old_uses, now_uses)
            if step["repair"]:  # the repaired code must itself fit the new version
                ev["uses"]["lost"] = [{"use": k, "where": "", "why": w} for k, w in now_uses.items() if w != "ok" and old_uses.get(k, "") == ""] or \
                                     [x for x in ev["uses"]["lost"] if x["use"] in {k.split("(")[0].replace("#", " ") for k in now_uses}]
        ev["touched"] = None if old.seen is None else bool(old.seen.get("ran"))
        vs = (ev["before_version"], ev.get("installed") or "")
        diff = witness.differences(old.seen, new.seen, versions=vs)
        if diff["changed"] and old.res.get("test_cmd"):
            self.steps.say(s, "Some results differ. Running the old version again to rule out time and randomness.")
            diff = witness.differences(old.seen, new.seen, old.test_again(), versions=vs)
        ev["compared"] = diff
        if beh and new.res.get("install_rc", 0) == 0:
            (new.cwd / beh["file"]).write_text(beh["code"], encoding="utf-8")
            kind = new.plan["kind"]
            cmd = [new.python, "-m", "pytest", "-q", "-p", "no:cacheprovider", "-rA", "--tb=short", beh["file"]] if kind == "python" else ["node", "--test", "--test-reporter=tap", beh["file"]]
            _rc, out = self.run(cmd, new.cwd, clean_env(self.home, True), 180)
            res = behaviour.results(kind, out)
            changed = [x for x in beh["names"] if res.get(x) is not True]
            ev["behaviour"] = {**{k: beh[k] for k in ("kept", "checks", "code", "file")}, "changed": changed}
            if changed:
                ev["error"] = out
        got = judge(ev)
        ev.update(got)
        if step["repair"] and got["kind"] in ("break", "change"):
            failed_repairs.append(got["reason"])
        u = ev.get("uses") or {}
        if u.get("checked"):
            self.steps.say(s, f"{u['checked'] - len(u['lost'])} of {u['checked']} way{'s' if u['checked'] != 1 else ''} your code uses it still work{'' if u['checked'] != 1 else 's'}.")
        if diff.get("compared"):
            self.steps.say(s, f"{diff['same']} of {diff['compared']} recorded calls gave the same result as before.")
        self.steps.end(s, "ok" if got["kind"] == "ok" else "bad" if got["kind"] in ("break", "version") else "warn", f"{'Breaks your code' if got['verdict'] == 'Breaks tests' else got['verdict']}. {got['reason']}")
        return ev


def prove(root: str | Path, card: Dict[str, Any], run: Runner = default_runner, client: Any = None, on_steps: Callable[[List[Dict[str, Any]]], None] = lambda _s: None,
          lessons: Optional[List[Dict[str, Any]]] = None, versions: Optional[List[str]] = None, notes: str = "") -> Dict[str, Any]:
    if not card.get("patch"):
        return {"ok": False, "verdict": "Review needed", "reason": "HERMES cannot make this change by itself, so it cannot test it.", "steps": []}
    return Agent(root, card, run, client, Steps(on_steps), lessons, versions, notes).work()
