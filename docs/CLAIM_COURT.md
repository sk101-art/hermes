# Claim Court

**An agent that audits AI release claims.** Give it "NovaCoder-7B scores 71% on SWE-bench Pro, open weights". It pulls out each checkable claim, gathers evidence from GitHub, Hugging Face, arXiv, Hacker News and its own index, questions every source, and returns a verdict with citations:

`supported` · `overstated` · `contradicted` · `unsupported` · `needs_review`

![Hype Ledger](ledger.png)

## Why this exists

Every week, AI launches come with headline numbers. Many of them don't survive contact with independent testing:
- scores measured with hidden best-of-N sampling or custom harnesses;
- "open weights" that turn out to be gated;
- results on benchmarks already known to be contaminated or broken.

In 2026 even frontier labs stopped reporting SWE-bench Verified after audits found defective tasks. Checking claims is still done by hand, in threads and spreadsheets. HERMES does the first pass automatically and refuses to take the vendor's word as proof.

## How it works

```
 announcement ─► Extractor ─► Auditor ─► Evidence Hunter ─► Cross-Examiner ─► Judge ─► (Human gate) ─► Ledger
                 (claims)     (checklist)  (tool use)        (stance + quote)   (verdict)  (LangGraph interrupt)
```

| Agent | Job | Guardrail |
|---|---|---|
| Extractor | Splits text into typed claims: benchmark, performance, availability, comparison, capability | Every number must appear in the source text, or the claim is dropped |
| Auditor | Skeptic checklist: provenance, replication, hidden conditions, budget parity, benchmark validity, artifact, construct validity | Deterministic |
| Evidence Hunter | GitHub, Hugging Face, arXiv, HN Algolia and the HERMES FTS index | Errors and rate limits produce *no* evidence, never "exists" |
| Cross-Examiner | Labels each source supports, contradicts, narrows or neutral | LLM quotes must appear word for word in the source; invented evidence IDs are discarded |
| Judge | Turns the evidence into a label and a confidence score | Vendor sources never count; LLM rationales must cite real IDs only |

The rule throughout is **models propose, code decides**. The LLM (Ollama locally, or Gemini) helps read messy text, but every output passes Pydantic validation and faithfulness checks. With `--llm rules` the whole graph runs with no model at all.

## Results

**Headline result — real-world split (n=20):** `eval/gold_real.jsonl` contains 20 real, publicly documented AI release claims drawn from Hugging Face model cards, GitHub availability, official leaderboards, and independent evaluations. All labels were written from the sources *before* running the tool.

| System | Real (n=20) acc | Real macro-F1 | Real false-supported | Citation faithfulness | `llm_overrides` |
|---|---|---|---|---|---|
| HERMES v1 (substring "supports") | 0.45 | 0.17 | 82% | – | – |
| **Claim Court (rules)** | **0.75** | **0.65** | **0%** | **100%** | – |
| **Claim Court (`ollama:qwen2.5:3b`)** | **0.75** | **0.65** | **0%** | **100%** | **0** |

**Synthetic sanity check (n=24: 12 dev, 12 held-out):**

| System | Dev macro-F1 | Held-out macro-F1 | False-supported (dev / held-out) | Citation faithfulness | `llm_overrides` |
|---|---|---|---|---|---|
| HERMES v1 (substring "supports") | 0.27 | 0.29 | 80% / 78% | – | – |
| **Claim Court (rules)** | **1.00** | **1.00** | **0% / 0%** | **100%** | – |
| **Claim Court (`ollama:qwen2.5:3b`)** | **1.00** | **1.00** | **0% / 0%** | **100%** | **0** |

Reproduce with `python -m eval.run_eval`; use `--llm ollama` to score the LLM-assisted path. Results are saved to `eval/results/eval_rules.json` and `eval/results/eval_ollama.json`.

> **Honest caveat:** The 24 synthetic cases are a sanity check written by the same author as the rules, not a benchmark. On the 20 real-world claims, `ollama:qwen2.5:3b` recorded **`llm_overrides: 0`** across all three splits — it **matched but did not improve on rules mode** on this set (both achieved **0.75 accuracy / 0.65 macro-F1**, **0% false-supported rate**, and **100% citation faithfulness**; errors are conservative: `overstated->unsupported`, `supported->overstated`, `supported->unsupported`).

## Compared with existing tools

| | Perplexity / ChatGPT search | Feedly AI / HF Papers | Community claim trackers | **HERMES Claim Court** |
|---|---|---|---|---|
| Finds the claim | ✓ | ✓ | manual | ✓ automatic |
| Separates vendor vs independent sources | ✗ | ✗ | ✓ | ✓ enforced in code |
| Checks the artifact (repo, weights, license) | ✗ | partial | manual | ✓ |
| Detects hidden conditions and fragile benchmarks | ✗ | ✗ | manual | ✓ |
| Verdict with verifiable citations | partial | ✗ | ✓ | ✓, with quotes checked for faithfulness |
| Runs offline with local models | ✗ | ✗ | – | ✓ (Ollama or rules) |
| Plugs into agents and automation | ✗ | ✗ | ✗ | ✓ MCP tool, REST, n8n |

## Run it

```bash
pip install -r requirements.txt
python -m pytest -q                       # all offline

# one claim, live evidence, no LLM
python -m app.court "Quark-2 is fully open-source" --subject Quark-2 --github org/quark-2 --llm rules

# with a local model (ollama pull qwen2.5:3b) or Gemini (GEMINI_API_KEY in config/llm.env)
python -m app.court "..." --llm ollama --save

python -m eval.run_eval                   # metrics
python -m app.court.ledger                # docs/index.html from saved verdicts
python -m app.api.server --port 8765    # POST /court/audit, GET /court/verdicts (start.bat runs this)
python -m app.mcp.server                  # MCP tool: audit_claim (Claude Desktop, Cursor, n8n)
```

## Layout

```
app/court/     models · llm · tools · agents · graph (LangGraph) · service · ledger · CLI
eval/          gold sets, runner, results
automation/    n8n workflow
app/…          original HERMES ingestion, clustering, FTS index, API, MCP (see below)
```
