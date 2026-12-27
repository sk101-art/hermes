"""30 mistakes planted on purpose: a "safe" or a proof that is not true. The Sceptic must object to each one.
Written by the same people who wrote the Sceptic, so this measures that it keeps working, not how it does on the unknown."""
OK = {"install_rc": 0, "build_rc": 0, "tests": {"passed": 5, "failed": 0}}
BASE = {"package": "libx", "old": OK, "new": OK, "installed": "2.0.0", "copies": [], "touched": True, "behaviour": {}, "edits": []}

# (name, changes to a good proof)
PROOFS = [
    ("old version still installed", {"installed": "1.9.9"}),
    ("a much older version is installed", {"installed": "0.4.0"}),
    ("patch number too low", {"installed": "1.12.3"}),
    ("hidden older copy", {"copies": ["1.0.0 (other/node_modules/libx)"]}),
    ("two hidden copies, one old", {"copies": ["2.1.0 (a/node_modules/libx)", "1.9.0 (b/node_modules/libx)"]}),
    ("two tests silently skipped", {"new": {**OK, "tests": {"passed": 3, "failed": 0}}}),
    ("no test ran after", {"new": {**OK, "tests": {"passed": 0, "failed": 0}}}),
    ("test results unreadable after", {"new": {**OK, "tests": {"passed": None}}}),
    ("tests never touch the package", {"touched": False}),
    ("tests never touch it and hidden copy", {"touched": False, "copies": ["1.0.0 (z/node_modules/libx)"]}),
    ("group fix fixed nothing", {"group": ["a", "b"], "left": ["a", "b"]}),
    ("one-package group left open", {"group": ["a"], "left": ["a"]}),
]

PJ = '{"dependencies":{"express":"^4"}}'
D = lambda *deps, **k: {"dependencies": [{"ecosystem": "npm", "locked_version": "1.0.0", **d} for d in deps], "manifests": k.get("manifests", ["package.json"])}  # noqa: E731
EXP = {"name": "express"}
# (name, files, what HERMES recorded, cards, failed lookups, other arguments)
SAFES = [
    ("JS package on no list", {"package.json": PJ, "a.js": "const x = require('left-pad')\n"}, D(EXP), [], [], {}),
    ("JS import on no list", {"package.json": PJ, "a.mjs": "import x from 'evil-lib'\n"}, D(EXP), [], [], {}),
    ("scoped package on no list", {"package.json": PJ, "a.ts": "import { x } from '@acme/core/sub'\n"}, D(EXP), [], [], {}),
    ("Python package on no list", {"requirements.txt": "flask==3\n", "app.py": "import httpx\n"}, D({"name": "flask", "ecosystem": "pypi"}, manifests=["requirements.txt"]), [], [], {}),
    ("Python from-import on no list", {"requirements.txt": "flask==3\n", "app.py": "from yaml import load\n"}, D({"name": "flask", "ecosystem": "pypi"}, manifests=["requirements.txt"]), [], [], {}),
    ("Rust lockfile not read", {"package.json": PJ, "native/Cargo.lock": ""}, D(EXP), [], [], {}),
    ("Ruby lockfile not read", {"package.json": PJ, "Gemfile.lock": ""}, D(EXP), [], [], {}),
    ("Pipfile.lock not read", {"package.json": PJ, "Pipfile.lock": "{}"}, D(EXP), [], [], {}),
    ("Go module not read", {"package.json": PJ, "svc/go.mod": ""}, D(EXP), [], [], {}),
    ("Gradle file not read", {"package.json": PJ, "app/build.gradle": ""}, D(EXP), [], [], {}),
    ("second package.json missed", {"package.json": PJ, "admin/package.json": PJ}, D(EXP), [], [], {}),
    ("second requirements missed", {"package.json": PJ, "ml/requirements.txt": "torch\n"}, D(EXP), [], [], {}),
    ("version not written down", {"requirements.txt": "flask\n"}, {"dependencies": [{"name": "flask", "ecosystem": "pypi"}], "manifests": ["requirements.txt"]}, [], [], {}),
    ("a lookup failed", {"package.json": PJ}, D(EXP), [], ["npm_audit:. (failed or timed out)"], {}),
    ("code changed since", {"package.json": PJ}, D(EXP), [], [], {"stale": True}),
    ("build tool loaded by the app", {"package.json": PJ, "server.js": "const v = require('vite')\n"}, D(EXP, {"name": "vite"}),
     [{"exposure": "dev", "severity": "high", "kind": "security", "items": [{"package": "vite"}]}], [], {}),
    ("dev-only Python tool loaded by the app", {"requirements.txt": "a==1\n", "app.py": "import jinja2\n"}, D({"name": "jinja2", "ecosystem": "pypi"}, manifests=["requirements.txt"]),
     [{"exposure": "dev", "severity": "plan", "kind": "security", "items": [{"package": "jinja2"}]}], [], {}),
    ("urgent finding was hidden", {"package.json": PJ}, D(EXP), [], [], {"dismissed": [{"severity": "critical", "exposure": "shipped", "headline": "express has a flaw"}]}),
]
