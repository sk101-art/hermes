"""LangGraph wiring for one claim's trial.

   plan ──► hunt ──► examine ──► judge ──► (needs_review? ─► human gate) ──► END

State is checkpointed, so a trial interrupted at the human gate can be resumed later
with the reviewer's decision (`resume_with_decision`).
"""
from __future__ import annotations

from typing import Any, Dict, List, Optional, TypedDict

from langgraph.checkpoint.memory import MemorySaver
from langgraph.graph import END, START, StateGraph
from langgraph.types import Command, interrupt

from app.court import agents
from app.court.llm import LLM
from app.court.models import CheckResult, ClaimSpec, EvidenceItem, Label, Verdict
from app.court.tools import EvidenceTools


class TrialState(TypedDict, total=False):
    claim: ClaimSpec
    checks: List[CheckResult]
    evidence: List[EvidenceItem]
    tool_trace: List[Dict[str, Any]]
    verdict: Verdict
    human_decision: Optional[str]
    trace: List[str]


def build_trial_graph(llm: LLM, tools: EvidenceTools, human_review: bool = False, checkpointer: Any = None):
    def plan(s: TrialState) -> TrialState:
        return {"checks": agents.build_checklist(s["claim"]), "trace": ["plan"]}

    def hunt(s: TrialState) -> TrialState:
        ev, steps = agents.hunt_evidence_agent(s["claim"], tools, llm)
        return {"evidence": ev, "tool_trace": steps, "trace": s["trace"] + [f"hunt:{len(ev)}:{len(steps)}steps"]}

    def examine(s: TrialState) -> TrialState:
        ev = agents.cross_examine(s["claim"], s["evidence"], llm)
        return {"evidence": ev, "trace": s["trace"] + ["examine"]}

    def decide(s: TrialState) -> TrialState:
        v = agents.judge(s["claim"], s["checks"], s["evidence"], llm)
        v = v.model_copy(update={"tool_trace": s.get("tool_trace", [])})
        return {"verdict": v, "trace": s["trace"] + [f"judge:{v.label.value}"]}

    def gate(s: TrialState) -> TrialState:
        v = s["verdict"]
        decision = interrupt({
            "question": "Evidence conflicts. Choose a label.",
            "claim": v.claim.text,
            "options": [l.value for l in Label if l != Label.NEEDS_REVIEW],
            "evidence": [{"id": e.id, "stance": e.stance, "quote": e.quote} for e in v.evidence if e.stance != "neutral"],
        })
        if decision in {l.value for l in Label}:
            v = v.model_copy(update={"label": Label(decision), "rationale": v.rationale + f" Reviewer decided: {decision}."})
        return {"verdict": v, "human_decision": decision, "trace": s["trace"] + [f"human:{decision}"]}

    def route(s: TrialState) -> str:
        return "gate" if human_review and s["verdict"].label == Label.NEEDS_REVIEW else END

    g = StateGraph(TrialState)
    g.add_node("plan", plan)
    g.add_node("hunt", hunt)
    g.add_node("examine", examine)
    g.add_node("judge", decide)
    g.add_node("gate", gate)
    g.add_edge(START, "plan")
    g.add_edge("plan", "hunt")
    g.add_edge("hunt", "examine")
    g.add_edge("examine", "judge")
    g.add_conditional_edges("judge", route, {"gate": "gate", END: END})
    g.add_edge("gate", END)
    return g.compile(checkpointer=checkpointer or MemorySaver())


def run_trial(claim: ClaimSpec, llm: LLM, tools: EvidenceTools, human_review: bool = False,
              thread_id: str = "trial", graph: Any = None) -> Dict[str, Any]:
    graph = graph or build_trial_graph(llm, tools, human_review)
    cfg = {"configurable": {"thread_id": thread_id}}
    out = graph.invoke({"claim": claim, "trace": []}, cfg)
    pending = out.get("__interrupt__")
    return {"verdict": out.get("verdict"), "trace": out.get("trace", []), "pending_review": bool(pending), "graph": graph, "config": cfg}


def resume_with_decision(graph: Any, config: Dict[str, Any], decision: str) -> Verdict:
    out = graph.invoke(Command(resume=decision), config)
    return out["verdict"]
