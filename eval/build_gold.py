"""Writes eval/gold_dev.jsonl and eval/gold_heldout.jsonl.

Each case: a claim text, the subject, offline evidence documents and the label a careful
human auditor would give. Systems are fictional so no real vendor is mislabelled.
The held-out split uses different wording, numbers and traps than the dev split, and
was not used while writing the rules.
"""
import json
from pathlib import Path

I, V, A = "independent", "vendor", "artifact"


def doc(i, excerpt, party=I, title="", url=None):
    return {"id": f"ev:{i}", "excerpt": excerpt, "party": party, "title": title, "url": url or f"https://example.org/{i}"}


DEV = [
    dict(id="d01", subject="NovaCoder-7B", text="NovaCoder-7B scores 71.2% on SWE-bench Pro.", label="contradicted",
         docs=[doc("d01a", "We could not reproduce the reported 71.2% on SWE-bench Pro for NovaCoder-7B. With the public harness it reached 58.4% on SWE-bench Pro.")]),
    dict(id="d02", subject="Lumen-3", text="Lumen-3 reaches 88.1% on GPQA Diamond.", label="supported",
         docs=[doc("d02a", "Independent evaluators reproduced the reported result: Lumen-3 scored 87.6% on GPQA Diamond in our runs.")]),
    dict(id="d03", subject="Orca-Mini-2", text="Orca-Mini-2 achieves 64.0% on LiveCodeBench.", label="unsupported",
         docs=[doc("d03a", "Orca-Mini-2 achieves 64.0% on LiveCodeBench, our best result yet.", party=V)]),
    dict(id="d04", subject="Vela-9B", text="Vela-9B scores 52.3% on Terminal-Bench.", label="overstated",
         docs=[doc("d04a", "Vela-9B scores 52.3% on Terminal-Bench, but only with tool use and best-of-8 sampling in a custom harness.")]),
    dict(id="d05", subject="Quill-1", text="Quill-1 ships with open weights under Apache 2.0.", label="overstated",
         docs=[doc("d05a", "Model acme/quill-1 is listed. Gated: True. License: other. Downloads: 120. Files: 9.", party=A, title="Hugging Face: acme/quill-1")]),
    dict(id="d06", subject="Quark-2", text="Quark-2 is fully open-source and the code is released.", label="contradicted",
         docs=[doc("d06a", "GitHub returns 404 for quark-ai/quark-2: repository is missing or private.", party=A, title="quark-ai/quark-2 not found")]),
    dict(id="d07", subject="Tessera", text="Tessera runs 3x faster than llama.cpp on CPU inference.", label="overstated",
         docs=[doc("d07a", "In our benchmarks Tessera was 3x faster only on a subset of quantized 4-bit models; on fp16 it matched llama.cpp.")]),
    dict(id="d08", subject="Halo-Reason", text="Halo-Reason demonstrates human-level reasoning.", label="overstated",
         docs=[doc("d08a", "Independent evaluators reproduced Halo-Reason results on ARC-AGI: its scores are consistent with the reported numbers.")]),
    dict(id="d09", subject="Pico-LM", text="Pico-LM achieves 41.0% on MMLU-Pro.", label="needs_review",
         docs=[doc("d09a", "We reproduced the reported result: Pico-LM scored 40.6% on MMLU-Pro."),
               doc("d09b", "Pico-LM results did not hold in our tests; it reached 33.2% on MMLU-Pro.")]),
    dict(id="d10", subject="Stratus-12B", text="Stratus-12B scores 92.4% on GSM8K.", label="overstated",
         docs=[doc("d10a", "Independent evaluators confirmed the reported 92.4% for Stratus-12B on GSM8K.")]),
    dict(id="d11", subject="Ember", text="Ember beats Granite-X on HumanEval with 81.0%.", label="unsupported",
         docs=[doc("d11a", "Granite-X remains a strong baseline on many coding tasks.")]),
    dict(id="d12", subject="Kite-7B", text="Kite-7B weights are released under the MIT license.", label="supported",
         docs=[doc("d12a", "Model kite/kite-7b is listed. Gated: False. License: mit. Downloads: 48000. Files: 14.", party=A, title="Hugging Face: kite/kite-7b")]),
]

HELDOUT = [
    dict(id="h01", subject="Atlas-Code", text="Atlas-Code hits 66.5% on SWE-bench Pro, outperforming GPT-Class models.", label="contradicted",
         docs=[doc("h01a", "Our replication of Atlas-Code on SWE-bench Pro lands at 49.9%, well below the claimed 66.5%."),
               doc("h01b", "Atlas-Code announced 66.5% on SWE-bench Pro today.", party=V)]),
    dict(id="h02", subject="Mira-2", text="Mira-2 posts 79.3% on AIME 2025.", label="supported",
         docs=[doc("h02a", "The public leaderboard shows Mira-2 at 79.0% on AIME 2025 under the standard setup; we reproduced this.")]),
    dict(id="h03", subject="Delta-S", text="Delta-S delivers 5x lower latency than vLLM.", label="overstated",
         docs=[doc("h03a", "Delta-S was 5x lower latency only when using batch size 1 on A100s; at realistic batch sizes the gap disappeared.")]),
    dict(id="h04", subject="Nimbus-4", text="Nimbus-4 is open-weights.", label="supported",
         docs=[doc("h04a", "Model nimbus/nimbus-4 is listed. Gated: False. License: apache-2.0. Downloads: 9100. Files: 22.", party=A, title="Hugging Face: nimbus/nimbus-4")]),
    dict(id="h05", subject="Zephyrus", text="Zephyrus open-source release includes full training code.", label="contradicted",
         docs=[doc("h05a", "Hugging Face returns 404 for zeph/zephyrus: weights are not publicly available.", party=A, title="zeph/zephyrus not found")]),
    dict(id="h06", subject="Prism-8B", text="Prism-8B reaches 58.0% on GPQA Diamond.", label="unsupported",
         docs=[doc("h06a", "Prism-8B reaches 58.0% on GPQA Diamond, according to the launch post.", party=V),
               doc("h06b", "Several new 8B models were released this week, including Lattice-8B.")]),
    dict(id="h07", subject="Corvid", text="Corvid achieves superhuman performance in software engineering.", label="unsupported",
         docs=[doc("h07a", "Corvid launches with a polished demo video.", party=V)]),
    dict(id="h08", subject="Sable-3", text="Sable-3 scores 44.7% on OSWorld.", label="overstated",
         docs=[doc("h08a", "Sable-3's 44.7% on OSWorld was measured with extended thinking at the highest effort setting, which the announcement omits.")]),
    dict(id="h09", subject="Fable-Lite", text="Fable-Lite scores 73.0% on MMLU.", label="overstated",
         docs=[doc("h09a", "We reproduced Fable-Lite at 72.8% on MMLU using the standard 5-shot prompt.")]),
    dict(id="h10", subject="Rune-6", text="Rune-6 gets 35.1% on Humanity's Last Exam.", label="needs_review",
         docs=[doc("h10a", "Independently verified: Rune-6 scored 35.4% on Humanity's Last Exam."),
               doc("h10b", "Our run found Rune-6 at 28.0% on Humanity's Last Exam; results did not hold.")]),
    dict(id="h11", subject="Gale-2", text="Gale-2 runs 2x faster than its predecessor.", label="supported",
         docs=[doc("h11a", "We independently confirmed Gale-2 is 2x faster than Gale-1 on the same hardware and settings.")]),
    dict(id="h12", subject="Onyx-Vision", text="Onyx-Vision scores 70.2% on MMMU.", label="contradicted",
         docs=[doc("h12a", "Contamination found: 18% of MMMU test items appear in Onyx-Vision's training mix; the reported score is inflated.")]),
]


def main():
    out = Path(__file__).parent
    for name, rows in (("gold_dev.jsonl", DEV), ("gold_heldout.jsonl", HELDOUT)):
        with open(out / name, "w", encoding="utf-8") as f:
            for r in rows:
                f.write(json.dumps(r) + "\n")
    print(f"dev={len(DEV)} heldout={len(HELDOUT)}")


if __name__ == "__main__":
    main()
