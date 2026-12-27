"""The five agents of HERMES Claim Court.

  Extractor      -> turns a release note / tweet / abstract into checkable ClaimSpecs
  Auditor        -> builds the skeptic's checklist for each claim kind
  EvidenceHunter -> calls tools (GitHub, Hugging Face, arXiv, Hacker News, local DB)
  CrossExaminer  -> decides whether each piece of evidence supports, narrows or contradicts
  Judge          -> rules-based verdict + calibrated confidence + cited rationale

Design rule: models propose, code decides. Every LLM output is schema-validated, every
quote must literally appear in its evidence, every citation must point at real evidence,
and the final label comes from transparent rules so it can be audited and evaluated.
"""
from __future__ import annotations

import re
from typing import Any, Dict, List, Optional, Tuple

from app.court.llm import LLM, NoLLM
from app.court.models import (
    ToolCall,
    CheckResult,
    ClaimKind,
    ClaimSpec,
    EvidenceItem,
    ExtractedClaims,
    Label,
    Rationale,
    StanceBatch,
    Verdict,
)
from app.court.tools import EvidenceTools

# ----------------------------------------------------------------------------- vocabulary

BENCHMARKS = [
    "SWE-bench Verified", "SWE-bench Pro", "SWE-bench", "Terminal-Bench", "LiveCodeBench", "HumanEval", "MBPP",
    "MMLU-Pro", "MMLU", "GPQA Diamond", "GPQA", "AIME 2025", "AIME", "GSM8K", "MATH-500", "MATH", "ARC-AGI-2",
    "ARC-AGI", "MMMU", "HLE", "Humanity's Last Exam", "BFCL", "tau-bench", "OSWorld", "GDPval", "LMArena",
]
# Benchmarks whose headline numbers need extra caution (saturated, contaminated or retired).
FRAGILE_BENCHMARKS = {
    "GSM8K": "saturated and widely contaminated",
    "HumanEval": "small and contaminated",
    "MMLU": "saturated; label errors documented",
    "SWE-bench Verified": "retired as a headline coding metric after audits found defective tasks",
}
CONTRADICT_PAT = re.compile(
    r"(could not (?:reproduce|replicate)|failed to (?:reproduce|replicate)|unable to (?:reproduce|replicate)|"
    r"does not hold|did not hold|lower than (?:reported|claimed)|below the (?:reported|claimed)|"
    r"returns 404|cherry-?pick|contaminat\w+ (?:found|detected)|"
    r"inflated|retracted)", re.I)
# "not released / not available" refutes an availability claim, but for a benchmark or speed claim
# it means the result can't be reproduced: a hidden condition (narrows), not a contradiction.
UNAVAILABLE_PAT = re.compile(r"not (?:publicly )?(?:released|available)", re.I)
NARROW_PAT = re.compile(
    r"(only (?:with|when|on|under)|when using|with tool use|with tools|pass@\d+|best-of-\d+|majority vote|"
    r"custom (?:harness|scaffold)|internal (?:harness|eval|evaluation)|high(?:est)? effort|extended thinking|"
    r"subset of|on a subset|gated(?!:\s*false)|non-commercial|research-only|license: none|selected tasks)", re.I)
SUPPORT_PAT = re.compile(
    r"(independently (?:verified|reproduced|confirmed)|we (?:reproduce|replicate)d?|reproduc\w+ the reported|"
    r"matches the reported|consistent with the reported|confirmed the reported|leaderboard (?:shows|lists))", re.I)
OPEN_WORDS = re.compile(
    r"\b(open[- ]weights?|open[- ]source|apache[- ]2\.0|mit licen[cs]e|"
    r"weights (?:are )?released|(?:open\s+)?ungated\s+weights?|openly\s+downloadable|"
    r"(?:publicly\s+)?available\s+on\s+(?:github|hugging\s*face)|weights\s+are\s+(?:publicly\s+)?available)\b",
    re.I,
)


# ----------------------------------------------------------------------------- 1. extractor

EXTRACT_SYS = (
    "You extract CHECKABLE claims about AI systems from text. Only include claims a third party could verify: "
    "benchmark scores, speed/latency numbers, availability (open weights, code, license), head-to-head comparisons, "
    "and broad capability statements. Copy the claim text verbatim. Never invent numbers, benchmarks or repos. "
    "Put stated caveats (harness, tools, effort, subset) into conditions."
)


def extract_claims(text: str, llm: LLM, subject_hint: Optional[str] = None, source_url: Optional[str] = None,
                   artifact_refs: Optional[Dict[str, str]] = None) -> Tuple[List[ClaimSpec], str]:
    """Returns (claims, method). Falls back to rules if the model is absent or invalid."""
    if not isinstance(llm, NoLLM):
        out = llm.structured("extractor", EXTRACT_SYS, f"Subject hint: {subject_hint or 'unknown'}\nText:\n{text}", ExtractedClaims)
        if out and out.claims:
            claims = [_ground_claim(c, text, source_url, artifact_refs) for c in out.claims]
            claims = [c for c in claims if c is not None]
            if claims:
                return claims, "llm"
    return extract_claims_rules(text, subject_hint, source_url, artifact_refs), "rules"


def _ground_claim(c: ClaimSpec, text: str, source_url: Optional[str], refs: Optional[Dict[str, str]]) -> Optional[ClaimSpec]:
    """Reject hallucinated numbers: a claimed value must appear in the source text."""
    if c.value is not None and not _number_in(text, c.value):
        return None
    c.source_url = c.source_url or source_url
    if refs:
        c.artifact_refs = {**refs, **c.artifact_refs}
    return c


def extract_claims_rules(text: str, subject_hint: Optional[str] = None, source_url: Optional[str] = None,
                         artifact_refs: Optional[Dict[str, str]] = None) -> List[ClaimSpec]:
    claims: List[ClaimSpec] = []
    subject = subject_hint or _guess_subject(text) or "unknown system"
    refs = dict(artifact_refs or {})
    for sent in _sentences(text):
        bench = next((b for b in BENCHMARKS if b.lower() in sent.lower()), None)
        pct = re.search(r"(\d{1,3}(?:\.\d+)?)\s?%", sent)
        mult = re.search(r"(\d+(?:\.\d+)?)\s?[x×]\s+(faster|speedup|throughput|cheaper|lower latency|more efficient)", sent, re.I)
        comp = re.search(r"\b(?:beats|outperforms|surpasses|exceeds|tops|matches)\s+([A-Z0-9][\w.\- ]{1,40}?)(?:\s+on\b|[,.]|$)", sent)
        conds = [m.group(0) for m in NARROW_PAT.finditer(sent)]
        if bench and pct:
            claims.append(ClaimSpec(text=sent, kind=ClaimKind.COMPARISON if comp else ClaimKind.BENCHMARK, subject=subject,
                                    benchmark=bench, value=float(pct.group(1)), unit="%", metric="score",
                                    comparator=comp.group(1).strip() if comp else None, conditions=conds,
                                    artifact_refs=refs, source_url=source_url))
        elif mult:
            claims.append(ClaimSpec(text=sent, kind=ClaimKind.PERFORMANCE, subject=subject, metric=mult.group(2).lower(),
                                    value=float(mult.group(1)), unit="x", conditions=conds, artifact_refs=refs, source_url=source_url))
        elif comp:
            claims.append(ClaimSpec(text=sent, kind=ClaimKind.COMPARISON, subject=subject, comparator=comp.group(1).strip(),
                                    benchmark=bench, conditions=conds, artifact_refs=refs, source_url=source_url))
        elif OPEN_WORDS.search(sent):
            claims.append(ClaimSpec(text=sent, kind=ClaimKind.AVAILABILITY, subject=subject, conditions=conds,
                                    artifact_refs=refs, source_url=source_url))
        elif re.search(r"\b(human-level|superhuman|AGI|reasons like|understands|state[- ]of[- ]the[- ]art across)\b", sent, re.I):
            claims.append(ClaimSpec(text=sent, kind=ClaimKind.CAPABILITY, subject=subject, conditions=conds,
                                    artifact_refs=refs, source_url=source_url))
    return claims


# ----------------------------------------------------------------------------- 2. auditor

def build_checklist(claim: ClaimSpec) -> List[CheckResult]:
    """The skeptic's questions. Which ones apply depends on what kind of claim it is."""
    c = [CheckResult(check="provenance", question="Is there evidence from someone other than the vendor?")]
    if claim.kind in (ClaimKind.BENCHMARK, ClaimKind.PERFORMANCE, ClaimKind.COMPARISON):
        c.append(CheckResult(check="replication", question="Has an independent source reproduced the number?"))
        c.append(CheckResult(check="conditions", question="Are harness, tools, effort budget and task subset disclosed?"))
    if claim.kind == ClaimKind.COMPARISON:
        c.append(CheckResult(check="parity", question="Were both systems run under the same setup?"))
    if claim.benchmark:
        c.append(CheckResult(check="benchmark_validity", question=f"Is {claim.benchmark} still a trustworthy measure?"))
    if claim.kind == ClaimKind.AVAILABILITY or claim.artifact_refs:
        c.append(CheckResult(check="artifact", question="Do the code/weights exist publicly under the stated terms?"))
    if claim.kind == ClaimKind.CAPABILITY:
        c.append(CheckResult(check="construct_validity", question="Does narrow benchmark evidence justify a broad capability claim?"))
    return c


# ----------------------------------------------------------------------------- 3. hunter

HUNTER_SYS = (
    "You are an evidence-hunting agent auditing an AI release claim. Each turn, choose ONE tool call that is most "
    "likely to find INDEPENDENT evidence for or against the claim (replications, leaderboards, papers, the actual "
    "repository or model card, critical discussion). Vendor posts prove nothing. Tools: "
    "github_repo(owner/name): repo exists, license, stars. "
    "huggingface_model(owner/name): weights public or gated, license. "
    "arxiv_search(query): papers. hacker_news(query): community discussion. "
    "hermes_db(query): everything HERMES already ingested. finish: stop when evidence is sufficient or searches are "
    "exhausted. find_repo(query) / find_model(query): look up REAL owner/name candidates. Never guess an owner/name: "
    "look it up first, then check it. Never repeat a call. Keep queries short (2-4 words). "
    "Always give a one-line reason."
)
_OWNER_NAME = re.compile(r"^[\w.-]+/[\w.-]+$")


def _dedupe(ev: List[EvidenceItem]) -> List[EvidenceItem]:
    seen, out = set(), []
    for e in ev:
        if e.id not in seen:
            seen.add(e.id)
            out.append(e)
    return out


def _plan_calls(claim: ClaimSpec) -> List[Tuple[str, str]]:
    q = " ".join(x for x in [claim.subject, claim.benchmark or claim.metric or ""] if x)
    return [("arxiv_search", q), ("hacker_news", f"{claim.subject} {claim.benchmark or ''}".strip()), ("hermes_db", q)]


def _run_tool(tools: EvidenceTools, name: str, arg: str) -> List[EvidenceItem]:
    if name == "github_repo":
        return tools.github_repo(arg)
    if name == "huggingface_model":
        return tools.huggingface_model(arg)
    if name == "arxiv_search":
        return tools.arxiv_search(arg, 4)
    if name == "hacker_news":
        return tools.hacker_news(arg, 4)
    if name == "hermes_db":
        return tools.hermes_db(arg, 4)
    return []


def hunt_evidence_agent(claim: ClaimSpec, tools: EvidenceTools, llm: LLM,
                        max_steps: int = 6) -> Tuple[List[EvidenceItem], List[Dict[str, Any]]]:
    """Evidence Hunter as a tool-using agent loop.

    Guards (code decides): the vendor's own artifacts are always checked first; unknown tools,
    malformed owner/name arguments and repeated calls are refused; the step budget is hard;
    if the model never searched for independent evidence, the deterministic plan runs as a
    safety net. Every step is returned as a trace for the UI and audits.
    """
    trace: List[Dict[str, Any]] = []
    ev: List[EvidenceItem] = list(tools.fixture_docs(claim))
    if ev:
        trace.append({"step": 0, "by": "guard", "tool": "fixture_docs", "arg": "", "why": "offline evaluation evidence", "found": len(ev)})
    for kind, tool in (("github", "github_repo"), ("huggingface", "huggingface_model")):
        if kind in claim.artifact_refs:
            got = _run_tool(tools, tool, claim.artifact_refs[kind])
            ev += got
            trace.append({"step": len(trace), "by": "guard", "tool": tool, "arg": claim.artifact_refs[kind],
                          "why": "the vendor points to this artifact, so it is always checked", "found": len(got)})
    if claim.kind == ClaimKind.AVAILABILITY or tools.fixtures:
        return _dedupe(ev)[:24], trace

    done, searched, refusals = set(), False, 0
    if not isinstance(llm, NoLLM):
        for _ in range(max_steps):
            seen_txt = "\n".join(f"- [{e.party}] {e.title}: {e.excerpt[:160]}" for e in _dedupe(ev)[-10:]) or "(nothing yet)"
            steps_txt = "\n".join(
                f"- {t['tool']}({t['arg']}) -> {t['found']} results" + (f": {', '.join(t['leads'])}" if t.get("leads") else "")
                for t in trace) or "(none)"
            call = llm.structured("evidence_hunter", HUNTER_SYS,
                                  f"CLAIM: {claim.text}\nSUBJECT: {claim.subject}\nKIND: {claim.kind.value}\n\n"
                                  f"CALLS SO FAR:\n{steps_txt}\n\nEVIDENCE SO FAR:\n{seen_txt}\n\nNext tool call?", ToolCall)
            if call is None:
                trace.append({"step": len(trace), "by": "guard", "tool": "stop", "arg": "", "why": "model output invalid", "found": 0})
                break
            if call.tool == "finish":
                trace.append({"step": len(trace), "by": "llm", "tool": "finish", "arg": "", "why": call.reason, "found": 0})
                break
            arg = call.arg.strip()
            key = (call.tool, arg.lower())
            if not arg or key in done or (call.tool in ("github_repo", "huggingface_model") and not _OWNER_NAME.match(arg)):
                trace.append({"step": len(trace), "by": "guard", "tool": call.tool, "arg": arg,
                              "why": "refused: repeated, empty or malformed argument", "found": 0})
                refusals += 1
                if refusals >= 2:
                    trace.append({"step": len(trace), "by": "guard", "tool": "stop", "arg": "",
                                  "why": "two refused calls in a row: ending the search", "found": 0})
                    break
                continue
            refusals = 0
            done.add(key)
            why = call.reason.strip() or "(no reason given)"
            if call.tool in ("find_repo", "find_model"):
                leads = (tools.find_repos if call.tool == "find_repo" else tools.find_models)(arg)
                trace.append({"step": len(trace), "by": "llm", "tool": call.tool, "arg": arg, "why": why,
                              "found": len(leads), "leads": leads})
                continue
            got = _run_tool(tools, call.tool, arg)
            note = ""
            if call.tool in ("github_repo", "huggingface_model") and arg.lower() not in {v.lower() for v in claim.artifact_refs.values()}:
                # The vendor never pointed to this artifact; the agent guessed the name. A guessed
                # repo that does not exist proves nothing about the claim, so drop "not found" results.
                kept = [e for e in got if not e.title.endswith(" not found")]
                if len(kept) != len(got):
                    note = " (guessed name not found: not counted as evidence)"
                got = kept
            ev += got
            searched = searched or call.tool in ("arxiv_search", "hacker_news", "hermes_db")
            trace.append({"step": len(trace), "by": "llm", "tool": call.tool, "arg": arg, "why": why + note, "found": len(got)})

    if not searched:
        for tool, arg in _plan_calls(claim):
            if (tool, arg.lower()) in done or not arg:
                continue
            got = _run_tool(tools, tool, arg)
            ev += got
            trace.append({"step": len(trace), "by": "plan", "tool": tool, "arg": arg,
                          "why": "safety net: independent sources must be searched", "found": len(got)})
    return _dedupe(ev)[:24], trace


def hunt_evidence(claim: ClaimSpec, tools: EvidenceTools, llm: LLM) -> List[EvidenceItem]:
    """Backward-compatible wrapper: evidence only."""
    return hunt_evidence_agent(claim, tools, llm)[0]


# ----------------------------------------------------------------------------- 4. cross-examiner

EXAMINE_SYS = (
    "You are a skeptical evidence examiner. For each evidence item decide if it SUPPORTS the claim as stated, "
    "NARROWS it (true only under extra conditions: tools, subsets, effort, gating, license limits), CONTRADICTS it, "
    "or is NEUTRAL (irrelevant or about something else). Quote the exact sentence from the excerpt that justifies "
    "your call; never paraphrase in the quote. If the evidence reports a number for the same metric, give it."
)


def cross_examine(claim: ClaimSpec, evidence: List[EvidenceItem], llm: LLM) -> List[EvidenceItem]:
    ruled = [stance_rules(claim, e) for e in evidence]
    if isinstance(llm, NoLLM) or not evidence:
        return ruled
    listing = "\n".join(f"[{e.id}] ({e.party}, {e.tool}) {e.title}: {e.excerpt[:700]}" for e in evidence)
    out = llm.structured("cross_examiner", EXAMINE_SYS, f"CLAIM: {claim.text}\nSUBJECT: {claim.subject}\n\nEVIDENCE:\n{listing}", StanceBatch)
    if not out:
        return ruled
    by_id = {e.id: e for e in ruled}
    for call in out.calls:
        base = by_id.get(call.evidence_id)
        if base is None:
            continue  # model invented an evidence id: ignore it
        quote_ok = bool(call.quote) and _norm(call.quote) in _norm(base.excerpt)
        if not quote_ok:
            # No verbatim quote, so the model has not shown its reading. Keep the rules' stance
            # untouched (and usable). A bare "neutral" must never erase a rule finding, or a lazy
            # model turns every verdict into "unsupported".
            continue
        if not llm_may_set(claim, base, call):
            continue
        base.stance, base.quote = call.stance, call.quote
        if call.reported_value is not None and _number_in(base.excerpt, call.reported_value):
            base.reported_value = call.reported_value
    return list(by_id.values())


SKEPTICISM = {"neutral": 0, "supports": 1, "narrows": 2, "contradicts": 3}


def llm_may_set(claim: ClaimSpec, base: EvidenceItem, call) -> bool:
    """Override policy for the cross-examiner LLM (models propose, code decides).

    1. Artifact facts (repo exists, gated, license) are decided by code only.
    2. The source must name the subject: a real sentence about something else proves nothing.
    3. Monotonic skepticism: the LLM may make a finding more skeptical, never less.
    4. Moving narrows -> contradicts, or adding new support to a numeric claim, needs a
       number in the source that the code can check against the claim.
    """
    if base.tool in ("github", "huggingface") or base.party == "artifact":
        return False
    if call.stance == "neutral":
        return False  # dropping evidence is never the model's call
    if not _mentions(f"{base.title}. {base.excerpt}. {call.quote}", claim.subject):
        return False  # the source never names the subject: a real sentence about something else
    old, new = SKEPTICISM.get(base.stance, 0), SKEPTICISM.get(call.stance, 0)
    if base.stance != "neutral" and new < old:
        return False
    rv = call.reported_value
    verified = rv is not None and claim.value is not None and _number_in(base.excerpt, rv)
    tol = (1.5 if claim.unit == "%" else 0.1 * claim.value) if claim.value is not None else None
    if base.stance == "narrows" and call.stance == "contradicts":
        return bool(verified and rv < claim.value - tol)
    if call.stance == "supports" and claim.value is not None:
        return bool(verified and abs(rv - claim.value) <= tol)
    if call.stance == "contradicts" and claim.value is not None and base.stance == "neutral":
        return bool(verified and rv < claim.value - tol) or bool(CONTRADICT_PAT.search(call.quote))
    return True


def stance_rules(claim: ClaimSpec, e: EvidenceItem) -> EvidenceItem:
    e = e.model_copy()
    text = f"{e.title}. {e.excerpt}"
    is_artifact = e.tool in ("github", "huggingface") or e.party == "artifact"
    if not _mentions(text, claim.subject) and not is_artifact:
        e.stance = "neutral"
        return e
    if is_artifact:
        return _artifact_stance(claim, e)
    s_con, s_nar, s_sup = _first_sentence(text, CONTRADICT_PAT), _first_sentence(text, NARROW_PAT), _first_sentence(text, SUPPORT_PAT)
    s_unav = _first_sentence(text, UNAVAILABLE_PAT)
    if s_unav:
        if claim.kind == ClaimKind.AVAILABILITY:
            s_con = s_con or s_unav
        else:
            s_nar = s_nar or s_unav
    rv = _reported_value(text, claim)
    if rv is not None and claim.value is not None:
        e.reported_value = rv
        tol = 1.5 if claim.unit == "%" else 0.1 * claim.value
        if rv < claim.value - tol:
            e.stance, e.quote = "contradicts", _sentence_with_number(text, rv)
            return e
        if abs(rv - claim.value) <= tol and not s_con:
            e.stance, e.quote = ("narrows", s_nar) if s_nar else ("supports", _sentence_with_number(text, rv))
            return e
    if s_con:
        e.stance, e.quote = "contradicts", s_con
    elif s_nar:
        e.stance, e.quote = "narrows", s_nar
    elif s_sup:
        e.stance, e.quote = "supports", s_sup
    return e


def _artifact_stance(claim: ClaimSpec, e: EvidenceItem) -> EvidenceItem:
    x = e.excerpt
    missing = re.search(r"returns (?:404|401)|not found|not publicly available", x, re.I)
    if claim.kind != ClaimKind.AVAILABILITY:
        # A repo existing says nothing about whether a score is true. A missing repo
        # does matter: nobody can reproduce the result, so the claim is narrowed.
        if missing:
            e.stance, e.quote = "narrows", _first_sentence(x, re.compile(r"returns (?:404|401)[^.]*", re.I)) or x[:160]
        return e
    if missing:
        e.stance, e.quote = "contradicts", _first_sentence(x, re.compile(r"returns (?:404|401)[^.]*", re.I)) or x[:160]
    elif claim.kind == ClaimKind.AVAILABILITY and (re.search(r"Gated: (?!False\b)\S+|License: (?:none|unspecified|other)", x, re.I)):
        e.stance, e.quote = "narrows", _first_sentence(x, re.compile(r"(Gated: (?!False\b)\S+|License: \S+)", re.I)) or x[:160]
    elif re.search(r"exists|is listed", x):
        e.stance, e.quote = "supports", _first_sentence(x, re.compile(r"(exists|is listed)")) or x[:160]
    return e


# ----------------------------------------------------------------------------- 5. judge

def judge(claim: ClaimSpec, checks: List[CheckResult], evidence: List[EvidenceItem], llm: LLM) -> Verdict:
    usable = [e for e in evidence if e.faithful and e.stance != "neutral" and e.party in ("independent", "artifact")]
    sup = [e for e in usable if e.stance == "supports"]
    con = [e for e in usable if e.stance == "contradicts"]
    nar = [e for e in usable if e.stance == "narrows"]

    _fill_checks(claim, checks, sup, con, nar)

    if con and not sup:
        label = Label.CONTRADICTED
    elif con and sup:
        label = Label.CONTRADICTED if len(con) >= 2 * len(sup) else Label.NEEDS_REVIEW
    elif nar:
        label = Label.OVERSTATED
    elif claim.kind == ClaimKind.CAPABILITY:
        label = Label.OVERSTATED if sup else Label.UNSUPPORTED
    elif sup:
        label = Label.SUPPORTED
    else:
        label = Label.UNSUPPORTED

    # Missing conditions on a benchmark headline is itself a narrowing signal.
    if label == Label.SUPPORTED and claim.benchmark in FRAGILE_BENCHMARKS and not claim.conditions:
        label = Label.OVERSTATED

    # "confidence" is EVIDENCE STRENGTH: how much independent support the verdict stands on.
    # Independent sources weigh 0.2 each, artifact checks 0.1 each. A verdict with no
    # evidence ("unsupported") is weak by definition, so it can never outscore a backed one.
    n_ind = len({e.url or e.id for e in usable if e.party == "independent"})
    n_art = len({e.url or e.id for e in usable if e.party == "artifact"})
    if label == Label.UNSUPPORTED:
        conf = 0.1
    else:
        conf = 0.25 + 0.2 * min(n_ind, 3) + 0.1 * min(n_art, 2)
        if label == Label.NEEDS_REVIEW:
            conf = min(conf, 0.5)
    conf = round(max(0.05, min(0.95, conf)), 2)

    decisive = (con or nar or sup)[:4]
    citations = [e.id for e in decisive]
    rationale = _template_rationale(claim, label, sup, con, nar)
    method = "agent+rules"
    if not isinstance(llm, NoLLM) and decisive:
        listing = "\n".join(f"[{e.id}] {e.stance}: \"{e.quote or e.excerpt[:200]}\"" for e in decisive)
        out = llm.structured(
            "judge",
            "Explain the verdict in 2-3 plain sentences for a non-expert. Cite evidence IDs in brackets. "
            "Do not add facts that are not in the evidence. Do not change the verdict.",
            f"CLAIM: {claim.text}\nVERDICT: {label.value}\nEVIDENCE:\n{listing}",
            Rationale,
        )
        valid_ids = {e.id for e in evidence}
        if out and out.citations and set(out.citations) <= valid_ids:
            rationale, citations, method = out.rationale, out.citations, "agent+llm"
    return Verdict(claim=claim, label=label, confidence=conf, checks=checks, evidence=evidence,
                   citations=citations, rationale=rationale, method=method)


def _fill_checks(claim, checks, sup, con, nar) -> None:
    for c in checks:
        if c.check == "provenance":
            ind = sup + con + nar
            c.status, c.evidence_ids = ("pass" if ind else "fail"), [e.id for e in ind[:3]]
            c.note = f"{len(ind)} independent or artifact sources" if ind else "only the vendor's own statement"
        elif c.check == "replication":
            nums = [e for e in sup + con + nar if e.reported_value is not None]
            if nums:
                bad = [e for e in nums if e.stance == "contradicts"]
                c.status = "fail" if bad else "pass"
                c.evidence_ids = [e.id for e in nums[:3]]
                c.note = ", ".join(f"{e.reported_value:g}" for e in nums[:3]) + f" vs claimed {claim.value:g}" if claim.value is not None else ""
        elif c.check == "conditions":
            c.status = "pass" if claim.conditions else ("fail" if nar else "unknown")
            c.note = "; ".join(claim.conditions) or ("caveats surfaced only by others" if nar else "no caveats stated")
            c.evidence_ids = [e.id for e in nar[:3]]
        elif c.check == "benchmark_validity" and claim.benchmark:
            why = FRAGILE_BENCHMARKS.get(claim.benchmark)
            c.status, c.note = ("fail", why) if why else ("pass", "no known validity problems recorded")
        elif c.check == "artifact":
            art = [e for e in sup + con + nar if e.party == "artifact"]
            if art:
                c.status = "fail" if any(e.stance in ("contradicts", "narrows") for e in art) else "pass"
                c.evidence_ids = [e.id for e in art]
                c.note = art[0].excerpt[:140]
        elif c.check == "construct_validity":
            c.status, c.note = "fail", "broad capability claims cannot be established by a single benchmark"
        elif c.check == "parity":
            c.status = "fail" if nar else "unknown"
            c.note = "setups differ" if nar else "no same-harness comparison found"


def _template_rationale(claim, label, sup, con, nar) -> str:
    cite = lambda xs: " ".join(f"[{e.id}]" for e in xs[:3])  # noqa: E731
    if label == Label.CONTRADICTED:
        return f"Independent evidence contradicts this claim {cite(con)}."
    if label == Label.OVERSTATED:
        why = cite(nar) if nar else "the claim generalises beyond what the evidence measures"
        return f"Holds only under narrower conditions than stated: {why}."
    if label == Label.SUPPORTED:
        return f"Independent sources back the claim as stated {cite(sup)}."
    if label == Label.NEEDS_REVIEW:
        return f"Evidence conflicts: supporting {cite(sup)} vs contradicting {cite(con)}. A human should decide."
    return "No independent evidence or artifact was found; the claim rests on the vendor's word alone."


# ----------------------------------------------------------------------------- text helpers

def _sentences(text: str) -> List[str]:
    return [s.strip() for s in re.split(r"(?<=[.!?])\s+|\n+", text) if len(s.strip()) > 8]


def _first_sentence(text: str, pat: re.Pattern) -> Optional[str]:
    for s in _sentences(text):
        if pat.search(s):
            return s
    return None


def _norm(s: str) -> str:
    return re.sub(r"\s+", " ", s or "").strip().lower()


def _mentions(text: str, subject: str) -> bool:
    toks = [t for t in re.findall(r"[a-z0-9]+", subject.lower()) if len(t) > 1]
    low = text.lower()
    return bool(toks) and all(t in low for t in toks)


def _number_in(text: str, value: float) -> bool:
    for m in re.findall(r"\d+(?:\.\d+)?", text):
        if abs(float(m) - value) < 1e-6:
            return True
    return False


def _reported_value(text: str, claim: ClaimSpec) -> Optional[float]:
    if claim.value is None:
        return None
    unit = r"\s?%" if claim.unit == "%" else r"\s?[x×]"
    anchor = (claim.benchmark or claim.metric or "").lower()
    quoting = re.compile(r"\b(reported|claimed|claims|advertised|announced|vendor)\b", re.I)
    own, quoted = [], []
    for s in _sentences(text):
        if anchor and anchor.split()[0] not in s.lower():
            continue
        for m in re.finditer(r"(\d{1,3}(?:\.\d+)?)" + unit, s):
            v = float(m.group(1))
            # A number inside "could not reproduce the reported 71.2%" is the vendor's figure
            # being quoted, not this source's own measurement.
            (quoted if quoting.search(s) and abs(v - claim.value) < 1e-6 else own).append(v)
    if own:
        return own[0]
    return quoted[0] if quoted else None


def _sentence_with_number(text: str, v: float) -> Optional[str]:
    for s in _sentences(text):
        if _number_in(s, v):
            return s
    return None


SUBJECT_STOPWORDS = {
    "this", "that", "these", "those", "it", "its", "we", "our", "they", "their", "there", "here", "which", "what",
    "across", "the", "a", "an", "in", "on", "for", "with", "when", "while", "within", "using", "unlike", "compared",
    "overall", "finally", "however", "moreover", "additionally", "specifically", "experiments", "results", "evaluation",
    "our method", "the model", "the system", "this paper", "this work", "each", "all", "both", "most", "many", "some",
}


def _guess_subject(text: str) -> Optional[str]:
    m = _guess_subject_raw(text)
    if not m or m.lower() in SUBJECT_STOPWORDS or m.split()[0].lower() in SUBJECT_STOPWORDS:
        return None  # a sentence opener ("This", "Across", "It"), not a system name
    return m


def _guess_subject_raw(text: str) -> Optional[str]:
    m = re.search(r"\b([A-Z][\w.\-]*(?:[ -][A-Z0-9][\w.\-]*){0,3})\b(?=\s+(?:scores|scored|achieves|achieved|beats|outperforms|surpasses|matches|is|are|runs|reaches|gets|hits|posts|delivers|released|releases|ships|launches|launched|now|weights|goes))", text)
    return m.group(1) if m else None
