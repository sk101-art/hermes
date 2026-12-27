"""The proof lines on screen are read from the user's files, never made up."""
from app.agents.evidence import change_preview, code_line


def test_code_line_is_real_and_stays_inside_the_project(tmp_path):
    root = tmp_path / "p"
    root.mkdir()
    (root / "a.py").write_text("import os\n\nkey = 'abcdefghijklmnopqrstuvwxyz0123456789'\n")
    (tmp_path / "secret.txt").write_text("no\n")
    assert code_line(root, "a.py:1") == {"file": "a.py", "line": 1, "text": "import os"}
    assert code_line(root, "a.py:3")["text"] == "key = '…'"  # long quoted values may be keys
    for bad in ("a.py:2", "a.py:99", "gone.py:1", "../secret.txt:1", "", None):
        assert code_line(root, bad) is None


def test_change_preview_matches_the_fix_branch(tmp_path):
    (tmp_path / "requirements.txt").write_text("a==1\ngitpython==3.1.46\n")
    ch = change_preview(tmp_path, {"type": "pip-floor", "file": "requirements.txt", "package": "gitpython", "version": "3.2.1"})
    assert ch == {"file": "requirements.txt", "line": 2, "removed": "gitpython==3.1.46", "added": "gitpython>=3.2.1"}
    assert change_preview(tmp_path, {"type": "pip-floor", "file": "requirements.txt", "package": "nope", "version": "1"}) is None
    assert change_preview(tmp_path, None) is None
