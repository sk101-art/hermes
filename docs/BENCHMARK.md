# HERMES benchmark

HERMES scanned 31 of 31 public repositories, each pinned to an exact commit (list: eval/bench/repos.jsonl). Network on.

This run was made without an AI key, so HERMES could not write tests or repair code. The accuracy check against OSV was not possible from the machine that ran it; run it again with `--auto-label` to fill that line in.

## Results in plain English

- Security findings: 287; marked urgent (fix now or fix soon): 66.
- Of all security findings, 47 out of 100 were moved out of the urgent list because HERMES judged that they only affect build or test tools (a person has not confirmed this yet).
- Function-level check: the vulnerable function was called in 14 findings, never called in 12 (this alone never lowers the urgency), and could not be decided in 9.
- Accuracy of urgent findings (share that are real problems for the exact version used): not measured yet, based on 0 checked findings (0 checked by a person; the rest re-checked automatically against OSV version ranges).
- Fix tests: 4 safe to merge, 19 need review, 1 break tests (out of 88 findings with an automatic fix).
- Typical time per repository: 22.3 seconds.
- Repositories where some source could not be reached: 27 (their numbers may be low).

## Why the fix tests ended the way they did

- 6 times: The project could not be installed in a clean copy even before the update, so nothing could be tested.
- 2 times: Some of your tests were already failing before the update. None got worse, but that is not enough to call it safe.
- 2 times: It installs. There are no tests, so HERMES cannot say more without writing some (that needs an AI key).
- 2 times: The project did not build before the update either, so the fix could not be judged.
- 2 times: It installs and builds. There are no tests, so HERMES cannot say more without writing some (that needs an AI key).
- 1 time: It installs and builds, and all 3 ways your code uses axios still exist. There are no tests, so HERMES cannot say more without writing some (that needs an AI key).
- 1 time: 1 of your tests passed before and fails after the update.
- 1 time: Installs and passes all 379 of your tests, the same as before, 1 recorded calls gave the same result.
- 1 time: Installs, builds and passes all 598 of your tests, the same as before.
- 1 time: Installs, builds and passes all 956 of your tests, the same as before, 50 recorded calls gave the same result.
- 1 time: It installs and builds, and all 4 ways your code uses next still exist. There are no tests, so HERMES cannot say more without writing some (that needs an AI key).
- 1 time: It installs, and the one way your code uses @cypress/request still exists. There are no tests, so HERMES cannot say more without writing some (that needs an AI key).
- 1 time: The new version could not be installed together with your other packages.
- 1 time: Installs, builds and passes all 681 of your tests, the same as before.
- 1 time: npm could not move these packages to safe versions by itself. They need a larger upgrade.

## Repositories whose JavaScript was not fully checked

facebook/create-react-app. Their numbers are too low.

## How to reproduce

```
python -m eval.bench.run_bench --auto-label --prove 1
```

Automatic labels only check whether the advisory's version range includes the version used. Whether code is shipped or build-only, and whether the vulnerable function is reached, must be checked by a person for a sample (set labelled_by to human in eval/bench/labels.jsonl).
