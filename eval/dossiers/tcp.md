# tcp — Project Dossier

- **Status:** ok
- **Repo hash:** `e93cf80887fd3d26`
- **Stack:** python, java, node
- **Sub-projects:** 7 (0 example excluded from main risk)
- **Main dependencies:** 131

## Summary
**Autonomous, Evidence-First Site Reliability Engineering Control Plane** *Detect • Debate • Verify in Shadow • Enforce Policy • Remediate • Quantify Business Impact • Learn*

## Components
- **laptop1** (`laptop1`) — main
- **api-gateway** (`laptop1/api-gateway`) — service
- **auth-service** (`laptop1/auth-service`) — service
- **laptop1/integration/laptop1** (`laptop1/integration/laptop1`) — main
- **order-service** (`laptop1/order-service`) — service
- **payment-service** (`laptop1/payment-service`) — service
- **ui** (`ui`) — ui
- **runtime** (`runtime`) — worker
- **server** (`server`) — api
- **laptop1/runtime** (`laptop1/runtime`) — worker
- **ui/server** (`ui/server`) — api

## Capabilities
- Spring endpoint REQUEST /chaos *(source: `laptop1/api-gateway/src/main/java/com/ecommerce/gateway/chaos/ChaosController.java:25`)*
- Spring endpoint GET /slow *(source: `laptop1/api-gateway/src/main/java/com/ecommerce/gateway/chaos/ChaosController.java:53`)*
- Spring endpoint GET /throw *(source: `laptop1/api-gateway/src/main/java/com/ecommerce/gateway/chaos/ChaosController.java:69`)*
- Spring endpoint GET /memory-leak *(source: `laptop1/api-gateway/src/main/java/com/ecommerce/gateway/chaos/ChaosController.java:87`)*
- Spring endpoint GET /memory-leak/clear *(source: `laptop1/api-gateway/src/main/java/com/ecommerce/gateway/chaos/ChaosController.java:109`)*
- Spring endpoint GET /deadlock *(source: `laptop1/api-gateway/src/main/java/com/ecommerce/gateway/chaos/ChaosController.java:120`)*
- Spring endpoint GET /deadlock/clear *(source: `laptop1/api-gateway/src/main/java/com/ecommerce/gateway/chaos/ChaosController.java:179`)*
- Spring endpoint GET /sql-lock *(source: `laptop1/api-gateway/src/main/java/com/ecommerce/gateway/chaos/ChaosController.java:210`)*
- Spring endpoint GET /exhaust-pool *(source: `laptop1/api-gateway/src/main/java/com/ecommerce/gateway/chaos/ChaosController.java:233`)*
- Spring endpoint GET /latency *(source: `laptop1/api-gateway/src/main/java/com/ecommerce/gateway/chaos/ChaosController.java:284`)*
- Spring endpoint GET /errors *(source: `laptop1/api-gateway/src/main/java/com/ecommerce/gateway/chaos/ChaosController.java:295`)*
- Spring endpoint GET /cpu-burn *(source: `laptop1/api-gateway/src/main/java/com/ecommerce/gateway/chaos/ChaosController.java:306`)*

## Data flow
```mermaid
flowchart LR
  C0["laptop1 (main)"]
  C1["api-gateway (service)"]
  C2["auth-service (service)"]
  C3["laptop1/integration/laptop1 (main)"]
  C4["order-service (service)"]
  C5["payment-service (service)"]
  C6["ui (ui)"]
  C7["runtime (worker)"]
  C8["server (api)"]
  C9["laptop1/runtime (worker)"]
  C6 --> C8
```

- `otel-collector` → `jaeger` *(laptop1/docker-compose.yml: depends_on/links jaeger)*
- `grafana` → `prometheus` *(laptop1/docker-compose.yml: depends_on/links prometheus)*
- `api-gateway` → `otel-collector` *(laptop1/docker-compose.yml: depends_on/links otel-collector)*
- `auth-service` → `postgres-db` *(laptop1/docker-compose.yml: depends_on/links postgres-db)*
- `auth-service` → `redis` *(laptop1/docker-compose.yml: depends_on/links redis)*
- `auth-service` → `otel-collector` *(laptop1/docker-compose.yml: depends_on/links otel-collector)*
- `order-service` → `postgres-db` *(laptop1/docker-compose.yml: depends_on/links postgres-db)*
- `order-service` → `otel-collector` *(laptop1/docker-compose.yml: depends_on/links otel-collector)*
- `payment-service` → `postgres-db` *(laptop1/docker-compose.yml: depends_on/links postgres-db)*
- `payment-service` → `otel-collector` *(laptop1/docker-compose.yml: depends_on/links otel-collector)*
- `ui` → `server` *(ui/client/src/components/AuditLog.tsx:33 calls /api/audit?limit=200)*

## Infra & integrations
- SQLite
- FastAPI
- Spring Boot
- Vite
- React
- Playwright
- sentence-transformers (embeddings)
- NATS
- RabbitMQ (pika)
- Prometheus
- Docker
- Docker Compose
- ChromaDB
- GitHub Actions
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
- `org.springframework.cloud:spring-cloud-starter-gateway` (maven) version=`None` source=`unresolved` declared=`None`

## Unknowns
- 43 Maven dependencies have unresolved or inherited versions in pom.xml.
- No npm package-lock.json found; npm versions rely on node_modules or declared floors.
