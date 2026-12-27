"""The call check may say "unknown". It may never say "never called" when the function can run."""
import pytest

from app.agents.guardian.reach import reach
from tests.traps import TRAPS

WHAT = {"pypi": ("pypi", "pyyaml", "load"), "git": ("pypi", "gitpython", "clone_from"), "npm": ("npm", "lodash", "template")}


def answer(tmp_path, key, files):
    for rel, text in files.items():
        p = tmp_path / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(text)
    eco, pkg, fn = WHAT[key]
    return reach(tmp_path, eco, pkg, [fn])["outcome"]


@pytest.mark.parametrize("name,truth,key,files", TRAPS, ids=[t[0] for t in TRAPS])
def test_trap(tmp_path, name, truth, key, files):
    got = answer(tmp_path, key, files)
    assert got in (("called", "unknown", "not_imported") if name == "py importlib" else ("called", "unknown")) if truth == "yes" else got == "not_called"


def test_most_real_calls_are_found_not_just_doubted(tmp_path):
    real = [t for t in TRAPS if t[1] == "yes"]
    found = sum(answer(tmp_path / str(i), t[2], t[3]) == "called" for i, t in enumerate(real))
    assert len(TRAPS) == 60 and found >= 0.75 * len(real), f"{found} of {len(real)}"
