# HERMES

## Project companion (v2)

**HERMES reads your projects, watches the outside world for anything that affects them, and answers one question: is it safe to deploy?** The colour of every block is the verdict. "Safe" is only said after a complete check; otherwise the block says "Not checked" and why.

![Today: every project, coloured by verdict](docs/screens/today.png)

### It does the work, not only the warning

Set a project to **Prepare fixes** and HERMES works by itself: it picks the most urgent flaw, tries the fix in a private copy, and has the result waiting.

![Fixes HERMES prepared by itself](docs/screens/ready.png)

1. **Plan.** Reads what happened to earlier fixes, so it does not walk into the same dead end twice.
2. **Try.** Installs the new version, builds, runs your tests, checks every use of the package against the real new version, and compares what your code got back before and after.
3. **No tests? It writes some** (needs an AI key). A test only counts if it passes on your version **and fails when the package is broken on purpose**.
4. **It broke? It repairs**, at most three tries. The AI may propose a small edit. Fixed rules decide the verdict, never the AI.
5. **The Sceptic attacks the result.** Is the old version hidden somewhere? Were tests skipped? Do your tests even use this package?
6. **You press one button.** A local branch appears with exactly the files that were tested. HERMES never merges, never pushes, and never changes a file in your folder.

![One fix, from broken to proved](docs/screens/mission.png)

Coding agents can ask `may_i_install` before adding a package, or be stopped by a hook: see [docs/CODING_AGENTS.md](docs/CODING_AGENTS.md).

The project page shows the one line to change, tests it in a private copy, and then makes a local branch. *(Pictures use sample projects.)*

![Project: the fix, tested](docs/screens/project.png)

![Ask: the answer next to the lines that prove it](docs/screens/ask.png)

```
 Cartographer ─► Scout ─► Guardian ─► Impact Analyst ─► Editor + Critic ─► Visualizer ─► Daily Brief ─► n8n / Telegram
 (what it is)   (fetch)  (risk +     (release notes    (4-line cards,     (ECharts      (≤3 actions)   (morning message,
                          exposure)   vs your code)     no invented #)     specs)                       "Create fix branch")
                                   Matchmaker (projects like yours) ─┘
```

What makes the findings trustworthy:
- **Real versions, real advisories.** Installed or locked versions from PyPI, npm audit, OSV and Maven, never keyword matches. Reads npm, yarn, pnpm, poetry and uv lockfiles. Declared floors are reported separately as "a fresh install could get…".
- **Exposure decides urgency.** A package your shipped code imports outranks one only your test runner uses; build/test-only and demo code never goes above *Plan*. Reading the code never lowers the urgency alone: a test run that used the package must also show that the unsafe function never ran.
- **One fix, one card.** Findings fixed by the same action merge (e.g. one framework bump that fixes several advisories); "no fix released" findings stay separate.
- **Nothing invented.** A rule-based Critic rejects any card with a number that is not in a source field, a percentage, marketing words, or an unresolvable link.
- **Works with zero keys.** Free LLM tiers (Groq, Gemini, NVIDIA, Cerebras, OpenRouter, Ollama) only improve wording and matching, inside a daily budget.

Pages: **Today**, **Projects** (fixes, what it is, packages, three-week history), **Ask** (answers with the lines of code behind them), **Activity** (every fix test, step by step). News, Radar and Claim Court live under **Labs**.

### Run it

```
start.bat                      # API, daemon, UI, n8n if installed
python -m app.doctor           # what works on this machine (sources, providers, n8n)
python -m app.agents.daily     # run the agents now from the terminal
```

Keys are optional: copy `config/llm.env.example` to `config/llm.env`. "Create fix branch" makes a **local** git branch and never pushes. Progress and known limits: `docs/V2_PROGRESS.md`.

## Claim Court

**An agent that audits AI release claims.** Give it "NovaCoder-7B scores 71% on SWE-bench Pro, open weights". It pulls out each checkable claim, gathers evidence from GitHub, Hugging Face, arXiv, Hacker News and its own index, questions every source, and returns a verdict with citations:

`supported` · `overstated` · `contradicted` · `unsupported` · `needs_review`

![Hype Ledger](docs/ledger.png)

### Why this exists

Every week, AI launches come with headline numbers. Many of them don't survive contact with independent testing:
- scores measured with hidden best-of-N sampling or custom harnesses;
- "open weights" that turn out to be gated;
- results on benchmarks already known to be contaminated or broken.

In 2026 even frontier labs stopped reporting SWE-bench Verified after audits found defective tasks. Checking claims is still done by hand, in threads and spreadsheets. HERMES does the first pass automatically and refuses to take the vendor's word as proof.

### How it works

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

### Results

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

### Compared with existing tools

| | Perplexity / ChatGPT search | Feedly AI / HF Papers | Community claim trackers | **HERMES Claim Court** |
|---|---|---|---|---|
| Finds the claim | ✓ | ✓ | manual | ✓ automatic |
| Separates vendor vs independent sources | ✗ | ✗ | ✓ | ✓ enforced in code |
| Checks the artifact (repo, weights, license) | ✗ | partial | manual | ✓ |
| Detects hidden conditions and fragile benchmarks | ✗ | ✗ | manual | ✓ |
| Verdict with verifiable citations | partial | ✗ | ✓ | ✓, with quotes checked for faithfulness |
| Runs offline with local models | ✗ | ✗ | – | ✓ (Ollama or rules) |
| Plugs into agents and automation | ✗ | ✗ | ✗ | ✓ MCP tool, REST, n8n |

### Run it

```bash
pip install -r requirements.txt
python -m pytest -q                       # 140 tests, all offline

# one claim, live evidence, no LLM
python -m app.court "Quark-2 is fully open-source" --subject Quark-2 --github org/quark-2 --llm rules

# with a local model (ollama pull qwen2.5:3b) or Gemini (GEMINI_API_KEY in config/llm.env)
python -m app.court "..." --llm ollama --save

python -m eval.run_eval                   # metrics
python -m app.court.ledger                # docs/index.html from saved verdicts
python -m app.api.server --port 8765    # POST /court/audit, GET /court/verdicts (start.bat runs this)
python -m app.mcp.server                  # MCP tool: audit_claim (Claude Desktop, Cursor, n8n)
```

**Telegram:** HERMES runs its own bot. Put `TELEGRAM_BOT_TOKEN` in `config/llm.env`, restart, send `/start` to the bot and put the number it answers in `TELEGRAM_CHAT_ID`. You get a morning picture of every project, a message when a tested fix is ready, and buttons to test a fix (one message moves along live), read how it was tested, or make a local branch. Write any question in plain words. It answers only your chat and can never merge or push.

**n8n (optional, no keys and no tokens inside):** import from `automation/n8n/` and press Publish.

| Template | What it does |
|---|---|
| `hermes-events.json` | Every HERMES event, sorted, with empty places for Slack, email, Sheets or Jira |
| `hermes-weekly.json` | Sunday report on your phone |
| `hermes-deploy-gate.json` | Your deploy script asks first: 200 to go on, 409 with the reason to stop |
| `hermes-ask.json` | Ask HERMES from a phone shortcut, a form or a chat tool |
| `hype-watch.json` | Tech claims that do not hold up, sent to your phone |

### Layout

```
app/court/     models · llm · tools · agents · graph (LangGraph) · service · ledger · CLI
eval/          gold sets, runner, results
automation/    n8n workflow
app/…          original HERMES ingestion, clustering, FTS index, API, MCP (see below)
```

---

## Intelligence engine

A local-first autonomous technology intelligence, verification, and epistemic tracking engine.

---

## 1. Architecture

```text
    GitHub Repos ──┐
  GitHub Releases ─┤
            arXiv ─┤
      Hacker News ─┤
     Hugging Face ─┼──→ SourceAdapter ──→ Event ──→ Normalize ──→ Dedup ──→ Filter ──→ Rank
         OpenAlex ─┤                                                                     │
         Crossref ─┤                                                                     ▼
   Stack Exchange ─┤                                                              Accepted Events
       RSS / Atom ─┘                                                                     │
                                                                                         ▼
               Cheap Candidate Selection ───→ Direct Identifier Linking (DOI / Repo / ArXiv / HF)
                             │                               │
                             ▼                               ▼
                      Local Embeddings (CPU) ────→ Semantic Similarity (Cosine)
                             │                               │
                             ▼                               ▼
                                     Story Clusters
                                            │
                                            ├──→ Claims Extraction & Fingerprinting
                                            │          │
                                            │          ▼
                                            │    Evidence Classification & Provenance
                                            │          │
                                            │          ▼
                                            │    Independence & Verification Scoring
                                            │          │
                                            │          ▼
                                            │    Technology Maturity Assessment
                                            │
                                            ▼
                                      SQLite + FTS5
                                            │
                                            ▼
                               Top Intelligence Stories & Epistemic Tracking
```

---

## 2. Ingested Source Ecosystems

| Source | Adapter | Source Type | Default Trust | Popularity Metric |
| :--- | :--- | :--- | :--- | :--- |
| **GitHub** | `GitHubAdapter` | `code_repository` | 0.75 (+ stars) | Star count (logarithmic) |
| **GitHub Releases**| `GitHubReleasesAdapter` | `code_repository` | 0.85 | Release tag, repo reference |
| **arXiv** | `ArxivAdapter` | `research_paper` | 0.90 | Recency, DOI cross-reference |
| **Hacker News** | `HackerNewsAdapter` | `discussion` | 0.65 | Score & comment count (log) |
| **Hugging Face** | `HuggingFaceAdapter` | `model_registry` / `dataset_registry` | 0.70 | Downloads (70%) + Likes (30%) |
| **OpenAlex** | `OpenAlexAdapter` | `scholarly_index` | 0.90 | Citation count (logarithmic) |
| **Crossref** | `CrossrefAdapter` | `doi_registry` | 0.95 | References count (logarithmic) |
| **Stack Exchange** | `StackExchangeAdapter` | `developer_community` | 0.65 | Score (60%) + Answers (40%) |
| **RSS / Atom** | `RssAdapter` | `technical_publication` | 0.70 | Recency & publication feed |

---

## 3. Epistemic Verification & Technology Maturity

1. **Deterministic Claim Model:**
   - Structured claims (`Claim`) with stable content fingerprint hashes.
   - Types: `release`, `architecture`, `availability`, `scholarly_identity`, `research_result`, `performance`.
   - Distinguishes artifact facts from self-reported assertions.
2. **Evidence Graph & Provenance:**
   - Deterministic classification (`peer_reviewed_research`, `preprint`, `official_release`, `source_code`, `registry_metadata`, `community_discussion`, `developer_experience`, `technical_blog`, etc.).
   - Full provenance: Claim -> Evidence -> Event -> Source URL.
3. **Independence Scoring & Anti-Echo Penalty:**
   - Detects correlated sources, shared authors, duplicate URLs, and syndicated announcements to prevent echo amplification.
4. **Transparent Verification Scoring:**
   - Quality (35%), Independence (25%), Reproducibility (20%), Diversity (10%), Quantity (10%) minus Contradiction Penalties.
   - Conservative statuses: `unverified`, `weakly_supported`, `supported`, `strongly_supported`, `mixed`, `contradicted`.
5. **Technology Maturity Model:**
   - Stages: `concept`, `research`, `prototype`, `experimental`, `early_adoption`, `production_candidate`, `established`.

---

## 4. CLI Tools & Operational Runtime

```bash
# 1. Main Ingestion & Intelligence Radar
python -m app.main

# 2. Autonomous Background Runtime
python -m app.runtime.runner [--once] [--dry-run] [--job <job_name>]

# 3. Local API Server (FastAPI + Uvicorn)
python -m app.api.server [--port 8765]

# 4. Claims & Evidence Graph Backfill / Audit
python -m app.claims_backfill [--rebuild]
python -m app.claims_audit
python -m app.explain_claim <claim_id>

# 5. Semantic Embedding & Audit
python -m app.semantic_backfill
python -m app.semantic.audit

# 6. Real Production Data Audit
python -m scripts.audit_phase17_real_data

# 7. Frontend Bundle Verification
python -m scripts.verify_bundle_size

# 8. Browser Performance Measurement
python -m scripts.measure_phase17_browser_performance
```

---

## 5. Test Suites & Quality Gates

```bash
# Backend pytest suite
pytest -v

# Frontend unit & integration test suite
node --test frontend/tests/*.test.js

# Playwright End-to-End Suite
pytest tests/test_e2e_playwright.py -vv

# Bundle size verification
python scripts/verify_bundle_size.py

# Real production data audit
python scripts/audit_phase17_real_data.py
```

---

## 6. Safety & Database Immutability Rules

- Never run mutating, migration, or daemon tests against `data/tech_intel.db`.
- Always set `HERMES_DB_PATH` to an isolated temporary database for mutating operations.
- The production database SHA-256 baseline is strictly verified:
  `f2966347f86f9ecd7343683f595f5d48b7fb940324eb5d936716f8899f5d5a77`
