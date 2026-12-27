# HERMES v3: agent upgrades + the Synchronizer (binding plan)

Date: 2026-12-27 · Builds on `docs/HERMES_V2_BUILD.md` (v2 is done; see `docs/V2_PROGRESS.md`).
Rules carried over: general engine code only, your projects are read-only, free tiers only, keys optional,
every number on screen has a rating word, every claim has evidence.

---

## 1. What we measured (real data, 2026-12-27)

| Measure | daemon | CivicPulse | What it means |
|---|---|---|---|
| Alerts a traditional scanner raises (`npm audit`, Dependabot-style, one per package) | 2 | **36** (20 critical/high) | the noise people learn to ignore |
| HERMES urgent cards (critical/high, shipped code) | 1 | **3** | what HERMES asks you to do today |
| Alerts only reachable from build/test tools | 0 of 2 | **25 of 36** | removed from "urgent" by the lockfile reachability rule |
| Advisory titles that name a function | 1 of 4 | **19 of 134** | the "vulnerable function not called" rule can only fire on ~14% of advisories today |
| Capability lines readable by a non-developer (raw scan) | 38% | 50% | before the Interpreter |
| Feature names readable (Interpreter, rules only, no LLM) | 93% | 100% | after the Interpreter |

Script: `eval/sim/measure.py`. Readable = no file paths, underscores,
code identifiers or brackets in the name.

## 2. Synchronisation simulation (30 days, 5 projects, 20 seeds)

| Policy | Code changes visible after | New advisory visible after | External requests / day | LLM calls / day |
|---|---|---|---|---|
| Manual Sync (about every 3 days) | 55 h · Poor | 53 h · Poor | 108 | 2 |
| **Daily 07:15 run (HERMES v2 today)** | 16 h · Fair | 12 h · Fair | 325 | 6 |
| Naive event-driven (full rerun on every change) | 0 h | 0.5 h | **7,966** (breaks free limits) | 5 |
| **Synchronizer (proposed)** | **2 min · Excellent** | **2.2 h · Good** | **132** (59% fewer than today) | **1** |

Model: commits Poisson 0.8/day/project (20% touch a manifest), advisories 0.15/day/project; full run = 65
requests; conditional poll = 1; incremental re-scan = 3. Script: `eval/sim/sync_sim.py`. The win comes from
three ideas the literature has already proven elsewhere: **early cutoff** (re-run only what an input change
actually affects, as in Salsa and build systems), **conditional requests** (ETag/304 instead of refetching),
and **risk tiered cadence** (check what you ship more often than what you don't).

---

## 3. The tenth agent: Synchronizer

**Job:** keep every page true without anyone pressing Sync. It owns *when* each agent runs and *what* it re-runs.

### 3.1 Design

1. **Dependency graph of facts (not of agents).** Every stored artifact records the inputs it was computed from
   and their hashes: `dossier ← (file tree hash, manifest hashes, README hash)`, `features ← dossier.capabilities
   hash`, `security cards ← (lockfile hash, advisory-set ETag)`, `freshness ← registry ETag`, `matches ←
   (features hash, candidate pool hash)`, `charts ← cards hash`. A change marks only its dependents dirty.
2. **Early cutoff.** After a dirty node recomputes, if its output hash is unchanged, propagation stops. Example: a
   commit that edits a component's styling changes the file tree hash, re-runs the Cartographer (local, 0
   requests), produces the same capabilities hash, so the Interpreter, Matchmaker and LLM are never called.
3. **Triggers (all automatic):**
   - *Local files*: a file watcher on each registered folder (`watchdog`; polling fallback every 60 s), debounced
     2 minutes after the last save, ignoring `.git`, `node_modules`, build output.
   - *Git*: new commit or branch switch (HEAD hash change) → same path as files, flagged "new commit".
   - *Advisories*: OSV querybatch with the project's exact versions; cached with ETag. Cadence by risk tier:
     hourly for packages that ship in a critical/high card or appear in CISA KEV, every 6 h for other shipped
     packages, daily for build/test-only packages.
   - *Registries and Scorecard*: daily, conditional requests; licenses only when a version changes.
   - *Wake-up catch-up*: on laptop resume or `start.bat`, anything whose time budget expired runs first (already
     done for the daily job; extend to every node).
4. **Freshness budgets per page**, shown as words: Daily Brief must be ≤ 6 h old ("Fresh"), dependency map ≤ 24 h,
   radar ≤ 7 days. A page past its budget shows "Updating…" and the Synchronizer prioritises it.
5. **Push to the UI.** A server-sent events stream (`/v2/events`) announces "CivicPulse security updated"; open
   pages re-fetch only the changed part. No manual refresh, no full reloads.
6. **Budget governor.** Before scheduling, it checks the free quotas (LLM requests and tokens, GitHub 5,000/h,
   OSV fair use). If a run would exceed 80% of a quota, it defers low-priority nodes (radar, matches) and says so.
7. **Self-healing.** A node that fails three times backs off (1 h, 6 h, 24 h) and is listed as "unchecked" with the
   reason; it never blocks the rest.
8. **Notifications only on change.** n8n/Telegram fire when a card is *new or worse*, never for an unchanged
   finding (dedup by card id + severity).

### 3.2 Gate

- A file save in a watched project updates its dossier within 3 minutes with no clicks (test with a fixture repo).
- A simulated new advisory for a shipped package appears as a card within one tier interval.
- A styling-only commit triggers 0 LLM calls and 0 external requests (early cutoff test).
- 7-day soak on the user's machine: requests/day ≤ 40% of the daily-cron baseline, Brief never older than 6 h.

---

## 4. Upgrades for the nine agents

Format per agent: **evidence** (what the research shows) → **upgrade** → **how we will measure it**.

### 1 · Cartographer (reads each project)
- **Evidence.** Repository-level documentation agents work better with a whole-repository dependency structure:
  RepoAgent builds a repository-wide graph before writing and updates docs from git changes; CodeWiki adds
  hierarchical decomposition and reports 68.79% quality versus 64.06% for DeepWiki. An independent evaluation found
  fine-grained methods (RepoAgent, DocAgent) beat module-level summaries.
- **Upgrade.** (a) Build a symbol-level import/call graph (Python `ast`, tree-sitter for JS/TS/Java) and rank files
  by PageRank (the Aider repo-map idea) so the dossier describes the files that matter, not the first files found.
  (b) Record per-node input hashes for the Synchronizer. (c) Detect entry points from `package.json` bin/scripts,
  `__main__`, Docker `CMD`, and serverless configs.
- **Measure.** On 6 labelled repos (yours plus 2 unseen): % of real features found (recall), target ≥ 85%.

### 2 · Interpreter (new in v2.1; names features and draws the architecture)
- **Evidence.** C4 recommends zoomable levels (context → containers → components); diagrams go stale when drawn by
  hand, which is why we derive them.
- **Upgrade.** (a) Three zoom levels in the topology: Context (people + external systems), Containers (app, API,
  DB, workers), Components (features inside a container; click to open). (b) LLM naming with Chain-of-Verification:
  draft names, generate one verification question per feature ("does `api.py:407` actually list skills?"), answer
  it against the cited code snippet, keep only verified names. CoVe reduced hallucination across list, QA and
  long-form tasks. (c) Store a glossary (feature name → code locations) that every page and Ask HERMES use.
- **Measure.** Readability (already 93–100% by rules) plus a blind check: you rate 20 names "clear / unclear";
  target ≥ 90% clear.

### 3 · Scout (fetches)
- **Evidence.** EPSS estimates the probability of exploitation in the next 30 days and is published daily, free,
  with no registration; combining KEV, EPSS and CVSS cut urgent workload by about 95% in one study while finding
  exploited vulnerabilities each source missed alone.
- **Upgrade.** (a) Add EPSS (`api.first.org/data/v1/epss`, batch 100 CVEs per call) and the CISA KEV JSON feed
  (daily). (b) Add OSV `affected[].ecosystem_specific` symbols and fix-commit links (Go publishes vulnerable
  symbols; for npm/PyPI, extract them from the fix commit diff). (c) Conditional requests everywhere (ETag,
  If-Modified-Since), served from `cache.db`, so repeat polls cost almost nothing.
- **Measure.** Requests/day (target: ≤ 40% of today) and % of advisories with known vulnerable symbols (today 14%
  from titles; target ≥ 50% with fix-commit extraction).

### 4 · Guardian (decides risk)
- **Evidence.** Package-level alerts are mostly noise: function-level analysis removed 85% of package-level
  recommendations in one study, cut npm audit false positives by 94% in VulTracer (68% of alerts looked like noise),
  and a lightweight Go reachability check removed 74% of reports. Developers reduce or disable Dependabot because of
  notification fatigue.
- **Upgrade.** (a) Three-signal priority: exposure (shipped / reachable function / dev) × exploitation (KEV member,
  EPSS percentile) × severity, replacing severity-first. Words, not scores: "Exploited in the wild", "Likely to be
  exploited", "Unlikely". (b) Reachability from the Cartographer's call graph: does any path from your entry points
  reach the vulnerable symbol? (c) "Fresh install" and "transitive" stay separate tiers (already done).
- **Measure.** Against raw `npm audit`: urgent alerts per project (CivicPulse today: 36 → 3) and, on the BUMP/OSV
  replay set, % of truly exploited advisories still flagged urgent (target 100%, no misses).

### 5 · Impact Analyst (what an upgrade breaks)
- **Evidence.** 83.8% of top JavaScript libraries keep breaking-change records in their repositories (BDUpdater);
  LLM-generated client tests (BreakGuard) and build-error-guided repair (Byam fixed 78% of individual compilation
  errors) show the next step after detection.
- **Upgrade.** (a) Mine breaking-change records from CHANGELOG/MIGRATION files and release notes into a structured
  list (removed, renamed, changed signature, changed default). (b) Match against the call graph, not just imports:
  "you call `X` at `file:line`". (c) Add a confidence badge like Renovate's Merge Confidence: release age and
  adoption from registry download data (Renovate uses age, adoption and passing tests for this).
  (d) Optional: on approval, generate one smoke test per affected call site and run it on the fix branch.
- **Measure.** On 30 real upgrades with known breakage: % where HERMES named the breaking call site (target ≥ 70%).

### 6 · Matchmaker (projects like yours)
- **Evidence.** Embedding-based repository similarity (RepoSim, RepoSim4Py: code, docstring, README and requirements
  embeddings) and metadata search (MetaSim) beat keyword search for "query by example".
- **Upgrade.** (a) Represent each project by its Interpreter features (plain-language) and README, embed locally
  with the already-installed sentence-transformers, and compare against candidate embeddings (cache 7 days).
  (b) Two-stage: embedding top-30 → rules filter (≥ 2 shared features) → LLM judge in batches of 5 with reasons.
  (c) Diversity: at most 2 results per owner/topic so the radar is not one cluster of near-duplicates.
- **Measure.** Precision@10 on your 30 labels (`eval/matches_gold.jsonl`), target ≥ 0.8.

### 7 · Editor + Critic (cards)
- **Evidence.** Alert fatigue is the main reason developers stop acting on dependency tools; GitHub itself
  auto-dismisses npm devDependency alerts for this reason.
- **Upgrade.** (a) One card per *decision*, not per advisory (done), now also grouped per *upgrade*: "Upgrading next
  to 16.5.3 fixes 2 advisories, touches 3 files, effort ~30 min". (b) CoVe pass for LLM-worded cards: every sentence
  re-checked against card fields before display. (c) Notify only on new or worse cards (Synchronizer).
- **Measure.** Cards per project per week (target ≤ 3 urgent) and % of cards acted on or dismissed within 7 days.

### 8 · Visualizer
- **Upgrade.** Live topology (done: health tint, flowing edges), C4 zoom levels, upgrade-path charts with breaking
  markers from the Impact Analyst, and a "what changed since yesterday" diff ribbon on every chart, fed by the
  Synchronizer's change log.
- **Measure.** Every chart has a rating word, a text summary and a table (CI test).

### 9 · Claim Court (unchanged guards)
- **Upgrade.** Only audit claims about packages or tools in your dossiers or radar (scoping is done); add EPSS/KEV
  evidence to security claims, and let the Synchronizer re-audit a claim when its evidence changes.

---

## 5. Free sources to add (all keyless or free-key)

| Source | Used by | Cost to you | Notes |
|---|---|---|---|
| FIRST EPSS API | Scout, Guardian | free, no registration | 100 CVEs per request; daily data |
| CISA KEV JSON feed | Scout, Guardian | free | one file per day |
| OSV.dev (querybatch, vulns) | Scout | free | already used; add ETag caching |
| deps.dev API | Scout, Impact | free | dependency graphs, versions |
| OpenSSF Scorecard API | Guardian | free | already used |
| GitHub REST (your token) | Impact, Matchmaker | free, 5,000 requests/h | already configured |
| PyPI / npm registries | Scout | free | already used |
| Groq / Gemini free keys | Interpreter, Matchmaker, Ask | free tier | optional; improves wording only |

Your laptop already reaches EPSS, KEV, OSV, Scorecard and deps.dev (`python -m app.doctor` showed them OK);
my build sandbox does not, so their tests use recorded fixtures.

## 6. Build order (each phase ends with a test gate)

1. **S1 Synchronizer core**: fact graph with input hashes, early cutoff, file/git watcher, SSE stream, freshness
   budgets. Gate §3.2.
2. **S2 Scout/Guardian signals**: EPSS + KEV + conditional requests + three-signal priority. Gate: CivicPulse urgent
   cards ≤ 3, zero exploited advisories missed on the replay set.
3. **S3 Call graph + reachability** (Cartographer + Guardian + Impact). Gate: vulnerable-symbol coverage ≥ 50%,
   breaking call sites named on ≥ 70% of the 30-upgrade set.
4. **S4 Interpreter C4 zoom + CoVe naming**. Gate: ≥ 90% names rated clear.
5. **S5 Matchmaker embeddings + diversity**. Gate: precision@10 ≥ 0.8 on your labels.
6. **S6 Editor upgrade-cards + change-only notifications**. Gate: ≤ 3 urgent cards per project per week.

## Sources

- Function-level vs package-level: TU Delft (85% false positives removed), VulTracer NDSS 2026 (−94% npm audit false
  positives), SBOM reality check (−74.4% in Go), SōjiTantei (npm reachability).
- Prioritisation: Vulnerability Management Chaining (KEV + EPSS + CVSS, ~95% workload cut), FIRST EPSS API docs.
- Repository understanding: RepoAgent, CodeWiki, repository-documentation evaluation (fine-grained beats coarse).
- Breaking changes: BDUpdater (83.8% of libraries keep records), BreakGuard, Byam (78% of compile errors fixed).
- Merge confidence: Renovate docs (age, adoption, passing tests).
- Similar repos: RepoSim / RepoSim4Py, MetaSim.
- Alert fatigue: Dependabot study (TSE), GitHub's devDependency auto-dismiss.
- Incremental computation: Salsa durability and early cutoff, Build Systems à la Carte (minimality), Turbopack.
- Verification: Chain-of-Verification (ACL Findings 2024).
- Architecture: C4 model (context, container, component, code).
- Go vulnerability database: `ecosystem_specific.imports[].symbols`.

## Build status (2026-12-27)

| Step | Status |
|---|---|
| S1 Synchronizer (fingerprints, 120 s debounce, early cutoff, advisory cadence tiered by risk, backoff, quota governor, SSE, live chip + panel) | Built |
| S2 Exploit Watch (CISA KEV + EPSS, three-signal priority) | Built |
| S3 Call-graph reachability | Partial: import-level symbol sites only; full call graph not built |
| S4 Interpreter Chain-of-Verification | Built |
| S5 Matchmaker rerank (local embeddings if cached, max 2 per owner) | Built |
| S6 Upgrade-grouped cards | Partial: covered by merge-by-action rule |
| Change-only notifications | Built |

Tests: backend 610, frontend 257.
