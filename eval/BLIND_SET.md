# Blind evaluation set: instructions for the labeller

The existing real-claims score was measured by the same person who wrote the rules, so it is
optimistic. This set fixes that: **you label claims without ever looking at HERMES's code,
rules or outputs.**

## Rules

1. **Don't run HERMES or open `app/court/`** until all labels are written and committed.
2. Pick **20 real AI release claims** from 2025–2026: vendor blog posts, model cards, launch tweets
   quoted in articles. Mix them up:
   - about 5 benchmark scores (e.g. "X scores 74% on SWE-bench Verified")
   - about 5 "open weights / open source" claims (check the Hugging Face or GitHub page yourself)
   - about 5 speed or efficiency claims ("2x faster than…")
   - about 5 comparisons ("beats GPT-4o on…")
3. For each claim, find 1–3 pieces of evidence (leaderboards, replication papers, the actual model
   page, critical write-ups) and summarise each **in your own words**, in at most 2 sentences.
   Never paste whole paragraphs.
4. Choose the label from the evidence:
   - **supported**: independent evidence confirms it as stated
   - **overstated**: true only under conditions the claim hides (gated weights, special harness,
     best-of-N, a subset of tasks)
   - **contradicted**: independent evidence shows a clearly different result, or the artifact is missing
   - **unsupported**: only the vendor says so; nothing independent found
   - **needs_review**: independent sources genuinely disagree
5. Write `label_reason` before you move to the next claim, and never change a label later.

## Format

Copy `gold_blind_TEMPLATE.jsonl` to `gold_blind.jsonl`, one claim per line. Then run:

```powershell
python -m eval.run_eval
```

The `blind` split appears automatically. Report its numbers in the README **whatever they are**.
