# HERMES v4 + v5: what changed and how to use it

## Proven fixes ("Test this fix")
On any card with an automatic fix, press **Test this fix**. HERMES copies the project to a private folder,
installs the current and the fixed version in clean environments, builds, and runs the project's own tests
before and after. API keys are removed and the network is cut for build and test steps. Your folder is never
changed. The verdict is decided by rules:

| Verdict | Meaning |
|---|---|
| Safe to merge | installs, builds and passes every test, the same as before |
| Breaks tests | a test that passed before now fails (names and output shown), or the build breaks |
| Review needed | no tests, tests already failing, install failed, or tests took longer than 10 minutes |

**Create fix branch** then makes a local branch whose commit message contains this proof. Nothing is pushed.
Timeout: `HERMES_PROOF_TIMEOUT` (seconds, default 600).

## Does your code call the vulnerable function?
Python is read with the standard `ast` module: imports and aliases, calls, and which of your functions reach the
call from a web route, CLI command, `main` or module top level. JavaScript/TypeScript uses import-alias tracking
and call patterns. Called: severity kept and the path shown. Never called: lowered one level. Dynamic code: kept,
with the reason. Severity is never raised by this step. Tests are not counted as reachable.

## One source of truth
`/v2/projects` computes every project number live from open findings (one counting rule: only problems in what the
app runs count toward a rating; build/test-only problems are shown separately). The Daily Brief tiles, Project
Health matrix and project pages all use it. A trust-check test fails the build on contradictions, jargon or raw
markdown.

## Instant updates
With the optional `watchdog` package (`pip install watchdog`), a file save wakes the Synchronizer immediately; a
burst of saves becomes one re-scan. Adding or archiving a project wakes it too. Without `watchdog` it checks every
10 seconds.

## Benchmark
`python -m eval.bench.run_bench --auto-label --prove 1` scans 31 public repositories pinned to exact commits
(`eval/bench/repos.jsonl`) and writes plain-English results to `docs/BENCHMARK.md`.
