# tcp — Project Dossier

- **Status:** ok
- **Repo hash:** `fff635801ff2954e`
- **Stack:** python, java, node
- **Sub-projects:** 7 (0 example excluded from main risk)
- **Main dependencies:** 107

## Summary
**Autonomous, Evidence-First Site Reliability Engineering Control Plane** *Detect • Debate • Verify in Shadow • Enforce Policy • Remediate • Quantify Business Impact • Learn*

## Components
- **laptop1** (`laptop1`) — main
- **api-gateway** (`laptop1/api-gateway`) — service
- **auth-service** (`laptop1/auth-service`) — service
- **laptop1** (`laptop1/integration/laptop1`) — main
- **order-service** (`laptop1/order-service`) — service
- **payment-service** (`laptop1/payment-service`) — service
- **ui** (`ui`) — ui
- **runtime** (`runtime`) — worker
- **server** (`server`) — api
- **runtime** (`laptop1/runtime`) — worker
- **server** (`ui/server`) — api

## Capabilities
- Continuously ingests **Prometheus** (`p95` latency, `5xx` error rates, request rates), **Docker** co
- Builds causal incident summaries directly from health probes, container states, and metric anomalies
- Four specialized agents (**Optimist**, **Critic**, **Fact-Checker**, **Orchestrator**) debate root c
- Streams every agent turn live over **NATS JetStream → SSE** to the **Live Incident Theater** with su
- Enforces a **4-layer Safety Shell** that vetoes destructive commands (e.g., `kubectl delete`, `DROP 
- Reproduces the injected fault on an isolated `shadow-*` container, captures before/after observation
- If a fault cannot be reproduced in shadow, it honestly reports `NOT_APPLICABLE` (never faking a `PAS
- Enforces `config/policy.yaml` thresholds (`min_confidence: 85.0`, `require_shadow_verified: true`, `
- exposes a microservice boundary with its own manifest
- renders interactive dashboards and health views

## Data flow
```mermaid
flowchart LR
  C0["laptop1 (main)"]
  C1["api-gateway (service)"]
  C2["auth-service (service)"]
  C3["laptop1 (main)"]
  C4["order-service (service)"]
  C5["payment-service (service)"]
  C6["ui (ui)"]
  C7["runtime (worker)"]
  C0 --> C1
  C1 --> C2
  C2 --> C3
  C3 --> C4
  C4 --> C5
  C5 --> C6
  C6 --> C7
```

## Infra & integrations
- GitHub Actions (.github/workflows)
- ChromaDB (vector store)
- RabbitMQ / AMQP (pika)
- MCP server/client

## Top Dependencies (main project)
- `pydantic` (pypi) version=`2.13.5` source=`locked` declared=`==2.13.5`
- `chromadb` (pypi) version=`1.5.9` source=`locked` declared=`==1.5.9`
- `sentence-transformers` (pypi) version=`6.0.0` source=`locked` declared=`==6.0.0`
- `fastmcp` (pypi) version=`3.4.7` source=`locked` declared=`==3.4.7`
- `psutil` (pypi) version=`5.9.8` source=`locked` declared=`==5.9.8`
- `httpx` (pypi) version=`0.28.1` source=`locked` declared=`==0.28.1`
- `aiodocker` (pypi) version=`0.23.0` source=`locked` declared=`==0.23.0`
- `drain3` (pypi) version=`0.9.11` source=`locked` declared=`==0.9.11`
- `pyyaml` (pypi) version=`6.0.1` source=`locked` declared=`==6.0.1`
- `pika` (pypi) version=`1.3.2` source=`locked` declared=`==1.3.2`
- `requests` (pypi) version=`2.31.0` source=`locked` declared=`==2.31.0`
- `docker` (pypi) version=`7.0.0` source=`locked` declared=`==7.0.0`
- `pytest` (pypi) version=`8.2.1` source=`locked` declared=`==8.2.1`
- `pytest-cov` (pypi) version=`5.0.0` source=`locked` declared=`==5.0.0`
- `ruff` (pypi) version=`0.4.4` source=`locked` declared=`==0.4.4`
- `mypy` (pypi) version=`1.10.0` source=`locked` declared=`==1.10.0`
- `types-requests` (pypi) version=`2.31.0.20240406` source=`locked` declared=`==2.31.0.20240406`
- `types-pyyaml` (pypi) version=`6.0.12.20240311` source=`locked` declared=`==6.0.12.20240311`
- `types-psutil` (pypi) version=`5.9.5.20240316` source=`locked` declared=`==5.9.5.20240316`
- `uvicorn` (pypi) version=`0.35.0` source=`locked` declared=`==0.35.0`

## Unknowns
- Unparsed pom.xml dependencies in `laptop1/api-gateway/pom.xml` (Java/Go/Rust advisory coverage is limited).
- Unparsed pom.xml dependencies in `laptop1/auth-service/pom.xml` (Java/Go/Rust advisory coverage is limited).
- Unparsed pom.xml dependencies in `laptop1/order-service/pom.xml` (Java/Go/Rust advisory coverage is limited).
- Unparsed pom.xml dependencies in `laptop1/payment-service/pom.xml` (Java/Go/Rust advisory coverage is limited).
- No npm package-lock.json found; npm versions rely on node_modules or declared floors.
