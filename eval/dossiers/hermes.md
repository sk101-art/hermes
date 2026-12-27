# hermes — Project Dossier

- **Status:** ok
- **Repo hash:** `61b045fe005b637c`
- **Stack:** python, node
- **Sub-projects:** 3 (1 example excluded from main risk)
- **Main dependencies:** 16

## Summary
**An agent that audits AI release claims.** Give it "NovaCoder-7B scores 71% on SWE-bench Pro, open weights".

## Components
- **hermes** (`.`) — main
- **frontend** (`frontend`) — ui
- **automation** (`automation`) — automation
- **data** (`data`) — store
- **adapters** (`app/adapters`) — ingestion
- **agents** (`app/agents`) — agents
- **api** (`app/api`) — api
- **court** (`app/court`) — agents
- **app/runtime** (`app/runtime`) — worker
- **storage** (`app/storage`) — store
- **n8n** (`automation/n8n`) — automation
- **data/runtime** (`data/runtime`) — worker

## Capabilities
- /projects endpoints (8 routes: GET /projects, GET /projects/{project_id}, GET /projects/{project_id}/intelligence, ...) *(source: `app/api/routes.py:362`)*
- /local endpoints (6 routes: POST /local/session, POST /local/folder-selection, GET /local/folder-approvals, ...) *(source: `app/api/routes.py:629`)*
- /runtime endpoints (5 routes: GET /runtime, GET /runtime/overview, GET /runtime/failures, ...) *(source: `app/api/routes.py:170`)*
- /saved endpoints (3 routes: GET /saved, POST /saved, DELETE /saved/{saved_id}) *(source: `app/api/routes.py:405`)*
- /court endpoints (3 routes: POST /court/audit, GET /court/verdicts, GET /court/summary) *(source: `app/api/routes.py:875`)*
- /health endpoints (2 routes: GET /health, GET /health/ready) *(source: `app/api/routes.py:120`)*
- /stories endpoints (2 routes: GET /stories, GET /stories/{cluster_id}) *(source: `app/api/routes.py:335`)*
- /sources endpoints (1 routes: GET /sources) *(source: `app/api/routes.py:184`)*
- AgentStore: methods: close, start_run, finish_run *(source: `app/agents/store.py:60`)*
- HttpCache: SQLite TTL cache in data/cache.db (never touches data/tech_intel.db). *(source: `app/agents/scout/fetcher.py:26`)*

## Data flow
```mermaid
flowchart LR
  C0["hermes (main)"]
  C1["frontend (ui)"]
  C2["automation (automation)"]
  C3["data (store)"]
  C4["adapters (ingestion)"]
  C5["agents (agents)"]
  C6["api (api)"]
  C7["court (agents)"]
  C8["app/runtime (worker)"]
  C9["storage (store)"]
  C6 --> C8
  C6 --> C9
  C6 --> C7
  C8 --> C9
  C8 --> C4
  C8 --> C7
```

- `api` → `app/runtime` *(app/api/routes.py:13 imports app.runtime.sanitization)*
- `api` → `storage` *(app/api/routes.py:32 imports app.storage.db)*
- `api` → `court` *(app/api/routes.py:878 imports app.court.llm)*
- `app/runtime` → `storage` *(app/runtime/health.py:15 imports app.storage.db)*
- `app/runtime` → `adapters` *(app/runtime/jobs.py:10 imports app.adapters.arxiv)*
- `app/runtime` → `court` *(app/runtime/jobs.py:797 imports app.court.daily)*

## Infra & integrations
- SQLite
- FastAPI
- Vite
- React
- Playwright
- sentence-transformers (embeddings)
- GitLab CI
- n8n workflows
- LangGraph
- MCP server/client

## Top Dependencies (main project)
- `pydantic` (pypi) version=`2.13.5` source=`installed` declared=`>=2.0.0`
- `python-dotenv` (pypi) version=`1.0.1` source=`installed` declared=`>=1.0.0`
- `pyyaml` (pypi) version=`6.0.1` source=`installed` declared=`>=6.0.0`
- `requests` (pypi) version=`2.31.0` source=`installed` declared=`>=2.31.0`
- `pytest` (pypi) version=`8.2.1` source=`installed` declared=`>=8.0.0`
- `sentence-transformers` (pypi) version=`6.0.0` source=`installed` declared=`>=2.2.0`
- `numpy` (pypi) version=`2.4.6` source=`installed` declared=`>=1.24.0`
- `fastapi` (pypi) version=`0.128.8` source=`installed` declared=`>=0.100.0`
- `uvicorn` (pypi) version=`0.52.4` source=`installed` declared=`>=0.22.0`
- `playwright` (pypi) version=`1.58.0` source=`installed` declared=`>=1.40.0`
- `langgraph` (pypi) version=`1.0.10` source=`installed` declared=`>=1.0.0`
- `mcp` (pypi) version=`1.26.0` source=`installed` declared=`>=1.2.0`
- `@vitejs/plugin-react` (npm) version=`6.1.0` source=`locked` declared=`latest`
- `axe-core` (npm) version=`4.13.0` source=`locked` declared=`^4.13.0`
- `jsdom` (npm) version=`26.1.0` source=`locked` declared=`^26.1.0`
- `vite` (npm) version=`8.2.2` source=`locked` declared=`latest`

## Unknowns
- Deterministic summary/capabilities only; enable an LLM key in P3 for evidence-cited synthesis.
