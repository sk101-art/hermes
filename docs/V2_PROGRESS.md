# HERMES v2 Progress

Branch `v1` · updated 2026-12-27 · plan: `docs/HERMES_V2_BUILD.md`

Rule for everything below: **general engine code only**. No project names, package names or advisory ids in `app/`
(`git grep -nE "GHSA-|jjwt|laptop1|authcontroller|civicpulse|daemon" app/` must print nothing). Your projects are
read-only test inputs; HERMES writes only to its own `data/` files, plus local fix branches you approve.

## Status by phase

| Phase | Status | What exists | How it was checked |
|---|---|---|---|
| P0 | DONE | keyword concerns behind a flag, lease expiry for stale runs (`AgentStore.expire_stale_runs`), agent trace tables | `tests/test_v2_p0.py`, API idempotent-run test |
| P1 Cartographer | DONE (deterministic) | Python/Java/JS-TS manifests and lockfiles; Next.js pages and API handlers, Express routes, Prisma models, UI component groups; README features under any heading (deny-list, not tuned to one repo); controller grouping incl. a general fault-injection family; compose, `lb://` and plain `http://` gateway edges; capability source labels (code / README) | `tests/test_v2_p1_cartographer.py`, `tests/test_v2_p3_llm_client.py` (JS fixture, gateway fixture); blind run on daemon and CivicPulse |
| P2 Scout + Guardian | DONE | PyPI, npm audit, OSV/Maven, Maven parent/BOM bump planner (lowest version fixing every managed advisory), registry metadata (freshness, deprecation, licenses), Scorecard, exposure rules (shipped / dev / demo / unknown, via lockfile reachability, imports and test-only usage), "vulnerable function never called" downgrade from advisory text | `tests/test_v2_p2_scout_guardian.py`, `tests/test_v2_p5_cards.py` |
| P3 LLM + Impact | DONE | free-tier client with fallback, schema validation, one retry, usage log, budget guard, prompt-injection framing; dossier synthesis with evidence ids and a sentence Critic; release-notes impact (removed/renamed APIs matched to your `file:line`) | `tests/test_v2_p3_llm_client.py`, `tests/test_v2_p5_cards.py` |
| P4 Matchmaker | BUILT, gate pending | candidates from ingested events + cached GitHub search; domain-word scoring that ignores route names; LLM judge in batches of 5 with logged reject reasons; comparison matrix; radar placements with reasons | `tests/test_v2_p4_matchmaker.py`. **Gate needs you**: label 30 candidates in `eval/matches_gold.jsonl` |
| P5 Editor + Critic | DONE | 4-line card contract, merge by action and exposure, effort rules, banned phrases, no percentages, every number traced to a source field, ≤3 "Do today" | `tests/test_v2_p5_cards.py` |
| P6 UI | DONE, E2E not run here | Companion pages: Daily Brief, Project Health (dossier, Mermaid, dependency graph, advisories, freshness, upgrade simulator, projects like yours), Radar, Ask, Agent trace; golden theme; chart summaries + table fallbacks; reduced motion | `frontend/tests/v2.test.js`; screenshots in `docs/screens/` |
| P7 Automation | DONE | MCP tools (`todays_brief`, `project_dossier`, `upgrade_plan`, `ask_hermes`); n8n `hermes-daily`, `hermes-approve` (local polling, owner chat only, local branch only), `hermes-ask`; `python -m app.doctor`; agents stage in the daily refresh | `tests/test_v2_p7_automation.py`, `tests/test_v2_api.py` |
| P8 Keys | DONE | `config/llm.env.example`; `config/llm.env` git-ignored and read by HERMES itself | `tests/test_v2_p3_llm_client.py::test_load_llm_env_returns_names_only` |

## Blind test (projects HERMES was never tuned on)

- **daemon**: 7 pages and 6 API groups found, README features extracted; 1 card (Next 15 → 16 fixes postcss; high, half day, major upgrade).
- **CivicPulse**: 38 pages, 12 API groups, Prisma data model; Do today = next-auth (critical), next (critical, one-line patch
  eligible for "Create fix branch"), sharp (high); 22 build-tool advisories grouped into one plan card.

## Known limits (honest)

- Matchmaker quality depends on what HERMES has ingested; with no good candidates it shows "No close matches" rather than junk.
- Scorecard, OSV and Maven Central were unreachable from the build sandbox; they are cached, timeout-bounded and reported as
  "could not be checked" when down. Run `python -m app.doctor` on your machine to see their real status.
- The 17 Playwright E2E tests were not run in the sandbox (the v2 pages were added without changing any v1 page).
