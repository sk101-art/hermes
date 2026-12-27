# hermes — Project Dossier

- **Status:** ok
- **Repo hash:** `c5cead6b9dc9abe5`
- **Stack:** python, node
- **Manifests:** `examples/reference-demo/local-rag-agent/requirements.txt`, `frontend/package-lock.json`, `frontend/package.json`, `requirements.txt`
- **Dependencies:** 20

## Summary
**An agent that audits AI release claims.** Give it "NovaCoder-7B scores 71% on SWE-bench Pro, open weights". It pulls out each checkable claim, gathers evidence from GitHub, Hugging Face, arXiv, Hacker News and its own index, questions every source, and returns a verdict with citations: `supported` · `overstated` · `contradicted` · `unsupported` · `needs_review`

## Architecture
```mermaid
flowchart LR
  P["hermes"]
  S0["python"]
  P --> S0
  S1["node"]
  P --> S1
  E0["app/api/server.py"]
  E0 --> P
  E1["app/main.py"]
  E1 --> P
  E2["app/mcp/server.py"]
  E2 --> P
  E3["app/runtime/runner.py"]
  E3 --> P
```

## Top Dependencies
- `uvicorn` (pypi) declared=`>=0.30.0` floor=`0.30.0` locked=`None`
- `sentence-transformers` (pypi) declared=`>=3.0.0` floor=`3.0.0` locked=`None`
- `chromadb` (pypi) declared=`>=0.5.0` floor=`0.5.0` locked=`None`
- `torch` (pypi) declared=`>=2.4.0` floor=`2.4.0` locked=`None`
- `@vitejs/plugin-react` (npm) declared=`latest` floor=`None` locked=`6.1.0`
- `axe-core` (npm) declared=`^4.13.0` floor=`4.13.0` locked=`4.13.0`
- `jsdom` (npm) declared=`^26.1.0` floor=`26.1.0` locked=`26.1.0`
- `vite` (npm) declared=`latest` floor=`None` locked=`8.2.2`
- `pydantic` (pypi) declared=`>=2.0.0` floor=`2.0.0` locked=`None`
- `python-dotenv` (pypi) declared=`>=1.0.0` floor=`1.0.0` locked=`None`
- `pyyaml` (pypi) declared=`>=6.0.0` floor=`6.0.0` locked=`None`
- `requests` (pypi) declared=`>=2.31.0` floor=`2.31.0` locked=`None`
- `pytest` (pypi) declared=`>=8.0.0` floor=`8.0.0` locked=`None`
- `sentence-transformers` (pypi) declared=`>=2.2.0` floor=`2.2.0` locked=`None`
- `numpy` (pypi) declared=`>=1.24.0` floor=`1.24.0` locked=`None`
- `fastapi` (pypi) declared=`>=0.100.0` floor=`0.100.0` locked=`None`
- `uvicorn` (pypi) declared=`>=0.22.0` floor=`0.22.0` locked=`None`
- `playwright` (pypi) declared=`>=1.40.0` floor=`1.40.0` locked=`None`
- `langgraph` (pypi) declared=`>=1.0.0` floor=`1.0.0` locked=`None`
- `mcp` (pypi) declared=`>=1.2.0` floor=`1.2.0` locked=`None`
