"""Universal honesty rules: clean text, version-scoped advisories, no tool-folder alarms, one count rule, Ask routing."""
from app.agents.ask import ask, named_project
from app.agents.cards.builder import humane_action
from app.agents.daily import heat_row
from app.agents.guardian.analyzer import already_fixed
from app.agents.guardian.checks import _walk
from app.agents.store import AgentStore
from app.agents.text import plain, short


def test_plain_and_short_never_show_markdown_or_cut_words():
    raw = "### Summary GitPython blocks `--upload-pack` by default, but the **equivalent** kwargs bypass the check entirely."
    p = plain(raw)
    assert "#" not in p and "`" not in p and "**" not in p and p.startswith("GitPython")
    s = short(raw, 60)
    assert len(s) <= 61 and (s.endswith("…") or s.endswith("."))
    assert not s[:-1].endswith(("bypas", "chec"))


def test_already_fixed_drops_advisories_your_version_contains():
    assert already_fixed(["3.1.30"], "3.1.46")
    assert already_fixed(["2.9.9", "3.1.40"], "3.1.46")
    assert not already_fixed(["3.1.50"], "3.1.46")
    assert not already_fixed([], "3.1.46") and not already_fixed(["1.0"], None)


def test_hidden_tool_folders_are_never_scanned_as_the_app(tmp_path):
    (tmp_path / ".agent" / "skills").mkdir(parents=True)
    (tmp_path / ".agent" / "skills" / "x.py").write_text("import PIL\n")
    (tmp_path / "app.py").write_text("import os\n")
    found = [str(p) for p in _walk(tmp_path, (".py",))] if _walk.__code__.co_argcount == 2 else []
    assert not any(".agent" in f for f in found)


def test_heat_counts_match_the_rating():
    cards = [{"kind": "security", "severity": "plan", "exposure": "dev", "id": "a", "headline": "h", "do_this": "d"},
             {"kind": "security", "severity": "plan", "exposure": "dev", "id": "b", "headline": "h", "do_this": "d"}]
    row = heat_row("p", cards, {})
    assert row["security"] == "ok" and row["counts"]["security"] == 0 and row["counts"]["dev"]["security"] == 2


def test_humane_action():
    assert humane_action("upgrade gitpython to >=3.2.1", "pypi") == 'Update gitpython to 3.2.1 or newer: pip install -U "gitpython>=3.2.1"'
    assert humane_action("upgrade next to 16.5.3", "npm").startswith("Update next to 16.5.3 or newer: npm install next@16.5.3")
    assert humane_action("no fix released: pin, isolate, or replace") == "no fix released: pin, isolate, or replace"


def test_ask_answers_about_the_project_you_named(tmp_path):
    st = AgentStore(tmp_path / "a.db")
    st.save_dossier("forex", {"summary": "Forecasts how far currency pairs move."}, "b")
    st.save_dossier("ascel - Copy", {"summary": "A skill orchestrator."}, "b")
    assert named_project(st, "what is wrong with forex project?") == "forex"
    assert named_project(st, "is ascel safe?") == "ascel - Copy"
    res = ask(st, "what is wrong with forex project?")
    assert res["answer"].startswith("forex") and "ascel" not in res["answer"]
    assert "nothing wrong" in res["answer"]
    st.close()
