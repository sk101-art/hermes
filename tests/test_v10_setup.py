"""A project's own setup step runs in the private copy. Scripts of other packages never do, and real .env files are never copied."""
import json

from app.agents import prover


def _proj(p, post="node gen.js"):
    (p / "package.json").write_text(json.dumps({"name": "x", "scripts": {"postinstall": post, "build": "node build.js"}}))
    (p / ".env.example").write_text("DATABASE_URL=postgres://placeholder\n")
    (p / ".env").write_text("DATABASE_URL=real-secret\n")
    (p / ".env.local").write_text("KEY=real-secret\n")
    return p


def _run(tmp_path, fail_offline=False):
    calls = []

    def run(cmd, cwd, env, timeout):
        off = env.get("npm_config_offline") == "true"
        calls.append((" ".join(cmd), off))
        return (1, "no network") if "postinstall" in cmd and off and fail_offline else (0, "")
    src, dst = tmp_path / "src", tmp_path / "dst"
    src.mkdir()
    prover.copy_project(_proj(src), dst)
    res = prover._phase(prover.plan_commands(dst, "npm", "package.json"), dst, tmp_path / "v", tmp_path / "h", run, lambda _m: None, "before")
    return calls, res, dst


def test_own_setup_runs_between_install_and_build(tmp_path):
    calls, res, _ = _run(tmp_path)
    names = [c for c, _off in calls]
    assert "--ignore-scripts" in names[0] and names[1:] == ["npm run postinstall", "npm run build"]
    assert all(off for _c, off in calls[1:]) and res["build_rc"] == 0


def test_setup_gets_the_network_only_when_it_needs_it(tmp_path):
    calls, res, _ = _run(tmp_path, fail_offline=True)
    assert [off for c, off in calls if "postinstall" in c] == [True, False] and res["setup_rc"] == 0


def test_only_placeholders_reach_the_copy(tmp_path):
    _c, _r, dst = _run(tmp_path)
    assert "placeholder" in (dst / ".env").read_text() and "real-secret" not in (dst / ".env").read_text() + (dst / ".env.local").read_text()


def test_the_reason_names_the_build_error():
    from app.agents.proof import _build_error

    assert "Module not found: Can't resolve '.prisma/client'" in _build_error({"build_log": "Failed\n\nModule not found: Can't resolve '.prisma/client'\n"})
    assert _build_error({"build_log": ""}) == ""


def test_tests_that_could_not_run_are_not_called_missing():
    from app.agents.proof import judge

    side = {"install_rc": 0, "build_rc": 0, "build_log": "ok", "tests": {"passed": None}, "test_cmd": ["npm", "test"], "test_log": "x\nError: DATABASE_URL_TEST is not set\n"}
    base = {"package": "next-auth", "uses": {"checked": 8}, "compared": {}, "behaviour": {}}
    r = judge({**base, "old": side, "new": side})
    assert r["verdict"] == "Review needed" and "could not run" in r["reason"] and "DATABASE_URL_TEST" in r["reason"] and "no tests" not in r["reason"]
    bare = {**side, "test_cmd": None, "test_log": ""}
    assert "There are no tests" in judge({**base, "old": bare, "new": bare})["reason"]
