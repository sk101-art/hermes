<h1 align="center">HERMES</h1>

<p align="center"><b>AI agents that fix the security holes in your dependencies, and prove each fix before you merge it.</b></p>

<p align="center">
<code>Python</code> · <code>FastAPI</code> · <code>LangGraph</code> · <code>MCP</code> · <code>Gemini / Groq / Ollama</code> · <code>SQLite</code> · <code>Telegram</code> · <code>n8n</code>
</p>

<p align="center"><a href="https://sk101-art.github.io/hermes/"><b>Open the live demo</b></a> · the real interface with recorded results, nothing to install</p>

![HERMES testing a real fix in koa: plan, run, try, Sceptic, Safe to merge](docs/screens/hero.gif)

<p align="center"><sub>A real run on <a href="https://github.com/koajs/koa">koa</a>, sped up from 77 seconds: all 681 tests before and after the update, then a second agent tries to prove the result wrong.</sub></p>

Most scanners hand you a list of warnings. HERMES picks the most urgent one, tries the fix in a private copy, runs your tests before and after, repairs what breaks, and leaves **one button**. The AI may suggest. **Fixed rules decide.**

| **31** | **279** | **104** | **1,288** |
|:---:|:---:|:---:|:---:|
| real open-source projects tested | security findings | tests one bad update would have broken, caught before merge | automated tests behind HERMES |

## See it work

Every picture shows HERMES running on real open-source projects: mitmproxy, excalidraw, koa, httpx and FastAPI's full-stack template.

### Wake up to finished work
![Today: three projects are not safe to deploy, two tested fixes are ready](docs/screens/today.png)

### One project, one answer, one fix
The exact line that loads the bad package, and the update already tested: 598 tests passed before, 598 after.

![mitmproxy: fix before deploy, with a tested lodash update](docs/screens/project.png)

### Ask in plain words, get the lines that prove it
![Ask: is mitmproxy safe to deploy? No, with the code lines beside the answer](docs/screens/ask.png)

### It says no when the answer is no
Two fixes proved, one that breaks httpx's tests, and two it refuses to call safe without more evidence.

![Fix tests: two ready, one breaks the code, two need review](docs/screens/ready.png)

### Your projects on your phone
HERMES runs its own Telegram bot. Tap to test a fix and watch one message move through the steps, or just ask. It answers only you.

![Telegram: the morning picture, a live fix test and a question](docs/screens/phone.png)

<sub>The bot's real messages for the open-source projects above, drawn side by side.</sub>

<details><summary><b>On a real phone</b></summary>

![Real Telegram screenshots: the welcome message, the menu and new projects like yours](docs/screens/phone-real.jpg)

</details>

<table>
<tr>
<td width="50%"><b>Every project by colour</b><br><img src="docs/screens/projects.png" alt="All projects, coloured by verdict"></td>
<td width="50%"><b>Projects like yours, searched daily</b><br><img src="docs/screens/similar.png" alt="Similar projects found for excalidraw"></td>
</tr>
</table>

## How the agents work

```mermaid
flowchart LR
  A[Cartographer<br/>reads your project] --> B[Scout<br/>public security data]
  B --> C[Guardian<br/>does it reach your code?]
  C --> D[Proof agent<br/>plan, try, repair]
  D -- up to 3 tries --> D
  D --> E[Sceptic<br/>tries to prove it wrong]
  E --> F{Fixed rules<br/>decide}
  F -->|Safe to merge| G[Local branch,<br/>one tap]
  F -->|Breaks tests| H[Remembered for<br/>the next plan]
  F -->|Review needed| I[You look,<br/>with the reason]
```

- **Tests that must earn their place.** For a project without tests, the AI writes some. A test counts only if it passes on your version **and fails when the package is broken on purpose**.
- **Two witnesses.** Reading the code can never lower the urgency by itself. A test run must also show that the unsafe function never ran.
- **A Sceptic with one job.** Is the old version still hidden somewhere? Were tests skipped? Do your tests even use this package?
- **Memory.** A fix that failed here before changes the next plan.
- **Hard limits.** HERMES never merges, never pushes and never edits a file in your folder.

## Automation, from a new flaw to your phone

```mermaid
flowchart LR
  A[A new flaw is published<br/>or your code changes] --> B[HERMES picks the<br/>most urgent fix]
  B --> C[Private copy:<br/>install, set up, build, test]
  C --> D{Fixed rules}
  D -->|proved| E[Telegram: a fix is ready<br/>Create branch]
  D -->|not proved| F[Telegram: why not<br/>Test again]
  E --> G[You review and merge]
```

| When | What happens by itself |
|---|---|
| Every morning | A picture of every project, coloured by verdict |
| A serious new flaw appears | A message with what to do |
| You allow a project to prepare fixes | HERMES tests them and reports **every** result, not only the good ones |
| Every day | A search for new projects like yours, sent as one message |
| At night | Silence. What waited comes in the morning |

You choose how far it goes for each project: **look only**, **prepare fixes**, or **prepare and tell me**.

**Safe by design.** Private copies get no keys and never your real `.env` files. Other packages cannot run install scripts there. Builds and tests run with web access blocked. The bot obeys one chat, and it cannot merge or push.

## Measured, not promised

| What was measured | Result |
|---|---|
| Public repositories scanned, each at a fixed commit | **31 of 31** |
| Urgent findings confirmed against the OSV database, for the exact version used | **87 of 88** |
| Fix tests on those repositories | **4** proved safe, **2** caught breaking tests, **18** sent to a person |
| Wrong "your code never calls this" answers on 60 trap programs | **0** |
| Mistakes planted in fix results that the Sceptic caught | **30 of 30** |
| Known-bad and look-alike package names let through by the install guard | **0 of 50** |
| Claim Court on 20 real AI claims, against the first version | **75%** correct, up from 45%, with **0** false "supported" |

<sub>What these do not show: no person has checked the findings yet, the traps and planted mistakes were written by the author, and 5 of the 18 were stopped by a free AI limit. The full report, with every reason, is in <a href="docs/BENCHMARK.md">docs/BENCHMARK.md</a>.</sub>

## More than fixes

- **A guard for coding agents.** Claude Code, Cursor and others ask `may_i_install` through MCP before adding a package, or a hook asks for them. [Set it up](docs/CODING_AGENTS.md)
- **Claim Court.** A LangGraph agent that checks AI launch claims such as "scores 71% on SWE-bench Pro" against independent evidence. A company's own words never count as proof. [How it works](docs/CLAIM_COURT.md)
- **Automation without glue code.** Five ready n8n workflows: every event sorted, a Sunday report, a gate that stops an unsafe deploy, Ask from anywhere, and false news claims. No keys or tokens inside.
- **Reports other tools read.** Exports OpenVEX and SARIF.

## Run it

```bash
git clone https://github.com/sk101-art/hermes && cd hermes
pip install -r requirements.txt
cd frontend && npm install && npm run build && cd ..
python -m app.api.server --port 8765     # then open http://127.0.0.1:8765
```

On Windows, `start.bat` starts everything. `python -m app.doctor` says what works on your computer.

**It works with no keys at all.** Free AI keys (Gemini, Groq, OpenRouter, NVIDIA, Cerebras, or Ollama on your own computer) let it write tests and repairs. Copy `config/llm.env.example` to `config/llm.env`.

**Telegram:** put `TELEGRAM_BOT_TOKEN` in `config/llm.env`, restart, send `/start` to your bot and put the number it answers in `TELEGRAM_CHAT_ID`.

**n8n (optional):** import the files in `automation/n8n/` and press Publish.

| Template | What it does |
|---|---|
| `hermes-events.json` | Every event, sorted, with empty places for Slack, email, Sheets or Jira |
| `hermes-weekly.json` | Sunday report on your phone |
| `hermes-deploy-gate.json` | Your deploy script asks first: 200 to go on, 409 with the reason to stop |
| `hermes-ask.json` | Ask HERMES from a phone shortcut, a form or a chat tool |
| `hype-watch.json` | Tech claims that do not hold up, sent to your phone |

## Tests

```bash
python -m pytest -q --ignore=tests/test_e2e_playwright.py   # 983 backend and contrast tests
cd frontend && npm test                                     # 288 interface tests
python -m pytest tests/test_e2e_playwright.py               # 17 tests in a real browser
python -m eval.bench.run_bench --auto-label --prove 1       # the 31-repository benchmark
```

Never run tests that write data against `data/tech_intel.db`: its checksum is checked in CI.

## Inside

```
app/agents/     project agents: Scout, Guardian, Proof, Sceptic, Missions, Telegram bot, install guard
app/court/      Claim Court (LangGraph)
app/mcp/        tools for coding agents
eval/           benchmark, trap programs, claim test sets
frontend/       the interface (no framework)
automation/     n8n workflows
```

## Status

**Version 1 is complete (December 2026).** No new features are planned. Known limits: a project whose tests need a database is reported as "could not run" and has to be checked in its own pipeline, and writing tests with AI depends on free daily limits.

More: [benchmark](docs/BENCHMARK.md) · [coding agents](docs/CODING_AGENTS.md) · [Claim Court](docs/CLAIM_COURT.md) · [news engine](docs/NEWS_ENGINE.md)
