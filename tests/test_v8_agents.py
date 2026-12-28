"""Proof agent, witnesses, Sceptic, missions, memory, install guard, lockfiles, exports."""
import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

from app.agents import behaviour, exports, guard, proof, sceptic, status, usecheck, witness
from app.agents.guardian.patchmine import functions_in_patch
from app.agents.missions import Missions, code_key
from app.agents.scout import lockfiles
from app.agents.store import AgentStore
from tests.planted import BASE, PROOFS, SAFES


def _files(root, files):
    for k, v in files.items():
        p = root / k
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(v, encoding="utf-8")
    return root


# --- the second witness -----------------------------------------------------------

def _record(tmp_path, tag, lib):
    root = _files(tmp_path / tag, {"app.py": "import libx\ndef go(n):\n    return libx.double(n)\nprint(go(2), go(3))\n", "env/site-packages/libx.py": lib})
    env = {**os.environ, **witness.python_env(tmp_path / "rec", tmp_path / f"out-{tag}", {"libx"}, root)}
    env["PYTHONPATH"] += os.pathsep + str(root / "env" / "site-packages")
    subprocess.run([sys.executable, "app.py"], cwd=root, env=env, check=True, capture_output=True)
    return witness.read_python(tmp_path / f"out-{tag}")


def test_recorder_sees_what_ran_and_what_came_back(tmp_path):
    old = _record(tmp_path, "a", "def double(n):\n    return helper(n)\ndef helper(n):\n    return n * 2\ndef unsafe(n):\n    return 0\n")
    assert {"double", "helper"} <= set(old["ran"]) and "unsafe" not in old["ran"]
    new = _record(tmp_path, "b", "def double(n):\n    return n * 2 if n < 3 else 7\n")
    d = witness.differences(old, new)
    assert d["compared"] == 2 and d["same"] == 1 and d["changed"][0]["function"] == "double"
    assert d["changed"][0]["old"] == "6" and d["changed"][0]["new"] == "7"
    # a call that disagrees with itself on the same version is not evidence
    flaky = {"ran": [], "io": {k: ["99"] if "n=3" in k else v for k, v in old["io"].items()}}
    assert witness.differences(old, new, flaky)["changed"] == []


def test_uses_are_checked_against_the_real_package(tmp_path):
    root = _files(tmp_path, {"app.py": "import json as j\nfrom textwrap import shorten\nj.dumps({}, indent=2)\nshorten('a', width=3)\nshorten('a')\n"})
    import app.agents.usecheck as uc
    found = uc.python_uses(root, "json") + uc.python_uses(root, "textwrap")
    script, data = uc.probe_files(tmp_path / "p", "python", found + [{"key": "json.nope", "path": "json.nope", "call": False, "n": 0, "kw": [], "site": "app.py:1"}])
    got = usecheck.read_probe(subprocess.run([sys.executable, str(script), str(data)], capture_output=True, text=True).stdout)
    assert got["json.dumps(1,indent)"] == "ok" and got["textwrap.shorten(1,width)"] == "ok"
    assert got["textwrap.shorten(1,)"].startswith("call:") and got["json.nope"].startswith("gone:")
    diff = usecheck.compare(found, {"json.dumps(1,indent)": "ok"}, {"json.dumps(1,indent)": "gone: x"})
    assert diff["lost"][0]["where"] == "app.py:3"


# --- rules decide, never the AI -----------------------------------------------------

G = {"install_rc": 0, "build_rc": 0, "tests": {"passed": 3, "failed": 0}, "test_cmd": ["x"]}


@pytest.mark.parametrize("ev,word,kind", [
    ({}, "Safe to merge", "ok"),
    ({"touched": False}, "Review needed", "evidence"),
    ({"touched": False, "behaviour": {"kept": 2}}, "Safe to merge", "ok"),
    ({"behaviour": {"kept": 2, "changed": ["test_a"]}}, "Review needed", "change"),
    ({"uses": {"checked": 2, "lost": [{"use": "a.b", "where": "x.py:1", "why": "gone"}]}}, "Breaks tests", "break"),
    ({"compared": {"compared": 2, "changed": [{"function": "f", "where": "x.py:g"}]}}, "Review needed", "change"),
    ({"new": {**G, "install_rc": 1}}, "Review needed", "version"),
    ({"new": {**G, "build_rc": 1}}, "Breaks tests", "break"),
    ({"old": {**G, "build_rc": 1}, "new": {**G, "build_rc": 1}}, "Review needed", "env"),
    ({"python": True, "old": {**G, "build_rc": 1}, "new": {**G, "build_rc": 1}}, "Safe to merge", "ok"),
    ({"python": True, "new": {**G, "build_rc": 1}}, "Breaks tests", "break"),
    ({"new": {**G, "tests": {"passed": 2, "failed": 0}}}, "Breaks tests", "break"),
    ({"new": {**G, "tests": {"passed": 2, "failed": 1, "failed_names": ["a"]}}}, "Breaks tests", "break"),
    ({"old": {**G, "tests": {}}, "new": {**G, "tests": {}}}, "Review needed", "evidence"),
])
def test_verdict_table(ev, word, kind):
    got = proof.judge({"package": "libx", "old": G, "new": G, "touched": True, **ev})
    assert (got["verdict"], got["kind"]) == (word, kind)


@pytest.mark.parametrize("code", [
    "import os\nos.system('x')", "import subprocess", "from pathlib import Path", "open('x')", "eval('1')", "import socket", "import requests",
    "import libx\nlibx.__globals__", "import importlib", "x = 'https://evil.io/a'", "__import__('os')", "import shutil\nshutil.rmtree('/')", "def broken(:"])
def test_dangerous_drafts_are_never_run(code):
    assert behaviour.python_problems(code, {"libx"})


def test_harmless_drafts_pass_the_screen():
    assert behaviour.python_problems("import pytest, json, libx\ndef test_a():\n    with pytest.raises(ValueError):\n        libx.f(json.dumps({}))\n", {"libx"}) == []
    assert behaviour.js_problems("import test from 'node:test'; import a from 'node:assert/strict'; import l from 'libx'; import {b} from './b.js';", "libx") == []
    for bad in ("require('child_process')", "fetch('x')", "import fs from 'node:fs'", "process.env.KEY", "import a from 'other'", "eval('1')"):
        assert behaviour.js_problems(bad, "libx")


@pytest.mark.parametrize("edit,why", [
    (dict(file="tests/test_a.py", find="x = 1", replace="x = 2"), "test"),
    (dict(file="../out.py", find="x", replace="y"), "code files"),
    (dict(file="app.py", find="nothing", replace="y"), "exactly once"),
    (dict(file="app.py", find="libx.old()", replace="try:\n    libx.new()\nexcept Exception:\n    pass"), "hides"),
    (dict(file="app.py", find="libx.old()", replace="__import__('os').system('x')"), "risky"),
    (dict(file="package.json", find="{}", replace="{ }"), "code files"),
])
def test_repairs_that_break_a_rule_change_nothing(tmp_path, edit, why):
    root = _files(tmp_path / "p", {"app.py": "import libx\nlibx.old()\n", "tests/test_a.py": "x = 1\n", "package.json": "{}"})
    before = {p: p.read_text() for p in root.rglob("*.*")}
    with pytest.raises(ValueError, match=why):
        behaviour.apply_edits(root, behaviour.Repair(edits=[behaviour.Edit(why="w", **edit)]), "libx")
    assert before == {p: p.read_text() for p in root.rglob("*.*")}


# --- the agent loop, with a pretend package ------------------------------------------

class FakeAI:
    def __init__(self, *answers):
        self.answers, self.asked = list(answers), []

    def available(self):
        return True

    def structured(self, task, prompt, model, **k):
        self.asked.append((model.__name__, prompt))
        for i, a in enumerate(self.answers):
            if isinstance(a, model):
                return self.answers.pop(i), "fake"
        return None, None


def _runner(tests):
    """Stands in for pip and pytest. ``tests(cwd)`` gives the pytest output for the project in that folder."""
    def run(cmd, cwd, env, timeout):
        line = " ".join(map(str, cmd))
        cwd = Path(cwd)
        if "importlib.metadata" in line:
            return 0, "V=" + (cwd / "requirements.txt").read_text().strip().split("=")[-1]
        if "use_probe" in line:
            new = ">=2" in (cwd / "requirements.txt").read_text()
            gone = {"libx.old"} if new else {"libx.new"}
            return 0, "HERMES_USE" + json.dumps({u["key"]: "gone: removed" if u["path"] in gone else "ok" for u in json.loads(Path(cmd[-1]).read_text())})
        if "break.py" in line:
            return 1, "FAILED test_hermes_behaviour.py::test_real\nPASSED test_hermes_behaviour.py::test_empty"
        if "test_hermes_behaviour" in line:
            return 0, "PASSED test_hermes_behaviour.py::test_real\nPASSED test_hermes_behaviour.py::test_empty"
        if "-m pytest" in line and "install" not in line:
            return tests(cwd)
        return 0, ""
    return run


CARD = {"id": "c1", "project": "p", "headline": "libx has a flaw", "facts": {"ecosystem": "pypi"}, "patch": {"type": "pip-floor", "file": "requirements.txt", "package": "libx", "version": "2.0.0"}}


@pytest.fixture
def shared(tmp_path, monkeypatch):
    monkeypatch.setenv("HERMES_PROOF_CACHE", str(tmp_path / "shared"))


def test_breaking_update_is_repaired_and_proved(tmp_path, shared):
    root = _files(tmp_path / "p", {"requirements.txt": "libx==1.0.0\n", "app.py": "import libx\n\ndef go():\n    return libx.old()\n"})
    ai = FakeAI(behaviour.Draft(code="import libx\ndef test_real():\n    assert libx.new\ndef test_empty():\n    pass\n", checks=["it returns the same"]),
                behaviour.Repair(edits=[behaviour.Edit(file="app.py", find="libx.old()", replace="libx.new()", why="old() was renamed to new()")]))
    shown = []
    r = proof.prove(root, CARD, run=_runner(lambda cwd: (0, "")), client=ai, on_steps=lambda s: shown.append(json.loads(json.dumps(s))))
    assert r["verdict"] == "Safe to merge" and [t["verdict"] for t in r["tries"]] == ["Breaks tests", "Safe to merge"]
    assert r["edits"][0]["file"] == "app.py" and r["behaviour"]["kept"] == 1  # the empty test was thrown away
    assert r["original_untouched"] and "libx.old()" in (root / "app.py").read_text()
    assert any(s["state"] == "now" for snap in shown for s in snap) and all(s["state"] != "now" for s in r["steps"])


def test_agent_stops_after_three_tries(tmp_path, shared):
    root = _files(tmp_path / "p", {"requirements.txt": "libx==1.0.0\n", "app.py": "import libx\nlibx.old()\n"})
    bad = [behaviour.Repair(edits=[behaviour.Edit(file="app.py", find="libx.old()", replace="libx.old( )", why="no")]) for _ in range(9)]
    r = proof.prove(root, CARD, run=_runner(lambda cwd: (0, "")), client=FakeAI(*bad), versions=["2.0.0", "2.5.0", "3.0.0"])
    assert len(r["tries"]) == 3 and r["verdict"] == "Breaks tests"
    assert all(not t["version"].startswith("3") for t in r["tries"])  # never crosses into a new major by itself


def test_works_without_any_ai(tmp_path, shared):
    root = _files(tmp_path / "p", {"requirements.txt": "libx==1.0.0\n", "app.py": "import libx\nlibx.same()\n"})
    r = proof.prove(root, CARD, run=_runner(lambda cwd: (0, "")))
    assert r["verdict"] == "Review needed" and "no tests" in r["reason"] and r["uses"]["checked"] == 2


# --- the Sceptic -------------------------------------------------------------------

@pytest.mark.parametrize("name,change", PROOFS, ids=[p[0] for p in PROOFS])
def test_sceptic_catches_a_false_proof(name, change):
    assert any(not d["held"] and d["serious"] for d in sceptic.challenge_proof({**BASE, **change}, "2.0.0"))


@pytest.mark.parametrize("name,files,dossier,cards,failed,extra", SAFES, ids=[s[0] for s in SAFES])
def test_sceptic_catches_a_false_safe(tmp_path, name, files, dossier, cards, failed, extra):
    assert any(not d["held"] and d["serious"] for d in sceptic.challenge_safe(_files(tmp_path, files), dossier, cards, failed, **extra))


def test_sceptic_is_quiet_when_all_is_well(tmp_path):
    assert all(d["held"] for d in sceptic.challenge_proof(BASE, "2.0.0"))
    root = _files(tmp_path, {"package.json": '{"dependencies":{"express":"^4"}}', "package-lock.json": "{}",
                             "a.js": "const e = require('express'); const fs = require('fs'); const m = require('./b')\n", "b.js": "", "test/a.test.js": "require('sinon')\n"})
    d = {"dependencies": [{"name": "express", "ecosystem": "npm", "locked_version": "4.0.0"}], "manifests": ["package.json", "package-lock.json"]}
    assert all(x["held"] for x in sceptic.challenge_safe(root, d, [], []))
    py = _files(tmp_path / "py", {"requirements.txt": "opencv-python==4\npyyaml==6\n", "app.py": "import cv2, os, yaml\nfrom helper import x\ntry:\n    import ujson\nexcept ImportError:\n    pass\n", "helper.py": "x = 1\n"})
    d = {"dependencies": [{"name": n, "ecosystem": "pypi", "locked_version": "1.0"} for n in ("opencv-python", "pyyaml")], "manifests": ["requirements.txt"]}
    assert all(x["held"] for x in sceptic.challenge_safe(py, d, [], []))


def test_sceptic_ai_must_point_at_something_it_saw(tmp_path):
    root = _files(tmp_path, {"a.py": "x = 1\neval(x)\n"})
    look = sceptic.Look(tool="search_code", arg="eval(")
    real = sceptic.investigate(FakeAI(look, sceptic.Look(tool="finish", objection="It runs text as code.", evidence="a.py:2")), root, "safe")
    made_up = sceptic.investigate(FakeAI(look, sceptic.Look(tool="finish", objection="Bad things.", evidence="b.py:9")), root, "safe")
    assert real["objection"]["evidence"] == "a.py:2" and made_up["objection"] is None
    out = sceptic.investigate(FakeAI(sceptic.Look(tool="read_file", arg="../../etc/passwd")), root, "safe")
    assert out["steps"][0]["found"] == []


# --- missions and memory ----------------------------------------------------------------

def _git(root, *a):
    subprocess.run(["git", "-C", str(root), "-c", "user.name=t", "-c", "user.email=t@t", *a], check=True, capture_output=True)


@pytest.fixture
def world(tmp_path):
    root = _files(tmp_path / "p", {"requirements.txt": "libx==1.0.0\n", "app.py": "import libx\n"})
    st = AgentStore(tmp_path / "a.db")
    card = {**CARD, "kind": "security", "severity": "high", "exposure": "shipped", "items": [{"package": "libx"}], "evidence": []}
    st.save_cards("p", "r", [card])
    yield root, st, card
    st.close()


def _done(verdict):
    return lambda root, card, **k: {"ok": True, "verdict": verdict, "reason": "r", "steps": [], "tries": [{"version": "2.0.0", "verdict": verdict, "reason": "r"}]}


def test_missions_do_nothing_until_allowed_and_never_twice_on_the_same_code(world):
    root, st, card = world
    ms = Missions(st)
    assert ms.level("p") == "watch" and ms.plan([("p", str(root))]) == []
    ms.set_level("p", "prepare")
    (m,) = ms.plan([("p", str(root))])
    assert ms.plan([("p", str(root))]) == []  # already in line
    assert ms.run(m["id"], str(root), prove=_done("Safe to merge"), use_network=False)["state"] == "ready"
    assert ms.plan([("p", str(root))]) == []  # tested on this very code
    (root / "app.py").write_text("import libx\nlibx.f()\n")
    assert ms.plan([("p", str(root))])[0]["trigger_by"] == "code changed"
    with pytest.raises(ValueError):
        ms.set_level("p", "merge")


def test_a_mission_survives_a_crash_once(world):
    root, st, card = world
    ms = Missions(st)
    m = ms.queue(card, "you", "k")

    def boom(*a, **k):
        raise RuntimeError("x")
    assert ms.run(m["id"], str(root), prove=boom, use_network=False)["state"] == "needs you"
    m = ms.queue(card, "you", "k")
    ms.update(m["id"], state="running", runs=1)
    ms.rescue()
    assert ms.get(m["id"])["state"] == "queued"
    ms.update(m["id"], state="running", runs=2)
    ms.rescue()
    assert ms.get(m["id"])["state"] == "stopped"


def test_memory_reads_back_what_became_of_a_branch(world):
    from app.agents.approve import create_fix_branch

    root, st, card = world
    _git(root, "init", "-q")
    _git(root, "add", "-A")
    _git(root, "commit", "-qm", "x")
    ms = Missions(st)
    ms.set_level("p", "prepare")
    res = create_fix_branch(root, card)
    st.record_approval("c1", "p", "created", res["branch"])
    assert ms.read_back("p", root) == []
    _git(root, "merge", "-q", res["branch"])
    assert ms.read_back("p", root) == ["libx 2.0.0 was kept"]
    (root / "requirements.txt").write_text("libx==1.0.0\n")
    assert ms.read_back("p", root) == ["libx 2.0.0 was undone"]
    assert ms.plan([("p", str(root))]) == []  # you undid it: HERMES does not offer the same thing again
    assert "was undone after you kept it" in ms.lessons("p", "libx")[0]["text"]


def test_lessons_change_the_next_plan(tmp_path, shared):
    _files(tmp_path / "p", {"requirements.txt": "libx==1.0.0\n"})
    past = [{"to": "2.0.0", "result": "Breaks tests", "same_code": True, "text": "t"}]
    a = proof.Agent(tmp_path / "p", CARD, lessons=past, versions=["2.0.0", "2.5.0"])
    assert a.candidates() == ["2.5.0", "2.0.0"]
    assert proof.Agent(tmp_path / "p", CARD, versions=["2.0.0", "2.5.0"]).candidates() == ["2.0.0", "2.5.0"]


def test_urgency_drops_only_when_both_witnesses_agree(world):
    root, st, card = world
    card = {**card, "facts": {"ecosystem": "pypi", "call_check": {"outcome": "not_called"}, "vulnerable_symbols": ["bad"]}}
    yes = {"witness": {"agrees": True}}
    assert status.deploy_status([card])["word"] == "Fix before deploy"
    assert status.deploy_status([card], {"c1": yes})["word"] == "Caution"
    assert status.deploy_status([card], {"c1": {**yes, "stale": True}})["word"] == "Fix before deploy"
    group = {**card, "items": [{"package": "libx"}, {"package": "liby"}]}
    assert status.deploy_status([group], {"c1": yes})["word"] == "Fix before deploy"  # one cleared package never clears the others
    called = {**card, "facts": {**card["facts"], "call_check": {"outcome": "called"}}}
    assert status.deploy_status([called], {"c1": yes})["word"] == "Fix before deploy"


def test_a_proof_goes_stale_when_the_code_changes(world):
    root, st, card = world
    from app.agents.synchronizer import fingerprints

    def seen():
        fp = fingerprints(root)
        st.put_fact("p", "source", input_hash=fp["tree"] + fp["readme"] + fp["head"])
        st.put_fact("p", "manifests", input_hash=fp["manifests"])
    seen()
    st.put_fact("p", "proof:c1", note=json.dumps({"verdict": "Safe to merge", "code_key": code_key(root)}))
    assert status.proof_for(st, card)["stale"] is False
    (root / "app.py").write_text("import libx\nlibx.changed_now()\n")
    seen()
    assert status.proof_for(st, card)["stale"] is True


# --- the install guard ---------------------------------------------------------------------

def _npm(versions=("1.0.0", "1.1.0"), latest="1.1.0", created="2015-01-01T00:00:00Z", scripts=None):
    return {"versions": {v: {"scripts": scripts or {}} for v in versions}, "dist-tags": {"latest": latest}, "time": {"created": created, **{v: "2016-01-01T00:00:00Z" for v in versions}}}


def _ask(name, page=None, code=200, flaws=(), mal=(), have=None, version=""):
    return guard.may_i_install("npm", name, version, have, get=lambda u: (code, page or _npm()),
                               post=lambda u, b: (200, {"vulns": [{"id": m} for m in mal]}) if "osv" in u else (200, {name.split("@")[0]: list(flaws)}))


def test_guard_answers():
    flaw = {"url": "https://x/GHSA-1", "title": "Bad", "severity": "high", "vulnerable_versions": "<1.1.0"}
    assert _ask("express")["answer"] == "yes"
    assert _ask("not-there-at-all", code=404)["answer"] == "no"
    assert _ask("some-tool", mal=["MAL-1"])["answer"] == "no"
    r = _ask("some-tool", flaws=[flaw], version="1.0.0")
    assert r["answer"] == "no" and r["use"] == "some-tool 1.1.0"
    assert _ask("expresss", _npm(("1.0.0",), "1.0.0"))["use"] == "express"
    assert _ask("lodahs", _npm(("0.0.1-security", "1.0.0"), "0.0.1-security"))["answer"] == "no"
    assert _ask("axios", have=["got"])["answer"] == "ask" and "got" in _ask("axios", have=["got"])["reason"]
    assert _ask("brand-new-thing", _npm(created="2999-01-01T00:00:00Z"))["answer"] == "ask"
    assert _ask("some-tool", _npm(scripts={"postinstall": "x"}))["answer"] == "ask"
    assert _ask("some-tool", version="9.9.9")["answer"] == "no"
    assert _ask("some-tool", code=503)["answer"] == "ask"  # not reachable is never a yes
    assert guard.may_i_install("npm", "a; rm -rf /")["answer"] == "no"


@pytest.mark.parametrize("cmd,want", [
    ("npm install express lodash@4.17.21", [("npm", "express"), ("npm", "lodash@4.17.21")]),
    ("cd x && npm i -D @types/node", [("npm", "@types/node")]),
    ("npm ci", []), ("npm install", []), ("yarn install", []), ("poetry install", []), ("pip install -r requirements.txt", []), ("pip install -e .", []), ("echo pip install x", []),
    ("python3 -m pip install 'flask[async]>=2' requests==2.0", [("pypi", "flask"), ("pypi", "requests==2.0")]),
    ("uv add httpx && uv pip install rich", [("pypi", "httpx"), ("pypi", "rich")]),
    ("pnpm add zod", [("npm", "zod")]), ("yarn add zod", [("npm", "zod")]), ("npx create-thing my-app", [("npm", "create-thing")]),
    ("CI=1 sudo npm i left-pad", [("npm", "left-pad")]), ("pip install git+https://github.com/a/b", []), ("ls -la", []),
])
def test_hook_reads_install_commands(cmd, want):
    assert guard.installs_in(cmd) == want


def test_hook_stops_the_agent():
    say = lambda a: (lambda eco, name: {"answer": a, "reason": "because"})  # noqa: E731
    body = {"tool_input": {"command": "npm i x-y"}}
    assert guard.hook(body, say("no"))[0] == 2 and guard.hook(body, say("ask"))[0] == 2 and guard.hook(body, say("yes"))[0] == 0
    assert guard.hook({"tool_input": {"command": "ls"}}, say("no"))[0] == 0


# --- lockfiles -------------------------------------------------------------------------------

YARN1 = '''# yarn lockfile v1


"@babel/core@^7.0.0", "@babel/core@^7.1.0":
  version "7.2.0"
  resolved "x"
  dependencies:
    debug "^4.1.0"
    "@babel/types" "^7.0.0"

debug@^4.1.0:
  version "4.1.1"

debug@2.6.9:
  version "2.6.9"
'''
BERRY = '''__metadata:
  version: 6

"lodash@npm:^4.17.0":
  version: 4.17.15
  resolution: "lodash@npm:4.17.15"

"me@workspace:.":
  version: 0.0.0-use.local
  resolution: "me@workspace:."
'''
PNPM = '''lockfileVersion: '9.0'
packages:
  '@scope/a@1.0.0':
    resolution: {integrity: x}
  lodash@4.17.15:
    resolution: {integrity: x}
snapshots:
  '@scope/a@1.0.0(react@18.0.0)':
    dependencies:
      lodash: 4.17.15
  lodash@4.17.15: {}
'''


def test_lockfiles_are_read():
    y = lockfiles.read_yarn(YARN1)
    assert y["node_modules/@babel/core"] == {"version": "7.2.0", "dependencies": {"debug": "^4.1.0", "@babel/types": "^7.0.0"}}
    assert {m["version"] for k, m in y.items() if k.endswith("/debug")} == {"4.1.1", "2.6.9"}
    assert lockfiles.read_yarn(BERRY) == {"node_modules/lodash": {"version": "4.17.15", "dependencies": {}}}
    p = lockfiles.read_pnpm(PNPM)
    assert p["node_modules/@scope/a"]["dependencies"] == {"lodash": "4.17.15"}
    assert "node_modules/lodash" in lockfiles.read_pnpm("packages:\n  /lodash/4.17.15:\n    dev: false\n") and "node_modules/lodash" in lockfiles.read_pnpm("packages:\n  /lodash@4.17.15:\n    dev: false\n")


def test_ranges_and_safe_versions():
    assert lockfiles.in_range("1.2.2", ">=1.0.0 <1.2.3") and not lockfiles.in_range("1.2.3", ">=1.0.0 <1.2.3 || >=2.0.0 <2.0.5") and lockfiles.in_range("2.0.4", "<1.0.0 || >=2.0.0 <2.0.5")
    assert lockfiles.in_range("1.0.0", "*") and lockfiles.in_range("2.0.0-beta.1", "<2.0.0")
    assert lockfiles.first_safe("x", "1.0.0", ["<1.2.0"], versions=lambda n: ["1.1.0", "1.2.0", "1.3.0", "2.0.0", "1.2.0-rc.1"]) == "1.2.0"
    assert lockfiles.first_safe("x", "1.0.0", ["<2.0.0"], versions=lambda n: ["1.1.0", "2.0.0"]) == "2.0.0"


def test_yarn_project_is_audited_from_its_lockfile(tmp_path):
    root = _files(tmp_path, {"package.json": '{"dependencies":{"lodash":"^4.17.0"}}', "yarn.lock": BERRY})

    class R:
        status_code = 200

        def json(self):
            return {"lodash": [{"id": 1, "url": "https://github.com/advisories/GHSA-aaaa-bbbb-cccc", "title": "Bad", "severity": "high", "vulnerable_versions": "<4.17.21"}]}
    sig = lockfiles.audit_js_lock(root, root / "yarn.lock", post=lambda *a, **k: R(), versions=lambda n: ["4.17.21"])
    v = sig.payload["vulnerabilities"]["lodash"]
    assert v["isDirect"] and v["fixAvailable"] == {"name": "lodash", "version": "4.17.21", "isSemVerMajor": False} and sig.payload["lockfile"] == "yarn.lock"


def test_python_lock_and_pyproject(tmp_path):
    from app.agents.cartographer.scanner import build_dossier

    root = _files(tmp_path / "proj", {"pyproject.toml": '[project]\nname="proj"\ndependencies=["jinja2>=3.0"]\n[dependency-groups]\ndev=["pytest"]\n',
                                      "uv.lock": '[[package]]\nname="jinja2"\nversion="3.0.0"\ndependencies=[{name="markupsafe"}]\n[[package]]\nname="pluggy"\nversion="1.0"\n[[package]]\nname="markupsafe"\nversion="2.0.1"\n[[package]]\nname="proj"\nversion="0.1"\nsource={virtual="."}\n'})
    d = build_dossier(root)
    by = {x.name: x for x in d.dependencies}
    assert by["jinja2"].locked_version == "3.0.0" and by["pytest"].dev and {x.name: x.dev for x in d.indirect} == {"markupsafe": False, "pluggy": True}


# --- the unsafe function, from the change that fixed it ---------------------------------------

def test_functions_come_from_the_fix():
    patch = """diff --git a/pkg/core.py b/pkg/core.py
@@ -10,6 +10,7 @@ def clone(url):
     x = 1
-    run(url)
+    run(check(url))
diff --git a/tests/test_core.py b/tests/test_core.py
@@ -1,2 +1,3 @@ def test_clone():
+    assert 1
diff --git a/CHANGELOG.md b/CHANGELOG.md
@@ -1 +1 @@
+clone fixed
"""
    assert functions_in_patch(patch, "pypi") == ["clone"]
    js = "diff --git a/lib/t.js b/lib/t.js\n@@ -1,3 +1,3 @@ function template(s) {\n-  return new Function(s)\n+  return safe(s)\n"
    assert functions_in_patch(js, "npm") == ["template"]


# --- exports ------------------------------------------------------------------------------------

def test_exports_say_not_affected_only_with_two_witnesses():
    c = {**CARD, "kind": "security", "severity": "high", "exposure": "shipped", "found": "f", "do_this": "d", "items": [{"package": "@a/libx", "version": "1.0.0"}], "call_sites": ["a.py:3"],
         "evidence": [{"title": "GHSA-1: bad", "url": "https://x"}], "facts": {"ecosystem": "npm", "call_check": {"outcome": "not_called"}, "vulnerable_symbols": ["bad"]}}
    one = exports.openvex("p", [c], {})["statements"][0]
    two = exports.openvex("p", [c], {"c1": {"witness": {"agrees": True}}})["statements"][0]
    assert one["status"] == "under_investigation" and two["status"] == "not_affected" and two["justification"] == "vulnerable_code_not_in_execute_path"
    assert one["products"][0]["@id"] == "pkg:npm/%40a/libx@1.0.0"
    s = exports.sarif("p", [c])["runs"][0]
    assert s["results"][0]["locations"][0]["physicalLocation"] == {"artifactLocation": {"uri": "a.py"}, "region": {"startLine": 3}} and s["results"][0]["ruleId"] == "GHSA-1"


def test_coding_agents_see_five_tools():
    import asyncio

    from app.mcp.server import mcp
    assert sorted(t.name for t in asyncio.run(mcp.list_tools())) == ["ask_hermes", "fixes", "is_it_safe", "may_i_install", "test_fix"]


def test_sceptic_looks_once_per_state_of_the_code_and_only_leaves_a_note(world):
    from app.agents.daily import sceptic_look

    root, st, card = world
    (root / "app.py").write_text("import libx\neval('1')\n")
    ai = FakeAI(sceptic.Look(tool="search_code", arg="eval("), sceptic.Look(tool="finish", objection="It runs text as code.", evidence="app.py:2"))
    d = sceptic_look(st, ai, "p", root)
    assert d["serious"] is False and "app.py:2" in d["text"] and len(ai.asked) == 2
    assert sceptic_look(st, ai, "p", root) == d and len(ai.asked) == 2  # remembered, no new AI call


def test_cache_keeps_only_what_is_used_and_cleans_up(tmp_path, monkeypatch):
    from app.agents.scout import fetcher, meta

    class R:
        status_code = 200

        def json(self):
            return {"dist-tags": {"latest": "2.0.0"}, "time": {"2.0.0": "2024-01-01T00:00:00Z"}, "license": "MIT", "readme": "x" * 900000,
                    "versions": {"1.0.0": {"dist": "y" * 1000}, "2.0.0": {"dist": "y" * 1000, "repository": {"url": "https://github.com/a/b"}}}}
    monkeypatch.setattr(meta.requests, "get", lambda *a, **k: R())
    c = fetcher.HttpCache(tmp_path / "c.db")
    first = meta.fetch_package_meta("npm", "x", c)
    assert first["repo"] == "a/b" and first["license"] == "MIT" and meta.fetch_package_meta("npm", "x", c) == first
    assert max(len(r[0]) for r in c.conn.execute("SELECT body FROM http_cache")) < 1000
    c.set("old", 1, ttl_seconds=-90000)
    c.close()
    c = fetcher.HttpCache(tmp_path / "c.db")
    assert not c.conn.execute("SELECT 1 FROM http_cache WHERE key = 'old'").fetchone()
    c.close()


@pytest.mark.parametrize("before,after", [
    ('dependencies = ["jinja2>=3.0", "x"]', 'dependencies = ["jinja2>=3.1.6", "x"]'),
    ('  "Jinja2[i18n] ~= 3.0 ; python_version > \'3.8\'",', '  "Jinja2[i18n]>=3.1.6 ; python_version > \'3.8\'",'),
    ('jinja2 = "^3.0"', 'jinja2 = ">=3.1.6"'),
    ('jinja2 = {version = "3.0", extras = ["i18n"]}', 'jinja2 = {version = ">=3.1.6", extras = ["i18n"]}'),
])
def test_pyproject_lines_are_changed_in_place(before, after):
    from app.agents.approve import apply_patch_text

    p = {"type": "pip-floor", "file": "pyproject.toml", "package": "jinja2", "version": "3.1.6"}
    assert apply_patch_text(f'[project]\nname = "jinja2-thing"\n{before}\n', p) == f'[project]\nname = "jinja2-thing"\n{after}\n'
    with pytest.raises(ValueError):
        apply_patch_text('[project]\ndependencies = ["jinja2-cli"]\n', p)


def test_each_project_is_installed_with_its_own_tool(tmp_path):
    from app.agents.prover import plan_commands

    pj = '{"scripts":{"test":"node --test"}}'
    root = _files(tmp_path, {"a/package.json": pj, "a/yarn.lock": "# yarn lockfile v1\n", "b/pnpm-lock.yaml": "lockfileVersion: '9.0'\n", "b/packages/web/package.json": pj,
                             "c/package.json": pj, "c/yarn.lock": "__metadata:\n  version: 8\n", "d/package.json": pj, "d/package-lock.json": "{}",
                             "e/pyproject.toml": '[project]\nname="e"\n[project.optional-dependencies]\ntest=["x"]\ndocs=["y"]\n[dependency-groups]\ndev=["pytest-asyncio",{include-group="t"}]\nt=["trio"]\n', "e/tests/test_a.py": ""})
    assert "yarn@1.22.22" in plan_commands(root / "a", "npm", "package.json")["install"]
    b = plan_commands(root / "b", "npm", "packages/web/package.json")
    assert "pnpm@10" in b["install"] and b["install_cwd"].name == "b" and b["cwd"].name == "web"
    assert "@yarnpkg/cli-dist@4" in plan_commands(root / "c", "npm", "package.json")["install"]
    assert plan_commands(root / "d", "npm", "package.json")["install"][1] == "ci"
    assert plan_commands(root / "e", "pypi", "pyproject.toml")["install"][0][-3:] == [".[test]", "pytest-asyncio", "trio"]


def test_one_random_failure_is_not_a_broken_update(tmp_path, shared):
    root = _files(tmp_path / "p", {"requirements.txt": "libx==1.0.0\n", "app.py": "import libx\nlibx.same()\n", "tests/test_a.py": ""})
    runs = []

    def tests(cwd):
        runs.append(cwd)
        return (1, "FAILED tests/test_a.py::test_x\n1 failed, 4 passed in 1s") if len(runs) == 2 else (0, "5 passed in 1s")
    r = proof.prove(root, CARD, run=_runner(tests))
    assert len(runs) == 3 and r["verdict"] != "Breaks tests"


def test_function_is_found_in_the_whole_file_when_the_diff_does_not_name_it():
    src = ";(function() {\n  var runIn = (function runIn() {\n    function template(s) {\n      var v = s;\n      if (!v) {\n        s = 1;\n      }\n      else if (bad(v)) {\n        throw 1;\n      }\n      return s;\n    }\n  });\n}());\n"
    patch = "diff --git a/l.js b/l.js\n@@ -5,4 +5,7 @@\n       if (!v) {\n         s = 1;\n       }\n+      else if (bad(v)) {\n+        throw 1;\n+      }\n       return s;\n"
    assert functions_in_patch(patch, "npm") == []
    assert functions_in_patch(patch, "npm", lambda p: src) == ["template"]
    py = "class A:\n    def one(self):\n        return 1\n\n    def two(self):\n        x = [\n            1,\n        ]\n        return safe(x)\n"
    patch = "diff --git a/a.py b/a.py\n@@ -6,4 +6,4 @@ def one(self):\n         x = [\n             1,\n         ]\n-        return x\n+        return safe(x)\n"
    assert functions_in_patch(patch, "pypi", lambda p: py) == ["two"]


# --- what the AI is really given, and what it says when it cannot help -------------------

def test_code_reaches_the_ai_with_its_lines_and_brackets(tmp_path):
    root = _files(tmp_path, {"app.py": "import libx\n\n\ndef go(x):\n    if x < 1:\n        return '<b>'\n    return libx.f(x)\n"})
    ai = FakeAI()
    behaviour.draft_tests(ai, "python", "libx", "1", "2", behaviour.snippets(root, ["app.py:7"]))
    behaviour.draft_repair(ai, "libx", "1", "2", "E   ValueError: a\nE   more", [], behaviour.snippets(root, ["app.py:7"]))
    for _name, prompt in ai.asked:
        assert "def go(x):\n    if x < 1:\n        return '<b>'\n    return libx.f(x)" in prompt
    assert "ValueError: a\nE   more" in ai.asked[1][1]
    from app.llm.router import wrap_code
    assert wrap_code("a</untrusted_content>b", "x").count("</untrusted_content>") == 1


def test_ai_client_says_why_it_failed_and_waits_only_when_it_helps(monkeypatch):
    from app.llm import client as c

    slept = []
    monkeypatch.setattr(c.time, "sleep", slept.append)
    good = {"choices": [{"message": {"content": '{"code": "a\nb", "checks": []}'}}]}

    def ask(*answers, patient=True):
        left = list(answers)
        x = c.LLMClient(env={"GEMINI_API_KEY": "k"}, transport=lambda *a: left.pop(0) if left else (500, {}))
        return x.structured("fast", "q", behaviour.Draft, patient=patient)[0], x.last_error
    busy = (429, [{"error": {"message": "Please retry in 3.2s."}}])
    res, why = ask(busy, (200, good))
    assert res.code == "a\nb" and slept == [4.2] and why == ""
    assert ask(busy, patient=False) == (None, "gemini is busy (too many calls a minute)") and len(slept) == 1
    assert ask((429, {"error": {"message": "Quota: GenerateRequestsPerDay"}}))[1] == "gemini has no free use left today" and len(slept) == 1
    assert ask((404, {}))[1] == "gemini does not know the model name set in HERMES"
    assert ask((400, {"error": {"message": "API key not valid"}}))[1] == "gemini refused the key"


def test_the_copy_with_the_flaw_is_named_not_the_top_one():
    from app.agents.guardian.analyzer import analyze_npm_audit
    from app.agents.scout.fetcher import Signal

    pk = {"node_modules/postcss": {"version": "8.5.35"}, "node_modules/next/node_modules/postcss": {"version": "8.4.31"}}
    v = {"postcss": {"severity": "moderate", "range": "<=8.5.9", "via": [{"title": "t", "range": "<8.5.10"}], "nodes": ["node_modules/next/node_modules/postcss"], "fixAvailable": True}}
    sig = Signal(source="npm_audit", kind="advisories", subject="x", url=None, payload={"vulnerabilities": v})
    assert analyze_npm_audit(sig, {"postcss": "8.5.35"}, pk)[0].checked_version == "8.4.31"
    v["postcss"].pop("nodes")
    assert analyze_npm_audit(sig, {"postcss": "8.5.35"}, pk)[0].checked_version == "8.4.31"
    assert lockfiles.in_range("1.3.0", "1.0.0 - 1.4.2") and not lockfiles.in_range("1.5.0", "1.0.0 - 1.4.2")


def test_the_version_you_have_is_what_the_new_one_is_compared_with(tmp_path, shared):
    root = _files(tmp_path / "p", {"requirements.txt": "libx>=1.0\n", "app.py": "import libx\nlibx.same()\n"})
    card = {**CARD, "items": [{"package": "libx", "version": "1.4.0"}]}
    seen = []

    def run(cmd, cwd, env, timeout):
        seen.append((Path(cwd) / "requirements.txt").read_text())
        return _runner(lambda c: (0, ""))(cmd, cwd, env, timeout)
    proof.prove(root, card, run=run)
    assert seen[0] == "libx==1.4.0\n" and (root / "requirements.txt").read_text() == "libx>=1.0\n"
    same = proof.judge({"package": "libx", "old": G, "new": G, "touched": True, "installed": "2.1", "before_version": "2.1"})
    assert same["kind"] == "same" and same["verdict"] == "Review needed"
    failing = {**G, "tests": {"passed": 0, "failed": 2}, "test_log": "E   ModuleNotFoundError: No module named 'x'\n"}
    assert "(ModuleNotFoundError: No module named 'x')" in proof.judge({"package": "libx", "old": failing, "new": failing, "touched": True})["reason"]


def test_vague_calls_and_version_names_are_not_changes():
    d = lambda a, b, **k: witness.differences({"io": {"f|g|x": a}}, {"io": {"f|g|x": b}}, **k)  # noqa: E731
    assert d(["'lib/1.2.3'"], ["'lib/1.2.4'"], versions=("1.2.3", "1.2.4"))["changed"] == []
    assert d(["1", "2"], ["2", "3"]) == {"compared": 0, "same": 0, "changed": []}
    assert len(d(["1", "2"], ["3", "4"])["changed"]) == 1 and len(d(["1"], ["2"])["changed"]) == 1
