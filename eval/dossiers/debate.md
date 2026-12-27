# debate — Project Dossier

- **Status:** ok
- **Repo hash:** `6fdf8a6bf01e37ac`
- **Stack:** python
- **Sub-projects:** 1 (0 example excluded from main risk)
- **Main dependencies:** 9

## Summary
debate is a python project organized around multi-agent-debate, agents (9 main dependencies, 27 Python modules).

## Components
- **multi-agent-debate** (`multi-agent-debate`) — main
- **agents** (`multi-agent-debate/agents`) — agents

## Capabilities
- runs specialized agents over structured evidence
- calls local LLM models through Ollama

## Data flow
```mermaid
flowchart LR
  C0["multi-agent-debate (main)"]
  C1["agents (agents)"]
  C0 --> C1
```

## Infra & integrations
- RabbitMQ / AMQP (pika)
- Ollama (local LLM)

## Top Dependencies (main project)
- `ollama` (pypi) version=`0.6.2` source=`installed` declared=`>=0.1.0`
- `httpx` (pypi) version=`0.28.1` source=`installed` declared=`>=0.24.0`
- `pydantic` (pypi) version=`2.13.5` source=`installed` declared=`>=2.0.0`
- `sentence-transformers` (pypi) version=`6.0.0` source=`installed` declared=`>=2.2.2`
- `torch` (pypi) version=`2.5.1+cu121` source=`installed` declared=`>=2.0.0`
- `scikit-learn` (pypi) version=`1.8.0` source=`installed` declared=`>=1.2.0`
- `numpy` (pypi) version=`2.4.6` source=`installed` declared=`>=1.24.0`
- `pytest` (pypi) version=`8.2.1` source=`installed` declared=`>=7.4.0`
- `pika` (pypi) version=`1.3.2` source=`installed` declared=`>=1.3.0`

## Unknowns
- No README.md found at project root or top-level subdirectories.
