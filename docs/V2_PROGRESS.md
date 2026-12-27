# HERMES v2 Progress Checklist

Date: 2026-12-27 | Branch: `v1`

## Completed (P0–P3 core)
- [x] **DONE** — **P0:** Gate keyword concerns (`HERMES_LEGACY_KEYWORD_CONCERNS=1`), lease-based stale refresh expiry, `data/agents.db` trace store (`cc93a3f`, `120d85a`).
- [x] **DONE** — **P1 core:** Sub-projects/workspaces, `.venv*`/`*-codex-validation` ignore, `os.walk` pruning, installed/locked/floor-only tracking, AST-only infra detection, evidence-only edges, grouped routes, data-class filtering (`0a97306`, `ec5631a`, `52c49e6`, `b4253e4`, `afca3e0`, `ba13cb3`).
- [x] **DONE** — **P2 core:** `HttpCache`, PyPI JSON advisories (local `+cuXXX` stripped), `npm audit --json` with real transitive lockfile versions & `fixAvailable` wording, OSV `/v1/vulns/{id}` severity, final same-major `min_safe_version`, CUDA-aware `torch` action, exposure-aware `card_severity()` + `format_action()` never-downgrade rule (`a96029b`, `074a9f4`, `63a0c4e`, `f1e95b7`).
- [x] **DONE** — **P3 core:** `app/llm/router.py` (free-tier fallback chains, `>7K` token routing to `long`, 80% `DailyBudgetGuard`, `wrap_untrusted_content`), `app/agents/impact/analyst.py` (`find_call_sites`), 5 unit tests (`faa322f`).

## Open items (must finish before P4)
- [ ] **TODO** — **P1-E1:** Group all `ChaosController` routes into one `"fault injection endpoints"` capability family listing which services have it.
- [ ] **TODO** — **P1-E2:** Store README feature/usage bullets explicitly in the dossier evidence pack and print `tcp`'s.
- [x] **DONE** — **P1-E3:** Maven parent/BOM resolution from `https://repo1.maven.org/maven2/` (cached in `data/cache.db`, max depth 5): `api-gateway` (`16` resolved / `5` unresolved), `auth-service` (`17` / `4`), `order-service` (`12` / `2`), `payment-service` (`12` / `2`).
- [ ] **TODO** — **P1-E4:** Spring Cloud Gateway plain `http://` URI routes → edges matched to compose service names.
- [x] **DONE** — **P2-C1:** Maven OSV advisories (`api.osv.dev/v1/querybatch`, 18 unique deps checked, enriched via `/v1/vulns/{id}`): combined BOM action **`bump spring-boot-starter-parent 3.2.5 → 3.5.15`** (verified from `repo1.maven.org`: `3.5.12–3.5.14` manage `postgresql 42.7.10`, `3.5.15` manages `42.7.11` and satisfies `actuator >=3.5.12` + `postgresql >=42.7.11`); separate `auth-service` finding `jjwt-impl@0.12.5` downgraded to **`plan (watch)`** via `downgrade_uncalled()` (advisory needs JWE decompression; `auth-service` only calls `parseSignedClaims` at `AuthController.java:82`, `JwtUtil.java:48,58`; optional hardening: max token length & reject 5-part tokens; re-check when `jjwt > 0.13.0`).
- [ ] **TODO** — **P2-C2:** OpenSSF Scorecard per direct dependency GitHub repo.
- [ ] **TODO** — **P2-C3:** Abandoned package check (>18 months since last release from PyPI/npm metadata).
- [ ] **TODO** — **P2-C4:** License conflict check vs project license.
- [ ] **TODO** — **P3-1:** Cartographer 1-call LLM synthesis over evidence pack with `ScriptedLLM` test + Critic evidence-id check.
- [ ] **TODO** — **P3-2:** Impact Analyst changelog/release-notes fetch + changed/removed API extraction matched against call sites with `file:line`.
- [x] **DONE** — **P3-3:** Full no-key deterministic end-to-end demo run via `app/agents/conductor.py` (`cartographer -> scout -> guardian -> impact`, recorded in `data/agents.db`): `hermes` (`plan:7, high:5, critical:1, call_sites:22, failed:0, 4334ms`), `tcp_aum` (`critical:1, plan:3, call_sites:11, failed:0, 4488ms`), `debate` (`plan:4, critical:1, call_sites:1, failed:0, 274ms`).
