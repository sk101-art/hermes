"""Function-level reachability: exact calls, aliases, entry-point paths, tests excluded, dynamic code honest."""
from app.agents.guardian.reach import js_reach, python_reach


def _w(root, rel, text):
    p = root / rel
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(text)


def test_python_alias_call_reached_from_route(tmp_path):
    _w(tmp_path, "api.py", "from fastapi import FastAPI\nimport git as g\napp = FastAPI()\n\n"
       "def helper(url):\n    return g.Repo.clone_from(url, '/tmp/x')\n\n@app.post('/import')\ndef import_repo(url: str):\n    return helper(url)\n")
    r = python_reach(tmp_path, "gitpython", ["clone_from"])
    assert r["outcome"] == "called" and r["calls"][0]["site"] == "api.py:6"
    assert r["calls"][0]["path"] == ["import_repo", "helper"]


def test_python_from_import_alias(tmp_path):
    _w(tmp_path, "m.py", "from yaml import load as yl\n\ndef main():\n    yl(open('x'))\n")
    r = python_reach(tmp_path, "pyyaml", ["load"])
    assert r["outcome"] == "called" and r["calls"][0]["path"] == ["main"]


def test_python_imported_but_never_called(tmp_path):
    _w(tmp_path, "m.py", "import yaml\n# yaml.load is dangerous, we use safe_load\nprint(yaml.safe_load('a: 1'))\n")
    r = python_reach(tmp_path, "pyyaml", ["load"])
    assert r["outcome"] == "not_called"  # a comment mentioning the name is not a call


def test_calls_only_in_tests_do_not_count(tmp_path):
    _w(tmp_path, "app.py", "import yaml\nprint(yaml.safe_load('a: 1'))\n")
    _w(tmp_path, "tests/test_x.py", "import yaml\nyaml.load('x')\n")
    assert python_reach(tmp_path, "pyyaml", ["load"])["outcome"] == "not_called"


def test_dynamic_lookup_is_unknown(tmp_path):
    _w(tmp_path, "m.py", "import yaml\nfn = getattr(yaml, 'lo' + 'ad')\n")
    assert python_reach(tmp_path, "pyyaml", ["load"])["outcome"] == "unknown"


def test_method_on_package_object(tmp_path):
    _w(tmp_path, "m.py", "import git\nrepo = git.Repo('.')\nrepo.git.execute(['status'])\n")
    r = python_reach(tmp_path, "gitpython", ["execute"])
    assert r["outcome"] == "called" and r["calls"][0]["path"] == ["module top level"]


def test_hidden_folders_ignored(tmp_path):
    _w(tmp_path, ".agent/skills/x.py", "import yaml\nyaml.load('x')\n")
    assert python_reach(tmp_path, "pyyaml", ["load"])["outcome"] == "not_imported"


def test_js_named_and_aliased_imports(tmp_path):
    _w(tmp_path, "src/a.ts", "import { merge as deepMerge } from 'lodash';\nexport const f = (a, b) => deepMerge(a, b);\n")
    assert js_reach(tmp_path, "lodash", ["merge"])["outcome"] == "called"
    _w(tmp_path, "src/b.ts", "import _ from 'lodash';\n// _.merge is risky\nexport const g = (a) => _.clone(a);\n")
    _w(tmp_path, "src/a.ts", "import { clone } from 'lodash';\nexport const f = (a) => clone(a);\n")
    assert js_reach(tmp_path, "lodash", ["merge"])["outcome"] == "not_called"


def test_js_require_and_test_files_excluded(tmp_path):
    _w(tmp_path, "index.js", "const jwt = require('jsonwebtoken');\nmodule.exports = (t) => jwt.verify(t, 'k');\n")
    _w(tmp_path, "index.test.js", "const jwt = require('jsonwebtoken');\njwt.decode('x');\n")
    assert js_reach(tmp_path, "jsonwebtoken", ["verify"])["outcome"] == "called"
    assert js_reach(tmp_path, "jsonwebtoken", ["decode"])["outcome"] == "not_called"


def test_same_name_on_another_module_is_not_a_call(tmp_path):
    _w(tmp_path, "m.py", "import json\nimport yaml\n\ndef main():\n    return json.load(open('x')), yaml.safe_load('a')\n")
    assert python_reach(tmp_path, "pyyaml", ["load"])["outcome"] == "not_called"


def test_call_check_survives_into_the_card_next_to_the_lockfile_reach_list():
    """Regression: the card already had facts['reach'] (a list of lockfile paths); the call check must not collide."""
    from app.agents.cards.builder import build_cards
    from app.agents.cards.models import Evidence, Finding

    f = Finding(project="p", package="pyyaml", ecosystem="pypi", version="5.0", severity="high", exposure="shipped",
                reach="imported at m.py:1", found="load is unsafe", advisory_ids=["GHSA-1"], action="upgrade pyyaml to 5.4",
                evidence=[Evidence(title="GHSA-1: load is unsafe", url="https://github.com/advisories/GHSA-1", source="osv")],
                call_sites=["m.py:4"], facts={"call_check": {"outcome": "called", "method": "python-ast"},
                                              "reach_path": ["main"], "vulnerable_symbols": ["load"]})
    card = build_cards([f])[0].model_dump()
    assert card["facts"]["call_check"] == {"outcome": "called", "method": "python-ast"}
    assert card["facts"]["reach"] == ["imported at m.py:1"]  # the old list is untouched
