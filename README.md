# HERMES Claim Court

**An agent that audits AI release claims.** Give it "NovaCoder-7B scores 71% on SWE-bench Pro, open weights". It pulls out each checkable claim, gathers evidence from GitHub, Hugging Face, arXiv, Hacker News and its own index, questions every source, and returns a verdict with citations:

`supported` · `overstated` · `contradicted` · `unsupported` · `needs_review`

![Hype Ledger](docs/ledger.png)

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

The eval set has 24 labelled cases in two splits: 12 dev and 12 held-out. The held-out split uses different wording, numbers and traps. All models are fictional, so no real vendor is mislabelled.

| System | Dev macro-F1 | Held-out macro-F1 | Bad claims passed as "supported" | Citation faithfulness |
|---|---|---|---|---|
| HERMES v1 (substring "supports") | 0.27 | 0.29 | 80% / 78% | – |
| **Claim Court (rules)** | **1.00** | **1.00** | **0%** | **100%** |

Reproduce with `python -m eval.run_eval`; use `--llm ollama` to score the LLM-assisted path.

> **Honest caveat:** 24 cases written by the same author who wrote the rules is a sanity check, not a benchmark. The next step is a set of real, publicly disputed claims labelled by someone else.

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
python -m pytest -q                       # 140 tests, all offline

# one claim, live evidence, no LLM
python -m app.court "Quark-2 is fully open-source" --subject Quark-2 --github org/quark-2 --llm rules

# with a local model (ollama pull qwen2.5:3b) or Gemini (GEMINI_API_KEY in config/llm.env)
python -m app.court "..." --llm ollama --save

python -m eval.run_eval                   # metrics
python -m app.court.ledger                # docs/index.html from saved verdicts
uvicorn app.api.server:app --port 8000    # POST /court/audit, GET /court/verdicts
python -m app.mcp.server                  # MCP tool: audit_claim (Claude Desktop, Cursor, n8n)
```

**n8n:** import `automation/n8n/hype-watch.json`. Every 6 hours, or on webhook, it fetches new launch posts, sends each to `/court/audit`, and posts a Telegram alert when a claim is overstated or contradicted. Set `HERMES_URL` and `TELEGRAM_CHAT_ID`.

## Layout

```
app/court/     models · llm · tools · agents · graph (LangGraph) · service · ledger · CLI
eval/          gold sets, runner, results
automation/    n8n workflow
app/…          original HERMES ingestion, clustering, FTS index, API, MCP (see docs/LEGACY_README.md)
```
