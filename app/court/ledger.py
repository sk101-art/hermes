"""Builds the Hype Ledger: one static HTML page of every stored verdict.

  python -m app.court.ledger --out docs/index.html     (GitHub Pages serves docs/)

Only verdicts whose claim carries a source_url are published: the ledger never shows a
claim that cannot be traced to where the vendor actually made it.
"""
from __future__ import annotations

import argparse
import html
import json
import re
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path
from typing import Dict, List
from urllib.parse import urlparse

from app.court.service import VerdictStore

# Stamp ink per verdict (all pass WCAG AA as text on the paper colour).
TONE = {"supported": "#1d6b46", "overstated": "#b4500a", "contradicted": "#a3211b",
        "unsupported": "#5b5348", "needs_review": "#6a3d8f"}
WORD = {"supported": "Supported", "overstated": "Overstated", "contradicted": "Contradicted",
        "unsupported": "Unsupported", "needs_review": "Needs review"}
STANCE = {"supports": "supports", "contradicts": "contradicts", "narrows": "narrows the claim"}


def _e(s) -> str:
    return html.escape(str(s or ""), quote=True)


def _host(url: str) -> str:
    try:
        return urlparse(url).netloc.replace("www.", "") or url
    except Exception:
        return url


def _card(r: Dict, i: int) -> str:
    lab, claim = r["label"], r["claim"]
    src = (claim.get("source_url") or "").strip()
    used = [e for e in r["evidence"] if e["stance"] != "neutral"]
    num = {e["id"]: n for n, e in enumerate(used, 1)}

    def cite(m):
        refs = [x.strip() for x in m.group(1).split(",")]
        return "".join(f'<sup><a href="#c{i}-{num[x]}" class="cite">{num[x]}</a></sup>' for x in refs if x in num)

    why = re.sub(r"\s*\[((?:ev:[\w-]+)(?:\s*,\s*ev:[\w-]+)*)\]", cite, _e(r["rationale"])).rstrip(": ")
    def ev_item(e: Dict) -> str:
        vendor = e["party"] == "vendor"
        party = "vendor · not counted" if vendor else e["party"]
        quote = f'<q>{_e(e["quote"])}</q>' if e.get("quote") else ""
        return (f'<li class="ev ev-{_e(e["stance"])}{" vendor" if vendor else ""}" id="c{i}-{num[e["id"]]}">'
                f'<span class="num">{num[e["id"]]}</span>'
                f'<span class="pill">{_e(STANCE.get(e["stance"], e["stance"]))}</span>'
                f'<span class="party">{_e(party)}</span>'
                f'<a href="{_e(e.get("url") or "#")}" target="_blank" rel="noopener">{_e(e.get("title") or e["id"])}</a>'
                f'{quote}</li>')

    ev = "".join(ev_item(e) for e in used) or '<li class="ev none">No independent or artifact evidence was found.</li>'
    checks = "".join(
        f'<li class="ck ck-{_e(c["status"])}"><i aria-hidden="true"></i><b>{_e(c["check"].replace("_", " "))}</b><span>{_e(c["note"])}</span></li>'
        for c in r["checks"])
    conf = max(0.0, min(1.0, float(r.get("confidence") or 0)))
    return f"""
<article class="card" data-label="{lab}" style="--ink:{TONE[lab]};--i:{i};--conf:{conf:.2f}">
  <div class="card-top">
    <span class="subject">{_e(claim.get("subject"))}</span>
    <span class="kind">{_e(str(claim.get("kind", "")).replace("ClaimKind.", "").lower())}</span>
  </div>
  <div class="stamp" role="img" aria-label="Verdict: {WORD[lab]}"><span>{WORD[lab]}</span></div>
  <h2>&ldquo;{_e(claim["text"])}&rdquo;</h2>
  <p class="source">Claimed at <a href="{_e(src)}" target="_blank" rel="noopener">{_e(_host(src))}</a></p>
  <p class="why">{why}</p>
  <div class="meter" aria-label="Confidence {conf:.0%}"><div class="meter-track"><div class="meter-fill"></div></div><span>{conf:.0%} confidence</span></div>
  <button class="toggle" aria-expanded="false" aria-controls="d{i}">
    <span>Evidence &amp; checklist</span><em>{len(used)} source{"s" if len(used) != 1 else ""}</em><i aria-hidden="true"></i>
  </button>
  <div class="drawer" id="d{i}"><div class="drawer-inner">
    <h3>Evidence</h3><ul class="evs">{ev}</ul>
    <h3>Skeptic checklist</h3><ul class="cks">{checks}</ul>
  </div></div>
</article>"""


def render(rows: List[Dict], title: str = "Hype Ledger") -> str:
    rows = [r for r in rows if (r.get("claim", {}).get("source_url") or "").strip()]
    counts = Counter(r["label"] for r in rows)
    flagged = counts.get("overstated", 0) + counts.get("contradicted", 0)
    filters = '<button class="filter on" data-f="all" aria-pressed="true">All <b data-count="{0}">0</b></button>'.format(len(rows))
    filters += "".join(
        f'<button class="filter" data-f="{k}" aria-pressed="false" style="--ink:{TONE[k]}"><i></i>{WORD[k]} <b data-count="{counts.get(k, 0)}">0</b></button>'
        for k in TONE if counts.get(k))
    cards = "".join(_card(r, i) for i, r in enumerate(rows))
    stamp_date = datetime.now(timezone.utc).strftime("%d %b %Y")
    empty = '<p class="empty">No sourced verdicts yet. Run <code>python -m app.court "…" --url &lt;source&gt; --save</code>.</p>'
    return f"""<!DOCTYPE html><html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>{_e(title)} · HERMES Claim Court</title>
<meta name="description" content="AI release claims, checked against artifacts and independent evidence by HERMES Claim Court.">
<link rel="icon" href="data:image/svg+xml,%3Csvg xmlns='http://www.w3.org/2000/svg' viewBox='0 0 64 64'%3E%3Ccircle cx='32' cy='32' r='28' fill='%23e8641a'/%3E%3Cpath d='M20 26h24M32 18v30M24 48h16M20 26l-6 12h12zM44 26l-6 12h12z' stroke='%23fff6ea' stroke-width='3.5' fill='none' stroke-linejoin='round'/%3E%3C/svg%3E">
<style>
:root{{
  --paper:#f6ead8;--paper-2:#efdfc6;--card:#fff8ee;--card-2:#fbefdd;
  --ink-body:#2b2118;--mute:#75624f;--line:#e3cfb2;
  --orange:#e8641a;--orange-2:#c94f0e;--orange-3:#ff9a52;--amber:#f6b45e;
  --shadow:0 1px 0 rgba(255,255,255,.85) inset,0 -1px 0 rgba(120,70,20,.06) inset,0 2px 3px rgba(90,50,10,.08),0 12px 28px -10px rgba(110,60,15,.28);
  --press:0 2px 4px rgba(90,50,10,.18) inset,0 1px 0 rgba(255,255,255,.6);
  --ease:cubic-bezier(.22,1,.36,1);--spring:cubic-bezier(.34,1.56,.64,1);
}}
@media (prefers-color-scheme:dark){{:root{{
  --paper:#1c140d;--paper-2:#24190f;--card:#2a1e13;--card-2:#231910;--ink-body:#f4e6d2;--mute:#b79c7f;--line:#3d2c1c;
  --shadow:0 1px 0 rgba(255,210,160,.06) inset,0 2px 3px rgba(0,0,0,.4),0 14px 30px -12px rgba(0,0,0,.7);
  --press:0 2px 5px rgba(0,0,0,.5) inset,0 1px 0 rgba(255,210,160,.05);}}
  .stamp{{filter:brightness(1.35) saturate(1.1)}}
}}
*{{box-sizing:border-box}}html{{scroll-behavior:smooth}}
body{{margin:0;color:var(--ink-body);font:16px/1.6 "Segoe UI",system-ui,-apple-system,sans-serif;
  background:radial-gradient(1200px 600px at 10% -10%,rgba(255,154,82,.22),transparent 60%),
  radial-gradient(900px 500px at 110% 10%,rgba(232,100,26,.12),transparent 60%),
  repeating-linear-gradient(0deg,transparent 0 3px,rgba(120,70,20,.018) 3px 4px),var(--paper);min-height:100vh}}
a{{color:var(--orange-2);text-decoration-thickness:1px;text-underline-offset:3px}}
@media (prefers-color-scheme:dark){{a{{color:var(--orange-3)}}}}
.wrap{{max-width:980px;margin:0 auto;padding:0 22px}}

/* ---------- hero ---------- */
header.hero{{padding:64px 0 34px;position:relative}}
.badge{{display:inline-flex;align-items:center;gap:10px;padding:7px 14px 7px 8px;border-radius:999px;font-size:13px;font-weight:600;
  color:#fff6ea;background:linear-gradient(180deg,var(--orange-3),var(--orange) 55%,var(--orange-2));
  box-shadow:0 1px 0 rgba(255,255,255,.45) inset,0 -2px 0 rgba(0,0,0,.12) inset,0 6px 14px -4px rgba(201,79,14,.55);
  text-shadow:0 1px 0 rgba(120,40,0,.35)}}
.badge svg{{width:22px;height:22px}}
h1{{font:800 clamp(40px,7vw,72px)/1 Georgia,"Times New Roman",serif;letter-spacing:-.03em;margin:22px 0 14px;
  color:var(--ink-body);text-shadow:0 1px 0 rgba(255,255,255,.7),0 2px 0 rgba(120,70,20,.08)}}
h1 em{{font-style:italic;color:var(--orange)}}
.lede{{font-size:18px;color:var(--mute);max-width:640px;margin:0}}
.lede b{{color:var(--ink-body)}}

.stats{{display:grid;grid-template-columns:repeat(3,1fr);gap:14px;margin:34px 0 8px}}
.stat{{background:linear-gradient(180deg,var(--card),var(--card-2));border:1px solid var(--line);border-radius:16px;padding:16px 18px;box-shadow:var(--shadow)}}
.stat b{{display:block;font:800 34px/1.1 Georgia,serif;color:var(--ink-body)}}
.stat.hot b{{color:var(--orange)}}
.stat span{{font-size:13px;color:var(--mute)}}

/* ---------- filters ---------- */
.bar{{position:sticky;top:0;z-index:5;padding:14px 0;margin-bottom:8px;
  background:linear-gradient(180deg,var(--paper) 70%,transparent);backdrop-filter:blur(2px)}}
.filters{{display:flex;flex-wrap:wrap;gap:8px}}
.filter{{--ink:var(--orange);display:inline-flex;align-items:center;gap:8px;font:600 14px/1 inherit;color:var(--ink-body);cursor:pointer;
  padding:10px 14px;border-radius:12px;border:1px solid var(--line);background:linear-gradient(180deg,var(--card),var(--card-2));
  box-shadow:0 1px 0 rgba(255,255,255,.8) inset,0 2px 4px rgba(90,50,10,.08);transition:transform .25s var(--ease),box-shadow .25s var(--ease),background .25s}}
.filter i{{width:9px;height:9px;border-radius:50%;background:var(--ink);box-shadow:0 0 0 3px color-mix(in srgb,var(--ink) 18%,transparent)}}
.filter b{{font-variant-numeric:tabular-nums;color:var(--mute);font-weight:700}}
.filter:hover{{transform:translateY(-1px)}}
.filter:active{{transform:translateY(1px)}}
.filter.on{{color:#fff6ea;border-color:transparent;background:linear-gradient(180deg,var(--orange-3),var(--orange) 55%,var(--orange-2));
  box-shadow:var(--press),0 6px 14px -6px rgba(201,79,14,.6);text-shadow:0 1px 0 rgba(120,40,0,.3)}}
.filter.on b{{color:#fff6ea}}.filter.on i{{background:#fff6ea}}
.filter:focus-visible,.toggle:focus-visible,a:focus-visible{{outline:3px solid var(--orange-3);outline-offset:3px}}

/* ---------- cards ---------- */
.grid{{display:grid;align-items:start;grid-template-columns:repeat(auto-fill,minmax(420px,1fr));gap:18px;padding-bottom:60px}}
@media (max-width:520px){{.grid{{grid-template-columns:1fr}}.stats{{grid-template-columns:1fr 1fr 1fr;gap:8px}}.stat b{{font-size:26px}}}}
.card{{position:relative;padding:22px 22px 16px;border-radius:20px;border:1px solid var(--line);overflow:hidden;
  background:linear-gradient(180deg,var(--card),var(--card-2));box-shadow:var(--shadow);
  opacity:0;transform:translateY(26px) scale(.985);
  transition:opacity .7s var(--ease),transform .7s var(--ease),box-shadow .35s var(--ease);will-change:transform}}
.card::before{{content:"";position:absolute;inset:0 0 auto 0;height:5px;background:linear-gradient(90deg,var(--ink),color-mix(in srgb,var(--ink) 40%,var(--amber)))}}
.card.in{{opacity:1;transform:none}}
.card:hover{{box-shadow:var(--shadow),0 22px 40px -18px rgba(110,60,15,.4);transform:translateY(-3px)}}
.card.gone{{display:none}}
.card-top{{display:flex;gap:8px;align-items:center;font-size:12px;letter-spacing:.06em;text-transform:uppercase;color:var(--mute);padding-right:140px}}
.subject{{font-weight:800;color:var(--ink-body)}}
.kind{{padding:2px 8px;border-radius:6px;background:var(--paper-2);box-shadow:var(--press)}}
.card h2{{font:600 20px/1.35 Georgia,serif;margin:12px 0 6px;padding-right:20px}}
.source{{margin:0 0 10px;font-size:13px;color:var(--mute)}}
.why{{margin:0 0 14px;font-size:15px}}

/* rubber stamp */
.stamp{{position:absolute;top:16px;right:16px;transform:rotate(-8deg);color:var(--ink);pointer-events:none}}
.stamp span{{display:block;font:900 14px/1 "Courier New",monospace;letter-spacing:.14em;text-transform:uppercase;
  padding:8px 11px;border:3px double currentColor;border-radius:8px;
  -webkit-mask:radial-gradient(circle at 30% 40%,#000 60%,transparent 61%) 0 0/7px 7px,linear-gradient(#000,#000);
  -webkit-mask-composite:source-over;opacity:.9;mix-blend-mode:multiply}}
.card.in .stamp{{animation:stamp .55s var(--spring) both;animation-delay:calc(var(--d,0ms) + 280ms)}}
@keyframes stamp{{0%{{opacity:0;transform:rotate(-20deg) scale(2.2)}}55%{{opacity:1;transform:rotate(-6deg) scale(.92)}}75%{{transform:rotate(-9deg) scale(1.04)}}100%{{transform:rotate(-8deg) scale(1)}}}}

/* confidence meter */
.meter{{display:flex;align-items:center;gap:10px;font-size:12px;color:var(--mute);margin-bottom:12px}}
.meter-track{{flex:1;height:10px;border-radius:99px;background:var(--paper-2);box-shadow:var(--press);overflow:hidden}}
.meter-fill{{height:100%;width:0;border-radius:inherit;background:linear-gradient(180deg,var(--orange-3),var(--orange));
  box-shadow:0 1px 0 rgba(255,255,255,.5) inset;transition:width 1.1s var(--ease)}}
.card.in .meter-fill{{width:calc(var(--conf)*100%);transition-delay:calc(var(--d,0ms) + 350ms)}}

/* drawer */
.toggle{{all:unset;box-sizing:border-box;width:100%;display:flex;align-items:center;gap:10px;cursor:pointer;
  padding:11px 14px;border-radius:12px;font-weight:600;font-size:14px;
  background:linear-gradient(180deg,var(--card),var(--paper-2));border:1px solid var(--line);
  box-shadow:0 1px 0 rgba(255,255,255,.8) inset,0 2px 3px rgba(90,50,10,.07);transition:box-shadow .25s,transform .2s}}
.toggle:active{{transform:translateY(1px);box-shadow:var(--press)}}
.toggle em{{font-style:normal;font-weight:500;color:var(--mute);margin-left:auto;font-size:13px}}
.toggle i{{width:9px;height:9px;border-right:2px solid var(--orange);border-bottom:2px solid var(--orange);transform:rotate(45deg) translate(-2px,-2px);transition:transform .45s var(--spring)}}
.toggle[aria-expanded="true"] i{{transform:rotate(225deg) translate(-2px,-2px)}}
.drawer{{display:grid;grid-template-rows:0fr;transition:grid-template-rows .55s var(--ease)}}
.drawer.open{{grid-template-rows:1fr}}
.drawer-inner{{overflow:hidden;opacity:0;transform:translateY(-6px);transition:opacity .4s var(--ease),transform .5s var(--ease)}}
.drawer.open .drawer-inner{{opacity:1;transform:none;transition-delay:.08s}}
.drawer h3{{font-size:12px;letter-spacing:.08em;text-transform:uppercase;color:var(--mute);margin:16px 0 8px}}
.evs,.cks{{list-style:none;margin:0;padding:0;display:grid;gap:8px}}
.ev{{padding:10px 12px;border-radius:12px;background:var(--paper-2);box-shadow:var(--press);font-size:14px;display:flex;flex-wrap:wrap;gap:6px 10px;align-items:baseline}}
.ev q{{flex-basis:100%;color:var(--mute);font-style:italic;quotes:"\\201C" "\\201D"}}
.pill{{font-size:11px;font-weight:800;letter-spacing:.06em;text-transform:uppercase;padding:2px 8px;border-radius:99px;color:#fff6ea;background:var(--mute)}}
.ev-supports .pill{{background:{TONE["supported"]}}}.ev-contradicts .pill{{background:{TONE["contradicted"]}}}.ev-narrows .pill{{background:{TONE["overstated"]}}}
.ev.vendor{{opacity:.62}}.ev.vendor .pill{{background:var(--mute)!important}}
.num{{font:800 12px/1 Georgia,serif;width:20px;height:20px;display:inline-grid;place-items:center;border-radius:50%;background:var(--card);box-shadow:0 1px 2px rgba(90,50,10,.2)}}
.cite{{font-weight:800;text-decoration:none;padding:0 2px;margin-left:1px}}
.party{{font-size:12px;color:var(--mute)}}
.ck{{display:grid;grid-template-columns:14px 150px 1fr;gap:10px;align-items:start;font-size:13px}}
.ck i{{width:12px;height:12px;margin-top:4px;border-radius:50%;background:var(--mute);box-shadow:var(--press)}}
.ck-pass i{{background:{TONE["supported"]}}}.ck-fail i{{background:{TONE["contradicted"]}}}.ck-warn i,.ck-unknown i{{background:var(--amber)}}
.ck b{{text-transform:capitalize}}.ck span{{color:var(--mute)}}
@media (max-width:520px){{.ck{{grid-template-columns:14px 1fr}}.ck span{{grid-column:2}}}}

footer{{border-top:1px solid var(--line);padding:26px 0 50px;color:var(--mute);font-size:13px;display:flex;flex-wrap:wrap;gap:10px;justify-content:space-between}}
.empty{{padding:40px;text-align:center;color:var(--mute)}}

@media (prefers-reduced-motion:reduce){{
  *,*::before,*::after{{animation:none!important;transition:none!important;scroll-behavior:auto!important}}
  .card{{opacity:1;transform:none}}.card .meter-fill{{width:calc(var(--conf)*100%)}}
}}
</style></head><body>
<header class="hero"><div class="wrap">
  <span class="badge"><svg viewBox="0 0 64 64" aria-hidden="true"><circle cx="32" cy="32" r="30" fill="rgba(255,246,234,.25)"/><path d="M20 26h24M32 18v30M24 48h16M20 26l-6 12h12zM44 26l-6 12h12z" stroke="#fff6ea" stroke-width="3.5" fill="none" stroke-linejoin="round"/></svg>HERMES Claim Court</span>
  <h1>The Hype <em>Ledger</em></h1>
  <p class="lede">AI release claims, checked against the artifacts themselves and independent evidence. <b>Vendor statements never count as proof.</b> Every claim links to where it was made.</p>
  <div class="stats">
    <div class="stat"><b data-count="{len(rows)}">0</b><span>claims audited</span></div>
    <div class="stat hot"><b data-count="{flagged}">0</b><span>overstated or contradicted</span></div>
    <div class="stat"><b data-count="{counts.get('supported', 0)}">0</b><span>held up</span></div>
  </div>
</div></header>
<div class="bar"><div class="wrap"><div class="filters" role="toolbar" aria-label="Filter verdicts">{filters}</div></div></div>
<main class="wrap"><section class="grid" aria-live="polite">{cards or empty}</section></main>
<footer class="wrap"><span>Generated {stamp_date} by <a href="https://github.com/sk101-art/hermes">HERMES Claim Court</a>. Models propose, code decides.</span>
<span>Verdicts: supported · overstated · contradicted · unsupported · needs review</span></footer>
<script>
(()=>{{
const reduce=matchMedia('(prefers-reduced-motion: reduce)').matches;
const cards=[...document.querySelectorAll('.card')];

/* staggered reveal as cards scroll in */
let batch=0,timer=null;
const io=new IntersectionObserver(es=>{{es.forEach(e=>{{if(!e.isIntersecting)return;const c=e.target;
  c.style.setProperty('--d',(batch++*90)+'ms');c.style.transitionDelay=c.style.getPropertyValue('--d');
  c.classList.add('in');io.unobserve(c);
  c.addEventListener('transitionend',()=>{{c.style.transitionDelay=''}},{{once:true}});}});
  clearTimeout(timer);timer=setTimeout(()=>batch=0,120);}},{{threshold:.12,rootMargin:'0px 0px -6% 0px'}});
cards.forEach(c=>reduce?c.classList.add('in'):io.observe(c));

/* count-up numbers */
const count=el=>{{const to=+el.dataset.count;if(reduce||!to){{el.textContent=to;return}}
  const t0=performance.now(),dur=900+to*40;const step=t=>{{const p=Math.min(1,(t-t0)/dur),k=1-Math.pow(1-p,4);
  el.textContent=Math.round(to*k);if(p<1)requestAnimationFrame(step)}};requestAnimationFrame(step)}};
document.querySelectorAll('[data-count]').forEach(el=>setTimeout(()=>count(el),250));

/* expandable evidence drawers */
document.querySelectorAll('.toggle').forEach(b=>b.addEventListener('click',()=>{{
  const open=b.getAttribute('aria-expanded')!=='true';b.setAttribute('aria-expanded',open);
  document.getElementById(b.getAttribute('aria-controls')).classList.toggle('open',open);}}));

document.querySelectorAll('.cite').forEach(a=>a.addEventListener('click',ev=>{{
  const card=a.closest('.card'),b=card.querySelector('.toggle');if(b.getAttribute('aria-expanded')!=='true')b.click();
  ev.preventDefault();const t=document.querySelector(a.getAttribute('href'));
  setTimeout(()=>{{t.scrollIntoView({{behavior:reduce?'auto':'smooth',block:'center'}});t.animate&&!reduce&&t.animate([{{boxShadow:'0 0 0 3px #ff9a52'}},{{boxShadow:'0 0 0 0 transparent'}}],{{duration:1400,easing:'ease-out'}})}},reduce?0:420);}}));

/* filters with FLIP layout animation */
const grid=document.querySelector('.grid');
document.querySelectorAll('.filter').forEach(f=>f.addEventListener('click',()=>{{
  document.querySelectorAll('.filter').forEach(x=>{{x.classList.toggle('on',x===f);x.setAttribute('aria-pressed',x===f)}});
  const want=f.dataset.f;
  const first=new Map(cards.filter(c=>!c.classList.contains('gone')).map(c=>[c,c.getBoundingClientRect()]));
  const apply=()=>cards.forEach(c=>c.classList.toggle('gone',!(want==='all'||c.dataset.label===want)));
  if(reduce){{apply();return}}
  apply();
  cards.forEach(c=>{{if(c.classList.contains('gone'))return;const a=first.get(c),b=c.getBoundingClientRect();
    if(a){{const dx=a.left-b.left,dy=a.top-b.top;if(!dx&&!dy)return;
      c.animate([{{transform:`translate(${{dx}}px,${{dy}}px)`}},{{transform:'none'}}],{{duration:560,easing:'cubic-bezier(.22,1,.36,1)'}});}}
    else{{c.classList.add('in');c.animate([{{opacity:0,transform:'translateY(18px) scale(.97)'}},{{opacity:1,transform:'none'}}],{{duration:520,easing:'cubic-bezier(.22,1,.36,1)'}});
      const s=c.querySelector('.stamp');s&&s.animate([{{opacity:0,transform:'rotate(-20deg) scale(2)'}},{{opacity:1,transform:'rotate(-6deg) scale(.92)'}},{{transform:'rotate(-8deg) scale(1)'}}],{{duration:520,delay:160,easing:'cubic-bezier(.34,1.56,.64,1)',fill:'both'}});}}
  }});
  grid.setAttribute('aria-label',want==='all'?'All verdicts':want.replace('_',' ')+' verdicts');
}}));
}})();
</script></body></html>"""


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--db", default="data/court.db")
    ap.add_argument("--out", default="docs/index.html")
    ap.add_argument("--from-json", help="build from a JSON list of verdicts instead of the DB")
    a = ap.parse_args(argv)
    rows = json.loads(Path(a.from_json).read_text()) if a.from_json else VerdictStore(a.db).recent(500)
    Path(a.out).parent.mkdir(parents=True, exist_ok=True)
    kept = [r for r in rows if (r.get("claim", {}).get("source_url") or "").strip()]
    Path(a.out).write_text(render(kept), encoding="utf-8")
    print(f"wrote {a.out} ({len(kept)} verdicts, skipped {len(rows) - len(kept)} without source_url)")


if __name__ == "__main__":
    main()
