# debate — Project Dossier

- **Status:** ok
- **Repo hash:** `6fdf8a6bf01e37ac`
- **Stack:** python
- **Sub-projects:** 1 (0 example excluded from main risk)
- **Main dependencies:** 9

## Summary
debate is a python project organized around multi-agent-debate, agents (9 main dependencies, 22 Python modules). Detected agents: ActionPublisher, BaseAgent, Critic, DebateLogger, DebateManager, EvidenceLoader.

## Components
- **multi-agent-debate** (`multi-agent-debate`) — main
- **agents** (`multi-agent-debate/agents`) — agents

## Capabilities
- ActionPublisher: Publishes `autosre.action.proposed` to RabbitMQ, with offline fallbacks. *(source: `multi-agent-debate/action_publisher.py:80`)*
- DebateManager: Coordinates parallel async agent reasoning, high-dimensional semantic scoring, defensive shell. *(source: `multi-agent-debate/debate_manager.py:19`)*
- EvidenceLoader: Assembles engine-ready incident payloads from Phase 1/2 evidence sources. *(source: `multi-agent-debate/evidence_loader.py:36`)*
- IncidentParser: Parses and converts structured JSON incident payloads into token-optimized Markdown for agents. *(source: `multi-agent-debate/incident_parser.py:4`)*
- LLMClient: Handles async communication with local Ollama model enforcing native JSON mode and strict num_ctx. *(source: `multi-agent-debate/llm.py:17`)*
- DebateLogger: Structured recorder for multi-agent debate executions with Python-native Markdown rendering. *(source: `multi-agent-debate/logger.py:8`)*
- Orchestrator: Lead Incident Commander synthesizes agent debate into a final JSON decision with primary_component. *(source: `multi-agent-debate/orchestrator.py:9`)*
- PromptManager: Singleton Prompt Manager that loads all prompt templates into memory at startup. *(source: `multi-agent-debate/prompt_manager.py:4`)*
- BaseAgent: Base class for specialized reasoning agents using local LLM inference with async support and. *(source: `multi-agent-debate/agents/base_agent.py:5`)*
- Critic: Reliability Engineer focusing on risk control and safety validation. *(source: `multi-agent-debate/agents/critic.py:4`)*
- FactChecker: Verification Engineer focusing on evidence validation and log verification. *(source: `multi-agent-debate/agents/fact_checker.py:4`)*
- Optimist: Recovery Engineer focusing on rapid triage and service restoration. *(source: `multi-agent-debate/agents/optimist.py:4`)*

## Data flow
```mermaid
flowchart LR
  C0["multi-agent-debate (main)"]
  C1["agents (agents)"]
```
- No evidence-backed cross-component edges detected.

## Infra & integrations
- sentence-transformers (embeddings)
- Ollama (local LLM)
- RabbitMQ (pika)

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
- No cross-component import edges detected (components may communicate via HTTP/queues or be in non-Python languages).
