# HERMES Claim Court: finish-the-project runbook

Audience: a coding agent working in `C:\Users\sujay\Downloads\hermes` (Windows, PowerShell, Python 3.11, user-site pip).
Goal: take Claim Court from "merged and green" to "finished, demonstrable, resume-ready".
Work through the phases in order. Each phase ends with a **Done when** check. Don't start the next phase until it passes.

---

## 0. Ground rules (read first, never break)

1. **Branch:** the real line is `v1`. Ignore `main`. It is an old, unrelated history, so never merge it and never `git pull origin main`.
2. **Keys:** API keys (GEMINI_API_KEY, GITHUB_TOKEN) live only in `config/llm.env` or environment variables.
   - Never print them, commit them, or paste them into logs, the README or tests.
   - Before every commit, run `git diff --cached | Select-String -Pattern "AIza|ghp_|sk-"`. It must return nothing.
3. **Don't touch the baseline DB:** CI checksums `data/tech_intel.db` before and after the tests. Nothing may write to it during tests. Claim Court writes only to `data/court.db`, which is git-ignored, or to pytest `tmp_path`.
4. **CI counts are exact:** `.gitlab-ci.yml` asserts the exact number of backend tests, currently **484**. Every test you add or remove means updating that number in **all** places:
   - `grep -n "484" .gitlab-ci.yml`;
   - the header comment;
   - both `verify_ci_counts.py` calls;
   - the evidence summary string.
   Get the real count with:
   `python -m pytest tests/ --ignore=tests/test_e2e_playwright.py --ignore=tests/test_contrast_contract.py -q --co | Select-Object -Last 1`
5. **Models propose, code decides:** never let an LLM output decide a label without the existing guards:
   - Pydantic validation;
   - the quote must appear in the evidence;
   - cited evidence IDs must exist;
   - vendor evidence never counts as support.
   If a change weakens a guard, stop and don't do it.
6. **Torch:** the machine uses `torch 2.5.1+cu121` (GPU). Never let pip replace it. If any install output shows `Uninstalling torch`, fix it right away with the command in F3.
7. **Small commits**, one per phase, with conventional messages (`feat(court): ...`, `test(court): ...`, `docs: ...`).

---

## Phase 1: Sync and baseline

```powershell
git status
git checkout v1
git pull origin claim-court
git log --oneline -4
```

Expected top commits: `cebf90a ci: backend test count 470 -> 484`, `30cf389 test: isolate health tests…`, `f7c2de7 Claim Court…`, `ad463d1 test: remove hardcoded…`.

```powershell
python -c "import torch; print(torch.__version__, torch.cuda.is_available())"
python -m pytest -q --ignore=tests/test_e2e_playwright.py
python -m eval.run_eval
```

**Done when:**
- torch prints `2.5.1+cu121 True`;
- pytest reports **580 passed, 0 failed**;
- eval shows the old logic at roughly 0.3 macro-F1 and Claim Court at 1.00 on both splits.

| Failure | Cause | Fix |
|---|---|---|
| `CONFLICT` during pull | You're on `main` or another branch | `git merge --abort`, then `git checkout v1`, then pull again |
| `ModuleNotFoundError: langgraph` / `mcp` | Dependencies not installed | `pip install "langgraph>=1.0" "mcp>=1.2,<2"`. **Not** `-r requirements.txt` if it would touch torch (see F3) |
| `No module named 'mcp.server.fastmcp'` | mcp 2.x installed | `pip install "mcp>=1.2,<2"` |
| health tests report `degraded` | Old checkout without commit `30cf389` | Pull again. Or delete the stale lock: `Remove-Item data\hermes.lock` (only if no HERMES daemon is running: `Get-Process python` and check) |
| Other failures | Real regression | Run `git stash`, test again. If clean `v1` also fails, it's not Claim Court: note it and continue |

---

## Phase 2: Live smoke tests (real network)

```powershell
python -m app.court "Llama-3.1-8B is released with open weights" --subject Llama-3.1-8B --hf meta-llama/Llama-3.1-8B --llm rules
python -m app.court "Quark-2 is fully open-source" --subject Quark-2 --github definitely-not-real-org/quark-2 --llm rules
python -m app.court "Mistral-7B-v0.1 weights are released under Apache 2.0" --subject Mistral-7B-v0.1 --hf mistralai/Mistral-7B-v0.1 --llm rules
```

Expected results:
- **Llama** → `OVERSTATED`, because the model is gated.
- **Quark** → `CONTRADICTED`, because GitHub returns 404. If the result is `UNSUPPORTED`, the request was rate-limited, which is correct behaviour: no evidence beats false evidence.
- **Mistral** → `OVERSTATED`, because the model is gated. Otherwise `SUPPORTED`, if Hugging Face shows `gated: false` with apache-2.0.

**Done when:** all three run without tracebacks, and each label can be explained from the printed evidence.

| Failure | Cause | Fix |
|---|---|---|
| Everything says `UNSUPPORTED`, with no evidence lines | Network blocked, or GitHub rate limit (60 requests/hour unauthenticated) | Set `$env:GITHUB_TOKEN` (read-only, no scopes) in `config/llm.env`. Check with `curl https://api.github.com/rate_limit` |
| HF 401 on a gated model | Expected: gated models return 401 without a token | Already handled: 401 is treated as "not publicly available". Don't add an HF token, because a token would make gated models look open |
| `SSL: CERTIFICATE_VERIFY_FAILED` | Corporate network or antivirus intercepting HTTPS | `pip install pip-system-certs`. Never set `verify=False` |
| `No checkable claim found` | The extractor's rules didn't match the wording | Rephrase with a number, benchmark or "open weights", or use `--llm ollama` (Phase 3). If a common phrasing fails, add it to `extract_claims_rules` **plus a test** |

---

## Phase 3: LLM path (Ollama local, Gemini fallback)

```powershell
ollama --version
ollama pull qwen2.5:3b
$env:HERMES_COURT_LLM="ollama"
python -m app.court "NovaCoder-7B scores 71.2% on SWE-bench Pro and beats GPT-class models" --subject NovaCoder-7B --llm ollama
python -m eval.run_eval --llm ollama
```

**Done when:**
- the eval runs with `--llm ollama`;
- macro-F1 is ≥ 0.9;
- citation faithfulness is 1.0;
- `llm_failures` is low (under 10% of calls).

Results are saved to `eval/results/eval_ollama.json`. Commit that file.

| Failure | Cause | Fix |
|---|---|---|
| `connection refused :11434` | Ollama not running | Start the Ollama app, or run `ollama serve` |
| Many `llm_failures` / invalid JSON | A small model can't follow the schema | (a) Try `qwen2.5:7b` via `$env:HERMES_COURT_MODEL`. (b) Keep temperature at 0, which is already the default. (c) The rules fallback still produces a verdict, so the eval stays valid, but report the failure rate honestly |
| LLM macro-F1 lower than rules | The LLM is overriding good rule stances | Expected on some cases: the guards stop wrong citations, but an LLM can still pick a worse stance. Report both numbers in the README. **Do not** tune the gold set to make the LLM look better |
| GPU out of memory | Another process holds VRAM | Close Auto-SRE or other model servers. Or use 3b, or use `$env:HERMES_COURT_LLM="gemini"` |
| Gemini 429 / quota | Free-tier limit | Wait, or use Ollama. Never hard-code a key |

---

## Phase 4: Real-world evaluation set (the most important phase)

The current 24 cases are synthetic and were written by the same author as the rules. They are a sanity check, not evidence. This phase makes the project credible.

1. Create `eval/gold_real.jsonl` with **20–30 real, publicly documented AI claims** where an independent verdict exists. Good sources:
   - official leaderboards (LMArena, the SWE-bench leaderboard, Open LLM Leaderboard archives);
   - replication papers on arXiv;
   - model cards that reveal gating or licence terms;
   - lab posts that retracted or corrected a number.
2. Each line has the same shape as the existing gold files: `id`, `subject`, `text`, `label`, and `docs` (excerpts you write in your own words, max 2 sentences, each with its real `url` and `party`).
   - Never paste long copyrighted passages.
   - Paraphrase, and keep only the fact that matters.
3. **Labels must come from the source, not from running the tool.** Write all labels *before* running the eval. If possible, have someone else (a teammate) label 10 of them blind, and record agreement.
4. Add `"gold_real.jsonl"` to the split loop in `eval/run_eval.py`. Don't add it to the CI-gated tests: real-world misses are information, not failures.
5. Run `python -m eval.run_eval` and `python -m eval.run_eval --llm ollama`.

**Done when:** `eval/results/*.json` include the real split. The README reports real-split numbers next to the synthetic ones, **whatever they are**.

| Failure | Cause | Fix |
|---|---|---|
| Real-split accuracy is low (e.g. 0.6) | Normal: real text is messier | Look at `confusion` in the results JSON. Fix the **pattern**, not the case. Add a general rule plus a unit test, then rerun. Stop after two rounds, or you'll overfit |
| Can't find enough disputed claims | They're scattered | Mix in categories: gated "open" models (easy to verify on Hugging Face), benchmark claims later corrected, speedups with hidden conditions. Even 15 honest cases beat 50 made-up ones |
| Temptation to change a label after seeing the output | Overfitting | Don't. If the label was truly wrong, fix it **and** write a one-line justification in a `note` field |

---

## Phase 5: Automation (n8n) and MCP

### n8n
```powershell
uvicorn app.api.server:app --port 8000
```
1. Run n8n: `npx n8n`, or Docker: `docker run -it --rm -p 5678:5678 n8nio/n8n`.
2. Import `automation/n8n/hype-watch.json` (Workflows → Import from file).
3. Set the environment variables `HERMES_URL` and `TELEGRAM_CHAT_ID`, and add a Telegram credential.
4. Trigger the webhook test with:
   `curl -X POST http://localhost:5678/webhook-test/hermes-claim -H "Content-Type: application/json" -d '{"text":"Quark-2 is fully open-source","subject":"Quark-2"}'`

**Done when:** a Telegram message arrives for a flagged claim. Take a screenshot and save it as `docs/n8n-run.png`.

| Failure | Cause | Fix |
|---|---|---|
| n8n in Docker can't reach `localhost:8000` | Docker networking | Use `HERMES_URL=http://host.docker.internal:8000` |
| Import error "unknown node type" | Older n8n version | Update n8n. Or rebuild the 6 nodes by hand: Schedule, Webhook, HTTP Request, Split Out, HTTP Request, IF, Telegram |
| `$env` access denied in n8n | `N8N_BLOCK_ENV_ACCESS_IN_NODE` is true | Set it to `false`, or hard-code the URL in the HTTP node |
| No Telegram bot | – | Swap the Telegram node for an Email or Discord node. The IF logic stays the same |

### MCP (Claude Desktop / Cursor)
Add to the MCP config:
```json
{"mcpServers": {"hermes": {"command": "python", "args": ["-m", "app.mcp.server"], "cwd": "C:\\Users\\sujay\\Downloads\\hermes"}}}
```
**Done when:** the client lists `audit_claim` and returns a verdict. Save a screenshot as `docs/mcp-run.png`.

Failure: the client shows no tools. Make sure `cwd` is set and `python` is the same interpreter that has the packages: run `where python`, and use the full path if it doesn't match.

---

## Phase 6: Hype Ledger on GitHub Pages

```powershell
python -m app.court "<claim>" --subject <X> --save
python -m app.court.ledger --out docs/index.html
```

Run the first command for each real claim from Phase 4.

1. Commit `docs/index.html`.
2. On GitHub, open **Settings → Pages**, set the source to `v1`, and the folder to `/docs`.
3. Check that the page loads at `https://sk101-art.github.io/hermes/`.

**Done when:** the live page shows real (not fictional) claims, with working evidence links.

| Failure | Cause | Fix |
|---|---|---|
| Page shows 404 | Pages not enabled, or wrong folder | Check Settings → Pages. Wait 1–2 minutes after pushing |
| Ledger is empty | Verdicts saved to a different DB | Run the ledger from the repo root (it reads `data/court.db`), or pass `--db` |
| Repo is private | Pages for private repos needs a paid plan | Make the repo public (the user does this themselves), or host `docs/index.html` on Netlify, like sujayk.netlify.app |

---

## Phase 7: Docs, CI, finish

1. README "Results" table:
   - add the real-split and Ollama numbers;
   - keep the honest caveat paragraph, updated to match the real data;
   - add the n8n and MCP screenshots.
2. Recount the tests (Rule 4) and update `.gitlab-ci.yml` if the count changed.
3. Run the full checks:
   ```powershell
   python -m pytest -q --ignore=tests/test_e2e_playwright.py
   python -m pytest tests/test_contrast_contract.py -q
   git diff --cached | Select-String -Pattern "AIza|ghp_|sk-"
   ```
4. Commit, then push:
   ```powershell
   git push origin v1
   git push gitlab v1
   ```
5. Watch the GitLab pipeline.

| CI failure | Fix |
|---|---|
| `verify_ci_counts.py` count mismatch | Recount (Rule 4) and update every occurrence |
| DB checksum drift (`tech_intel.db` changed) | A test or import wrote to the real DB. Find it with `git diff --stat data/` after running the tests locally. The test must use `tmp_path` |
| `pip install` in CI is slow or times out on torch | Already pulled in by sentence-transformers. Leave it. If it times out, add `--extra-index-url https://download.pytorch.org/whl/cpu` to the CI `pip install` line only |
| Playwright E2E fails | Unrelated to Claim Court, which has no UI routes in the frontend. Check that it also fails on `ad463d1` before touching anything |

**Project is finished when:**
- [ ] all tests pass locally and in CI;
- [ ] the eval reports synthetic and real splits, for rules and Ollama, honestly;
- [ ] the n8n run and MCP run have screenshots in `docs/`;
- [ ] the Hype Ledger is live with real claims;
- [ ] the README matches the numbers in `eval/results/`;
- [ ] no secrets in git history: `git log -p | Select-String "AIza|ghp_"` returns nothing.

Then stop and report back. The user will update the resume and profile card separately.

---

## Fix appendix

**F1. Wrong branch or messy merge.** Run `git merge --abort`, `git checkout v1`, `git reset --hard origin/v1`, then `git pull origin claim-court`. Only reset when there are no uncommitted local changes you need: check `git status` first.

**F2. A Claim Court change breaks old tests.** Claim Court is self-contained in `app/court/`, `eval/`, two route blocks in `app/api/routes.py`, and one tool in `app/mcp/server.py`. Revert just your last change with `git checkout -- <file>`, rather than editing old modules.

**F3. Pip replaced CUDA torch.**
```powershell
pip install --force-reinstall torch==2.5.1+cu121 torchaudio==2.5.1+cu121 --index-url https://download.pytorch.org/whl/cu121
pip install sympy==1.13.1 "filelock>=3.20.1,<4"
```
To stop it happening again, use a venv just for HERMES (`python -m venv .venv`, then `.venv\Scripts\activate`, then `pip install -r requirements.txt`).

**F4. aider-chat dependency warnings.** These were there before Claim Court and are harmless. Ignore them, or move aider to `pipx install aider-chat`.

**F5. A stale daemon lock makes the live health check report `degraded`.** If `Get-Process python` shows no HERMES daemon, run `Remove-Item data\hermes.lock`.

**F6. LLM is unusable** (no GPU, no quota). Use `--llm rules` everywhere. The whole system works without a model; the LLM only helps with messy wording. Say so honestly in the README.

**F7. Unsure whether a label is right.** Prefer `needs_review` or `unsupported` over a confident wrong label. The design goal is that **no bad claim is ever passed as supported** (false-supported rate = 0). Protect that metric above accuracy.
