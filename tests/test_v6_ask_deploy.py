"""Deploy verdict rule and Ask: instant verdict-first rules answer, about-HERMES, AI only when its sources check out."""
from app.agents.ask import about_hermes, ask, ask_ai, ask_rules
from app.agents.status import deploy_status
from app.agents.store import AgentStore


def _c(i, sev, exp="shipped", call="", kind="security", pkg="gitpython"):
    facts = {"call_check": {"outcome": call}} if call else {}
    return {"id": i, "project": "p", "kind": kind, "severity": sev, "exposure": exp, "headline": f"{pkg} has a known security hole",
            "items": [{"package": pkg}], "facts": facts, "call_sites": ["api.py:6"] if call == "called" else [],
            "do_this": f"Update {pkg} to 9.9 or newer: pip install -U '{pkg}>=9.9'", "your_project": "y", "found": "f", "why_it_matters": "w",
            "evidence": [], "effort": "~5 min"}


def test_deploy_rule():
    assert deploy_status([_c("a", "critical", call="called")])["word"] == "Fix before deploy"
    assert "api.py:6" in deploy_status([_c("a", "critical", call="called")])["reason"]
    assert deploy_status([_c("a", "high", call="unknown")])["word"] == "Fix before deploy"
    assert deploy_status([_c("a", "high", call="not_called")])["word"] == "Fix before deploy"  # one witness is not enough
    assert deploy_status([_c("a", "high", call="not_called")], {"a": {"witness": {"agrees": True}}})["word"] == "Caution"
    assert deploy_status([_c("a", "critical", exp="dev")])["word"] == "Safe to deploy"  # build tools never block
    assert deploy_status([_c("a", "plan")])["word"] == "Caution"
    assert deploy_status([_c("a", "fyi")])["word"] == "Safe to deploy"
    assert deploy_status([_c("a", "plan", exp="dev")], {})["reason"].endswith("1 note about build tools")
    assert deploy_status([_c("a", "fyi")], {"a": {"verdict": "Breaks tests"}})["word"] == "Caution"


def _store(tmp_path, cards):
    st = AgentStore(tmp_path / "a.db")
    st.save_dossier("forex", {"summary": "Forecasts currency moves."}, "b")
    st.save_dossier("ascel", {"summary": "A skills app."}, "b")
    for proj, cs in cards.items():
        st.save_cards(proj, "b", [dict(c, project=proj) for c in cs])
    return st


def test_rules_answer_leads_with_a_verdict(tmp_path):
    st = _store(tmp_path, {"forex": [_c("f1", "plan", exp="dev", pkg="pytest")], "ascel": [_c("a1", "critical", call="called")]})
    a = ask_rules(st, "Is ascel safe to deploy?")
    assert a["answer"].splitlines()[0] == "Not safe to deploy yet: 1 urgent problem in ascel." and a["deploy"]["word"] == "Fix before deploy"
    f = ask_rules(st, "what is wrong with forex?")
    assert f["answer"].splitlines()[0] == "Nothing urgent in forex. 1 build-tool package has a low-risk warning."
    assert "###" not in f["answer"] and "[" not in f["answer"].splitlines()[0]
    st.close()


def test_about_hermes_never_goes_to_the_ai(tmp_path):
    st = _store(tmp_path, {})
    for q in ("who are you", "Help", "what can you do?", "hi"):
        assert ask_rules(st, q).get("about")
    called = []

    class C:
        def available(self):
            return True

        def structured(self, *a, **k):
            called.append(1)
            return None, ""
    res, why = ask_ai(st, "who are you", C())
    assert res is None and "HERMES itself" in why and not called
    assert "Which project needs attention most?" in about_hermes()["answer"]
    st.close()


def test_ai_answer_used_only_when_every_source_exists(tmp_path):
    from app.agents.ask import Answer

    st = _store(tmp_path, {"ascel": [_c("a1", "critical", call="called")]})

    class C:
        def __init__(self, ids):
            self.ids = ids

        def available(self):
            return True

        def structured(self, task, prompt, model, **k):
            assert "Fix before deploy" in prompt  # the rule verdict is handed to the AI to repeat
            return Answer(answer="No. Update gitpython first.", cited_ids=self.ids), "gemini"
    good, _ = ask_ai(st, "Is ascel safe to deploy?", C(["a1"]))
    assert good and good["produced_by"] == "gemini"
    bad, why = ask_ai(st, "Is ascel safe to deploy?", C(["made-up"]))
    assert bad is None and "does not exist" in why
    fallback = ask(st, "Is ascel safe to deploy?", client=C(["made-up"]))
    assert fallback["produced_by"] == "rules" and "does not exist" in fallback["ai_skipped"]
    st.close()


def test_big_merged_card_is_written_around_one_action():
    from app.agents.cards.builder import build_cards
    from app.agents.cards.models import Evidence, Finding

    fs = [Finding(project="p", package=f"pkg{i}", ecosystem="npm", version=f"1.0.{i}", severity="plan", exposure="dev",
                  reach=f"dev: devDependencies -> vite -> pkg{i}", found="bug", advisory_ids=[f"GHSA-{i}"], action="run `npm audit fix`",
                  evidence=[Evidence(title=f"GHSA-{i}: bug", url=f"https://github.com/advisories/GHSA-{i}", source="npm audit")])
          for i in range(22)]
    c = build_cards(fs)[0].model_dump()
    assert c["headline"] == "Run npm audit fix: updates 22 packages your build tools use"
    assert "and 19 more" in c["your_project"] and "->" not in c["your_project"]
    major = Finding(project="p", package="next", ecosystem="npm", version="15.0.0", severity="high", exposure="shipped",
                    found="bug", advisory_ids=["GHSA-z"], action="upgrade next to 16.1.0 (major upgrade: test before deploying)", crosses_major=True,
                    evidence=[Evidence(title="GHSA-z: bug", url="https://github.com/advisories/GHSA-z", source="npm")])
    m = build_cards([major])[0].model_dump()
    assert "major upgrade" not in m["do_this"] and m["do_this"].startswith("Update next to 16.1.0 or newer")
    assert m["facts"]["crosses_major"] and m["facts"]["upgrade_risk"].startswith("Big version jump")
