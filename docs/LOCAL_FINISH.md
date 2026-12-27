# HERMES: finish on the local machine

Audience: a coding agent in `C:\Users\sujay\Downloads\hermes` (Windows, PowerShell, Python 3.11 user-site,
CUDA torch 2.5.1+cu121). Everything that can be built and tested in a sandbox is already done and pushed to
`v1`. This runbook covers only what needs the real machine: live network, Ollama, n8n with Telegram,
screenshots and the GitLab push.

Do the phases in order. Each phase ends with **Done when**. Report a 3-line status after each phase.

---

## 0. Rules (never break)

1. Branch `v1` only. Never merge or pull `main`.
2. Secrets (Telegram bot token, `GITHUB_TOKEN`, `GEMINI_API_KEY`) live only in environment variables, n8n's
   credential store, or the git-ignored `config/llm.env`. Never print them, commit them or paste them in chat.
   Before every commit, `git diff --cached | Select-String -Pattern "AIza|ghp_|sk-|bot[0-9]{6,}:"` must print nothing.
3. Never let pip replace `torch 2.5.1+cu121`. If install output shows `Uninstalling torch`, fix it at once:
   `pip install --force-reinstall torch==2.5.1+cu121 torchaudio==2.5.1+cu121 --index-url https://download.pytorch.org/whl/cu121`,
   then `pip install sympy==1.13.1 "filelock>=3.20.1,<4"`.
4. CI counts are exact: backend **505**, frontend **243**, contrast 96, Playwright 17. If you add or remove
   tests, recount and update every occurrence in `.gitlab-ci.yml`. Recount with:
   `python -m pytest tests/ --ignore=tests/test_e2e_playwright.py --ignore=tests/test_contrast_contract.py -q --co | Select-Object -Last 1`
   and `cd frontend; npm test 2>&1 | Select-String "^# tests"`.
5. Never weaken a Claim Court guard: schema validation, verbatim quotes, real citation IDs, vendor evidence
   not counted, agent tool or argument checks, the step budget, the safety-net plan.
6. Ask the user before pushing, making a repo public, or enabling GitHub Pages.

---

## Phase 1: Sync and verify

```powershell
git checkout v1
git pull origin v1
git log --oneline -1          # expect 4179712 or newer
python -c "import torch; print(torch.__version__, torch.cuda.is_available())"   # 2.5.1+cu121 True
pip install "langgraph>=1.0" "mcp>=1.2,<2"     # NOT -r requirements.txt if it would touch torch
python -m pytest -q --ignore=tests/test_e2e_playwright.py                       # expect 601 passed
cd frontend; npm ci; npm test; npm run build; cd ..                             # expect 243 pass
python -m eval.run_eval                                                         # real: court 0.75 acc, 0.00 false-supported
```

**Done when:** all of the above match.

| Failure | Fix |
|---|---|
| Health tests say `degraded` | Pull again: commit `30cf389` isolates them. A stale `data\hermes.lock` with no running daemon can be deleted. |
| `npm ci` fails | Delete `frontend\node_modules` and retry. Node 20+ needed. |
| Test count is off by a few | You're on an old commit. Pull again. |

---

## Phase 2: The daily cycle on real data

```powershell
start.bat
```

1. In the **HERMES Daemon** window, find `Startup daily catch-up executed` or
   `skipped: ALREADY_COMPLETED_TODAY`.
2. Open `http://127.0.0.1:5173/#/court` and press **Sync Data**. Wait for it to finish.
3. Open a few verdict cards → **Evidence & checklist** → check **How the agent investigated** shows steps.
4. Open `http://127.0.0.1:5173/#/today` and check the GitHub items are now real projects (hundreds or
   thousands of stars), not 0-star repos. Only events ingested after the fix are filtered. Old ones age out.

**Done when:** Claim Court shows at least 5 verdicts from real events, each with a source link and an agent
trace. Save screenshots as `docs/screens/court.png` and `docs/screens/today.png`.

| Failure | Cause | Fix |
|---|---|---|
| No Claim Court in the sidebar | Old frontend | You're on 5173 (dev server): pull again and restart the frontend window. On 8765, run `npm run build` first. Hard refresh with Ctrl+F5. |
| Claim Court shows "No verdicts yet" after Sync | No recent event made a checkable claim | Normal on quiet days in rules mode. Set `$env:HERMES_COURT_LLM="ollama"` before `start.bat` (Phase 3) so the LLM extractor catches more. Or check `logs\hermes.log` for `Claim Court:` lines. |
| Sync Data says unknown scope (422) | API running old code | Close the Backend API window and rerun `start.bat`. |
| Verdicts are all `unsupported` | GitHub rate limit (60 requests/hour unauthenticated) | Create a read-only `GITHUB_TOKEN` with no scopes and set it in `config/llm.env`. |

---

## Phase 3: The agent with a real model

```powershell
ollama pull qwen2.5:7b          # 3b often fails the tool-call schema; 7b is the target
$env:HERMES_COURT_LLM="ollama"
$env:HERMES_COURT_MODEL="qwen2.5:7b"
python -m app.court "NovaCoder-7B scores 71.2% on SWE-bench Pro" --subject NovaCoder-7B --llm ollama
python -m eval.run_eval --llm ollama
```

In the CLI output (or the UI trace), steps marked `llm` are the model choosing tools. Steps marked `plan` mean
the model didn't search and the safety net ran.

**Done when:** at least one real claim shows 2 or more `llm` steps. The Ollama eval is saved to
`eval/results/eval_ollama.json`. README reports `llm_overrides` and how many hunter steps were model-chosen
**truthfully, even if small**.

| Failure | Fix |
|---|---|
| Every trace shows only `plan` steps | The model fails the `ToolCall` schema. Try `qwen2.5:7b` or `llama3.1:8b`, or Gemini (`$env:HERMES_COURT_LLM="gemini"` with the key in `config/llm.env`). |
| Too slow (>2 min per claim) | Lower the budget: in `app/court/agents.py`, `hunt_evidence_agent(..., max_steps=4)`. Keep the test `test_hunter_budget_is_hard` passing. |
| VRAM full | Close other model servers. Use the 3b model for the daily stage and 7b only for the eval. |

---

## Phase 4: n8n alerts (verified in a sandbox, now set up for real)

1. Install: `npm install -g n8n` (needs Node 20–24), then run `n8n --version`.
2. Telegram bot: in Telegram, message **@BotFather** → `/newbot` → copy the token. **The user enters the token
   in n8n themselves. Never type it.** Send your bot any message, then open
   `https://api.telegram.org/bot<TOKEN>/getUpdates` in a browser (user does this) to read `chat.id`.
3. Start n8n once with `n8n start`, open `http://127.0.0.1:5678`, and create the owner account (user does this).
4. **Workflows → Import from file** → `automation/n8n/hype-watch.json`.
5. Open **Telegram alert** → Credentials → **Create new** → paste the bot token (user does this).
6. Set the environment variable `TELEGRAM_CHAT_ID` for n8n. Simplest: before `start.bat`, run
   `setx TELEGRAM_CHAT_ID <id>` and open a new terminal. If n8n blocks `$env`, set
   `N8N_BLOCK_ENV_ACCESS_IN_NODE=false` the same way, or type the chat id straight into the node.
7. Press **Publish** (top right) so the production webhook `/webhook/hermes-verdicts` is live.
8. Close n8n and rerun `start.bat`. It now starts n8n and sets `HERMES_N8N_WEBHOOK` for the daemon.
9. Test without waiting for a real flag:
   ```powershell
   python -c "from app.court.daily import notify_n8n; print(notify_n8n([{'label':'contradicted','confidence':0.7,'rationale':'Test alert from HERMES.','claim':{'text':'Test claim','subject':'Test','source_url':'https://example.org'}}], {'audited':1}, url='http://127.0.0.1:5678/webhook/hermes-verdicts'))"
   ```
   Expected: `sent`, and a Telegram message arrives.

**Done when:** the Telegram message arrives from the test, **and** from a real Sync Data that flags something.
Save screenshots: `docs/screens/n8n-workflow.png` (the canvas) and `docs/screens/telegram-alert.png`.

| Failure | Cause | Fix |
|---|---|---|
| `notify_n8n` returns `http_404` | Workflow not published, or `/webhook-test/` vs `/webhook/` mixed up | Press Publish. HERMES uses the production path `/webhook/hermes-verdicts`. |
| Returns `failed:ConnectionError` | n8n not running | Start it (start.bat does this once `n8n` is on PATH). |
| `disabled` in the daily run summary | `HERMES_N8N_WEBHOOK` not set in the daemon window | Rerun `start.bat` after installing n8n, or `setx HERMES_N8N_WEBHOOK http://127.0.0.1:5678/webhook/hermes-verdicts`. |
| Telegram node errors `chat not found` | Wrong chat id, or bot never messaged | Message the bot first and re-read `getUpdates`. |
| "Unknown node type" on import | n8n older than 1.x | `npm install -g n8n@latest`. |

---

## Phase 5: Blind evaluation (needs a teammate)

Hand `eval/BLIND_SET.md` to a teammate who has **not** seen the code. They create `eval/gold_blind.jsonl`
(20 claims) from `eval/gold_blind_TEMPLATE.jsonl`. Only then run `python -m eval.run_eval` (and `--llm ollama`).

**Done when:** the `blind` split appears in `eval/results/*.json`, and the README reports its numbers as the
primary honest result, **whatever they are**. Don't tune rules on the blind set. If you fix something
afterwards, the blind numbers stay as they were reported, and you note the fix separately.

---

## Phase 6: Docs, push, finish

1. README:
   - Results: synthetic sets as a sanity check; real-20 noted as partly tuned; blind-20 as the headline,
     if done.
   - Architecture: daily cycle → Claim Court stage → agent loop → verdict store → UI and n8n alerts.
   - Add the screenshots from `docs/screens/`.
2. Recount the tests (Rule 4), then run `python -m pytest -q --ignore=tests/test_e2e_playwright.py` and
   `cd frontend; npm test`.
3. Secret check (Rule 2), then commit.
4. **Ask the user**, then push: `git push origin v1` and `git push gitlab v1`.
5. Watch the GitLab pipeline. All 3 stages must be green.

**Final checklist:**
- [ ] Daily run on real data, with a Claim Court screenshot
- [ ] At least one verdict with 2+ model-chosen agent steps
- [ ] n8n → Telegram alert received, with screenshots
- [ ] Blind set scored (or clearly marked pending)
- [ ] README numbers match `eval/results/`
- [ ] Pipeline green on GitLab, pushed to GitHub

Then stop and report. The user will update the resume separately.
