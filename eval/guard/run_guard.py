"""How often does the install guard get it right? Real lookups, no saved answers.

  python -m eval.guard.run_guard
"""
import json
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from app.agents.guard import may_i_install


def main() -> None:
    d = json.loads((Path(__file__).parent / "names.json").read_text(encoding="utf-8"))
    with ThreadPoolExecutor(max_workers=10) as ex:
        good = list(ex.map(lambda x: may_i_install(*x), d["good"]))
        bad = list(ex.map(lambda x: may_i_install(*x), d["bad"]))
    stopped = [r for r in good if r["answer"] != "yes"]
    lookalike = [r for r in stopped if "mix up" in r["reason"] or "looks like" in r["reason"] or "exist" in r["reason"]]
    through = [r for r in bad if r["answer"] == "yes"]
    print(f"Real packages: {len(good)}. Let through: {len(good) - len(stopped)}. Stopped or questioned: {len(stopped)}, of which wrongly for their name: {len(lookalike)}")
    for r in stopped:
        print("   ", r["answer"], r["reason"][:150])
    print(f"Bad names: {len(bad)}. Stopped: {sum(r['answer'] == 'no' for r in bad)}. Questioned: {sum(r['answer'] == 'ask' for r in bad)}. Let through: {len(through)}")
    for r in bad:
        if r["answer"] != "no":
            print("   ", r["answer"], r["reason"][:150])


if __name__ == "__main__":
    main()
