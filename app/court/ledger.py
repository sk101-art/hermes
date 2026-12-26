"""Builds the Hype Ledger: one static HTML page of every stored verdict.

  python -m app.court.ledger --out docs/index.html     (GitHub Pages serves docs/)
"""
from __future__ import annotations

import argparse
import html
import json
from collections import Counter
from pathlib import Path
from typing import Dict, List

from app.court.service import VerdictStore

TONE = {"supported": "#1f7a4d", "overstated": "#a86400", "contradicted": "#b3261e",
        "unsupported": "#5f6368", "needs_review": "#6b3fa0"}


def render(rows: List[Dict], title: str = "Hype Ledger") -> str:
    rows = [r for r in rows if (r.get("claim", {}).get("source_url") or "").strip()]
    counts = Counter(r["label"] for r in rows)
    chips = "".join(f'<span class="chip" style="--c:{TONE[k]}">{k.replace("_", " ")} <b>{counts.get(k, 0)}</b></span>' for k in TONE)
    cards = []
    for r in rows:
        src = (r["claim"].get("source_url") or "").strip()
        ev = "".join(
            f'<li><span class="st {e["stance"]}">{e["stance"]}</span> <a href="{html.escape(e["url"] or "#")}">{html.escape(e["title"] or e["id"])}</a>'
            + (f'<q>{html.escape(e["quote"])}</q>' if e.get("quote") else "") + "</li>"
            for e in r["evidence"] if e["stance"] != "neutral")
        checks = "".join(f'<li class="{c["status"]}">{html.escape(c["check"])}: {html.escape(c["note"])}</li>' for c in r["checks"])
        cards.append(f"""
<article data-label="{r['label']}">
  <header><span class="lab" style="--c:{TONE[r['label']]}">{r['label'].replace('_', ' ')}</span>
  <span class="conf">confidence {r['confidence']:.2f}</span><span class="sub">{html.escape(r['claim'].get('subject') or '')}</span></header>
  <h2>{html.escape(r['claim']['text'])}</h2>
  <p class="src">Source: <a href="{html.escape(src)}">{html.escape(src)}</a></p>
  <p>{html.escape(r['rationale'])}</p>
  <details><summary>Evidence and checklist</summary><ul class="ev">{ev or '<li>No independent evidence found.</li>'}</ul><ul class="ck">{checks}</ul></details>
</article>""")
    return f"""<!DOCTYPE html><html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>{title}</title><style>
:root{{--bg:#f7f6f2;--ink:#1b1b1a;--mute:#6a6a66;--line:#dedcd4}}
@media(prefers-color-scheme:dark){{:root{{--bg:#151514;--ink:#ecebe6;--mute:#9b9a94;--line:#2c2c2a}}}}
*{{box-sizing:border-box}}body{{margin:0;background:var(--bg);color:var(--ink);font:15px/1.55 system-ui,sans-serif}}
main{{max-width:860px;margin:0 auto;padding:48px 20px}}h1{{font-size:30px;margin:0 0 6px;letter-spacing:-.02em}}
.lede{{color:var(--mute);margin:0 0 22px}}.chips{{display:flex;flex-wrap:wrap;gap:8px;margin-bottom:28px}}
.chip{{border:1px solid var(--line);border-left:4px solid var(--c);padding:4px 10px;border-radius:6px;cursor:pointer;font-size:13px}}
article{{border-top:1px solid var(--line);padding:20px 0}}header{{display:flex;gap:12px;align-items:center;font-size:12px;color:var(--mute)}}
.lab{{color:#fff;background:var(--c);padding:2px 8px;border-radius:4px;text-transform:uppercase;letter-spacing:.05em;font-weight:600}}
h2{{font-size:18px;margin:8px 0 4px}}p{{margin:0 0 6px}}summary{{cursor:pointer;color:var(--mute);font-size:13px}}
ul{{padding-left:18px;font-size:13px}}q{{display:block;color:var(--mute);margin:2px 0 6px}}a{{color:inherit}}
.st{{font-weight:600}}.contradicts{{color:#b3261e}}.supports{{color:#1f7a4d}}.narrows{{color:#a86400}}.ck .fail{{color:#b3261e}}
</style></head><body><main>
<h1>{title}</h1><p class="lede">AI release claims, checked against artifacts and independent evidence. Vendor statements never count as proof.
{len(rows)} claims audited by HERMES Claim Court.</p>
<div class="chips">{chips}</div>{''.join(cards) or '<p>No verdicts yet. Run <code>python -m app.court "..." --save</code>.</p>'}
</main><script>
document.querySelectorAll('.chip').forEach(c=>c.onclick=()=>{{const k=c.textContent.trim().split(' ').slice(0,-1).join('_');
document.querySelectorAll('article').forEach(a=>a.style.display=(a.dataset.label===k||a.style.display==='none'&&c.dataset.on)?'':'none');
c.dataset.on=c.dataset.on?'':'1';if(!c.dataset.on)document.querySelectorAll('article').forEach(a=>a.style.display='')}});
</script></body></html>"""


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--db", default="data/court.db")
    ap.add_argument("--out", default="docs/index.html")
    ap.add_argument("--from-json", help="build from an eval results file instead of the DB (demo)")
    a = ap.parse_args(argv)
    if a.from_json:
        rows = json.loads(Path(a.from_json).read_text())
    else:
        rows = VerdictStore(a.db).recent(500)
    Path(a.out).parent.mkdir(parents=True, exist_ok=True)
    kept = [r for r in rows if (r.get("claim", {}).get("source_url") or "").strip()]
    Path(a.out).write_text(render(kept), encoding="utf-8")
    print(f"wrote {a.out} ({len(kept)} verdicts, skipped {len(rows) - len(kept)} without source_url)")


if __name__ == "__main__":
    main()
