# hermes — Project Dossier

- **Status:** ok
- **Repo hash:** `61b045fe005b637c`
- **Stack:** python, node
- **Sub-projects:** 3 (1 example excluded from main risk)
- **Main dependencies:** 16

## Summary
**An agent that audits AI release claims.** Give it "NovaCoder-7B scores 71% on SWE-bench Pro, open weights". It pulls out each checkable claim, gathers evidence from GitHub, Hugging Face, arXiv, Hacker News and its own index, questions every source, and returns a verdict with citations: `supported` · `overstated` · `contradicted` · `unsupported` · `needs_review`

## Components
- **hermes** (`.`) — main
- **frontend** (`frontend`) — ui
- **automation** (`automation`) — automation
- **data** (`data`) — store
- **adapters** (`app/adapters`) — ingestion
- **agents** (`app/agents`) — agents
- **api** (`app/api`) — api
- **court** (`app/court`) — agents
- **runtime** (`app/runtime`) — worker
- **storage** (`app/storage`) — store
- **n8n** (`automation/n8n`) — automation
- **runtime** (`data/runtime`) — worker

## Capabilities
- scores measured with hidden best-of-N sampling or custom harnesses;
- results on benchmarks already known to be contaminated or broken.
- Structured claims (`Claim`) with stable content fingerprint hashes.
- Types: `release`, `architecture`, `availability`, `scholarly_identity`, `research_result`, `performa
- Distinguishes artifact facts from self-reported assertions.
- Deterministic classification (`peer_reviewed_research`, `preprint`, `official_release`, `source_code
- Full provenance: Claim -> Evidence -> Event -> Source URL.
- Detects correlated sources, shared authors, duplicate URLs, and syndicated announcements to prevent 
- renders interactive dashboards and health views
- triggers external workflow notifications and webhooks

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
  C4 --> C3
  C5 --> C3
  C5 --> C6
  C7 --> C3
  C7 --> C6
  C6 --> C1
```

## Infra & integrations
- GitLab CI (.gitlab-ci.yml)
- LangGraph (agent orchestration)
- MCP server/client
- n8n workflows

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
- None.
