"""Proven Fix: verdict rules, isolation, secrets never reach the test run, original folder untouched."""
import os
from pathlib import Path

from app.agents.daily import _PATCH_RE
from app.agents.prover import clean_env, parse_tests, plan_commands, prove_fix, report_markdown, verdict

CARD = {"id": "c1", "headline": "six 1.15.0 has a known security hole", "why_it_matters": "Your app loads six.",
        "patch": {"type": "pip-floor", "file": "requirements.txt", "package": "six", "version": "1.16.0"},
        "facts": {"ecosystem": "pypi"}, "evidence": [{"title": "GHSA-x: bug", "url": "https://github.com/advisories/GHSA-x"}]}


def _proj(tmp_path: Path) -> Path:
    root = tmp_path / "proj"
    (root / "tests").mkdir(parents=True)
    (root / "requirements.txt").write_text("six==1.15.0\n")
    (root / "tests" / "test_a.py").write_text("def test_a():\n    assert True\n")
    (root / ".env").write_text("SECRET=1\n")
    return root


def _runner(results):
    calls = []

    def run(cmd, cwd, env, timeout):
        calls.append((cmd, dict(env), Path(cwd)))
        joined = " ".join(cmd)
        if "pytest" in joined and "-m pytest" in joined:
            n = sum(1 for c in calls if "-m pytest" in " ".join(c[0]))
            return results[min(n - 1, len(results) - 1)]
        return 0, "ok"
    return run, calls


def test_safe_to_merge_and_original_untouched(tmp_path):
    root = _proj(tmp_path)
    before = sorted(p.read_bytes() for p in root.rglob("*") if p.is_file())
    run, calls = _runner([(0, "3 passed in 0.1s"), (0, "3 passed in 0.1s")])
    r = prove_fix(root, CARD, run=run)
    assert r["verdict"] == "Safe to merge" and r["original_untouched"]
    assert sorted(p.read_bytes() for p in root.rglob("*") if p.is_file()) == before
    assert (root / "requirements.txt").read_text() == "six==1.15.0\n"
    assert all(str(root) != str(c[2]) for c in calls)  # never runs inside the user's folder


def test_breaks_tests_lists_newly_failing(tmp_path):
    run, _ = _runner([(0, "2 passed"), (1, "FAILED tests/test_a.py::test_ver - assert\n1 failed, 1 passed")])
    r = prove_fix(_proj(tmp_path), CARD, run=run)
    assert r["verdict"] == "Breaks tests" and r["newly_failing"] == ["tests/test_a.py::test_ver"]
    assert "1 test fails" in r["reason"]


def test_no_secrets_and_network_off_for_tests(tmp_path, monkeypatch):
    monkeypatch.setenv("GEMINI_API_KEY", "x")
    monkeypatch.setenv("GITHUB_TOKEN", "y")
    monkeypatch.setenv("MY_SECRET_THING", "z")
    run, calls = _runner([(0, "1 passed"), (0, "1 passed")])
    prove_fix(_proj(tmp_path), CARD, run=run)
    for cmd, env, _cwd in calls:
        assert not any(k in env for k in ("GEMINI_API_KEY", "GITHUB_TOKEN", "MY_SECRET_THING"))
        if "-m pytest" in " ".join(cmd) or "compileall" in " ".join(cmd):
            assert env["HTTPS_PROXY"].startswith("http://127.0.0.1:9")
    env = clean_env(tmp_path, offline=False)
    assert "HTTPS_PROXY" not in env or not env["HTTPS_PROXY"].startswith("http://127.0.0.1:9")


def test_copy_never_includes_env_files(tmp_path):
    seen = []

    def run(cmd, cwd, env, timeout):
        seen.append(sorted(p.name for p in Path(cwd).rglob("*")))
        return 0, "1 passed"
    prove_fix(_proj(tmp_path), CARD, run=run)
    assert seen and all(".env" not in names for names in seen)


def test_verdict_rules():
    ok = {"install_rc": 0, "build_rc": 0, "tests": {"passed": 3, "failed": 0}, "test_cmd": ["x"]}
    assert verdict(ok, ok)[0] == "Safe to merge"
    assert verdict(ok, {**ok, "install_rc": 1})[0] == "Review needed"
    assert verdict(ok, {**ok, "timed_out": True})[0] == "Review needed"
    assert verdict(ok, {**ok, "build_rc": 2})[0] == "Breaks tests"
    assert verdict({"tests": {}}, {"install_rc": 0, "build_rc": 0, "tests": {}, "test_cmd": None})[0] == "Review needed"
    pre = {"tests": {"passed": 2, "failed": 1, "failed_names": ["a"]}}
    assert verdict(pre, {"install_rc": 0, "build_rc": 0, "test_cmd": ["x"], "tests": {"passed": 2, "failed": 1, "failed_names": ["a"]}})[0] == "Review needed"
    assert verdict(pre, {"install_rc": 0, "build_rc": 0, "test_cmd": ["x"], "tests": {"passed": 1, "failed": 2, "failed_names": ["a", "b"]}})[0] == "Breaks tests"


def test_parse_tests_formats():
    assert parse_tests("== 5 passed, 2 failed in 1s ==") == {"passed": 5, "failed": 2, "failed_names": []}
    assert parse_tests("# pass 7\n# fail 0\n")["passed"] == 7
    assert parse_tests("Tests:       1 failed, 9 passed, 10 total") == {"passed": 9, "failed": 1, "failed_names": []}
    assert parse_tests("nothing")["passed"] is None


def test_plan_commands_node_and_python(tmp_path):
    (tmp_path / "web").mkdir()
    (tmp_path / "web" / "package.json").write_text('{"scripts":{"test":"node --test","build":"vite build"}}')
    p = plan_commands(tmp_path, "npm", "web/package.json")
    assert p["kind"] == "node" and p["test"] == ["npm", "test", "--silent"] and p["build"] and "--ignore-scripts" in p["install"]
    (tmp_path / "requirements.txt").write_text("x\n")
    q = plan_commands(tmp_path, "pypi", "requirements.txt")
    assert q["kind"] == "python" and q["test"] is None  # no tests folder: honest "no tests"


def test_report_is_plain_english():
    md = report_markdown(CARD, {"ok": True, "verdict": "Safe to merge", "reason": "Passes.", "package": "six", "version": "1.16.0",
                                "tests_before": {"passed": 3, "failed": 0}, "tests_after": {"passed": 3, "failed": 0}, "build_after": "passed"})
    assert "3 passed, 0 failed before, 3 passed, 0 failed after" in md and "network turned off" in md and "#" not in md.split("Source")[0]


def test_plain_english_action_still_enables_fix_branch():
    assert _PATCH_RE.match('Update gitpython to 3.2.1 or newer: pip install -U "gitpython>=3.2.1"').groups() == ("gitpython", "3.2.1")
    assert _PATCH_RE.match("upgrade next to 16.5.3").groups() == ("next", "16.5.3")
