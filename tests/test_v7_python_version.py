"""HERMES must run on Python 3.11 (the version on the user's machine and in CI), whatever runs the tests."""
import io
import re
import sys
import tokenize
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
FILES = sorted([*(ROOT / "app").rglob("*.py"), *(ROOT / "eval").rglob("*.py"), *(ROOT / "scripts").rglob("*.py")])


def _reused_quote(src: str):
    """Lines with an f-string that reuses its own quote inside {...}: fine on 3.12+, a SyntaxError on 3.11."""
    if sys.version_info < (3, 12):
        compile(src, "x", "exec")  # an old Python finds it by itself
        return []
    bad, stack = [], []
    for t in tokenize.generate_tokens(io.StringIO(src).readline):
        if t.type == tokenize.FSTRING_START:
            q = re.sub(r"^[A-Za-z]*", "", t.string)
            if q in stack:
                bad.append(t.start[0])
            stack.append(q)
        elif t.type == tokenize.FSTRING_END:
            stack.pop()
        elif t.type == tokenize.STRING and stack and re.sub(r"^[A-Za-z]*", "", t.string).startswith(stack[-1]):
            bad.append(t.start[0])
    return bad


@pytest.mark.parametrize("sample,ok", [("f'{\"a\"}'\n", True), ("x = f\"{'' if 1 else 's'}\"\n", True), ('f"{"a"}"\n', False)])
def test_the_check_itself(sample, ok):
    try:
        found = _reused_quote(sample)
    except SyntaxError:
        found = [1]
    assert (not found) is ok


def test_every_file_runs_on_python_3_11():
    problems = {str(p.relative_to(ROOT)): b for p in FILES if (b := _reused_quote(p.read_text(encoding="utf-8-sig")))}
    assert not problems, f"These lines need Python 3.12: {problems}"
