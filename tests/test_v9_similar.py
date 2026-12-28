"""Projects like yours: asked for daily, never lost, and honest about when it last looked."""
from datetime import datetime, timedelta, timezone

import pytest

from app.agents import similar
from app.agents.matchmaker import Candidate
from app.agents.store import AgentStore

NOW = datetime(2026, 12, 28, 9, tzinfo=timezone.utc)
TEXT = "A shared expense tracker for flatmates. Split bills, settle debts, scan receipts and export monthly reports."


def _cand(n, extra=""):
    return Candidate(id=f"gh:a{n}/r{n}", name=f"a{n}/r{n}", url="https://github.com/a/r", source="github", stars=n, pushed_at="2026-12-01",
                     text=f"a{n}/r{n}. Expense tracker to split bills between flatmates and scan receipts {extra}")


def _find(*wanted):
    """The wanted projects between forty that have nothing to do with it, as a real search returns."""
    noise = [Candidate(id=f"gh:n/{i}", name=f"n/{i}", url="u", source="github", text=f"n/{i}. Kernel scheduler number{i} for embedded boards with realtime drivers and firmware loaders") for i in range(40)]
    return lambda q: [_cand(n) for n in wanted] + noise


@pytest.fixture
def st(tmp_path):
    s = AgentStore(tmp_path / "a.db")
    s.save_dossier("p", {"project_name": "p", "summary": TEXT, "dependencies": [], "capabilities": []}, "r")
    yield s
    s.close()


def test_questions_are_real_phrases_and_change_every_day():
    ph = similar.phrases({"project_name": "p", "summary": TEXT})
    assert "expense tracker" in ph and "split bills" in ph
    a, b = (similar.queries({}, NOW + timedelta(days=i), ph) for i in (0, 1))
    assert len(a) == 4 and a != b and any("pushed:>=2026-11-28" in q["q"] for q in a) and any("created:>=" in q["q"] for q in a)


def test_new_finds_are_marked_and_old_ones_stay(st):
    r = similar.refresh(st, "p", ["p"], now=NOW, find=_find(1, 2))
    assert r == {"total": 2, "new": 2, "error": ""}
    assert similar.overview(st, ["p"], NOW)[0]["new"] == 0  # the first batch is not news
    assert not similar.due(st, "p", NOW + timedelta(hours=23)) and similar.due(st, "p", NOW + timedelta(hours=25))
    later = NOW + timedelta(days=1)
    similar.refresh(st, "p", ["p"], now=later, find=_find(3))
    o = similar.overview(st, ["p"], later)[0]
    assert o["new"] == 1 and o["items"][0]["is_new"] and o["items"][0]["full_name"] == "a3/r3" and len(o["items"]) == 3
    assert similar.overview(st, ["p"], later + timedelta(days=8))[0]["new"] == 0


def test_a_failed_search_keeps_everything_and_says_why(st):
    similar.refresh(st, "p", ["p"], now=NOW, find=_find(1))

    def limit(q):
        raise similar.SearchFailed("GitHub's free search limit was reached", 90)
    later = NOW + timedelta(days=2)
    assert similar.refresh(st, "p", ["p"], now=later, find=limit)["error"]
    o = similar.overview(st, ["p"], later)[0]
    assert len(o["items"]) == 1 and "limit" in o["error"] and o["checked_at"] == NOW.isoformat()  # not pretending it looked today
    assert similar.due(st, "p", later + timedelta(minutes=2))  # tries again soon


def test_github_answers_are_understood():
    class R:
        def __init__(self, code, body=None, headers=None):
            self.status_code, self._b, self.headers = code, body or {}, headers or {}

        def json(self):
            return self._b
    item = {"full_name": "a/b", "html_url": "https://github.com/a/b", "description": "d", "topics": ["x"], "stargazers_count": 7, "pushed_at": "2026-12-01T00:00:00Z"}
    assert similar.search({"q": "x", "sort": "stars"}, get=lambda *a, **k: R(200, {"items": [item]}))[0].stars == 7
    for code, word in ((403, "limit"), (401, "refused"), (500, "500")):
        with pytest.raises(similar.SearchFailed, match=word):
            similar.search({"q": "x", "sort": "stars"}, get=lambda *a, code=code, **k: R(code))


def test_the_background_job_takes_one_project_at_a_time(tmp_path, st):
    from app.agents.synchronizer import Synchronizer

    st.save_dossier("q", {"project_name": "q", "summary": TEXT, "dependencies": []}, "r")
    s = Synchronizer.__new__(Synchronizer)
    s.use_network = True
    s.projects_fn, s.now, s.debounce_s = (lambda: [("p", str(tmp_path / "x")), ("q", str(tmp_path / "y"))]), (lambda: NOW), 0
    kinds = [a for a in s.plan(st) if a["kind"] == "similar"]
    assert [a["project"] for a in kinds] == ["p"]
    st.put_fact("p", "similar", computed_at=NOW.isoformat(), next_due=(NOW + timedelta(hours=24)).isoformat())
    assert [a["project"] for a in s.plan(st) if a["kind"] == "similar"] == ["q"]
