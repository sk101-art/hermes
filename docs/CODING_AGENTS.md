# HERMES for coding agents

AI coding tools add packages quickly, and sometimes they add one that does not exist, is misspelt, or has a known flaw. HERMES answers one question before anything goes in: may I install this?

## Ask it yourself

```
python -m app.agents.guard npm lodash@4.17.15
python -m app.agents.guard pypi requests
```

The answer is YES, ASK FIRST or NO, with the reason and what to use instead.

## Make it a rule, not a request

An agent can forget a tool. A hook cannot be forgotten: it runs before each command and stops the install when the answer is no.

For Claude Code, put this in `.claude/settings.json` of your project (change the path to your HERMES folder):

```json
{
  "hooks": {
    "PreToolUse": [
      { "matcher": "Bash", "hooks": [{ "type": "command", "command": "python C:/Users/you/hermes/app/agents/guard.py --hook" }] }
    ]
  }
}
```

It reads `npm`, `pnpm`, `yarn`, `bun`, `npx`, `pip`, `pipx`, `uv`, `poetry`, `pdm` and `pipenv` commands. Everything else passes untouched. If HERMES itself has a problem, the command is allowed and a note is shown, so the hook can never lock you out.

## The five tools over MCP

Run `python -m app.mcp.server`.

| Tool | What it answers |
| --- | --- |
| `may_i_install` | Yes, ask first, or no, before adding a package |
| `is_it_safe` | Can this project be deployed, what to fix first, what the Sceptic could not rule out |
| `fixes` | Fixes HERMES already tested: ready, or waiting for a person |
| `test_fix` | Put one fix in line to be tested (HERMES must be running) |
| `ask_hermes` | A question about your projects, answered with sources |

The older tools (news, saved stories, claims) come back with `HERMES_MCP_ALL=1`.

No tool can merge, push, or change a file in your project.

The lists of well-known names come from hugovk/top-pypi-packages and npm-high-impact (MIT).
