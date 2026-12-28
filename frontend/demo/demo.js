/* The public demo: the real HERMES interface, answering from a recording (tape.json) instead of a running HERMES.
   Loaded only on the demo page, before the app. Nothing here is part of the product. */
(() => {
  const API = 'http://127.0.0.1:8765';
  const REPO = 'https://github.com/sk101-art/hermes';
  const SPEED = 5;
  const real = window.fetch.bind(window);
  const RealDate = Date;
  const started = RealDate.now();
  let replayStart = 0;
  const data = real(new URL('tape.json', document.baseURI)).then((r) => r.json()).then((d) => {
    // "7 minutes ago" must stay true for a recording, so the page's clock starts at the moment it was made.
    const now = () => d.recorded + (RealDate.now() - started);
    window.Date = class extends RealDate { constructor(...a) { if (a.length) super(...a); else super(now()); } static now() { return now(); } };
    return d;
  });
  try { localStorage.removeItem('hermes_api_url'); } catch { /* storage may be blocked */ }
  window.EventSource = undefined;

  const json = (body, status = 200) => new Response(JSON.stringify(body), { status, headers: { 'Content-Type': 'application/json' } });
  const words = (s) => String(s || '').toLowerCase().replace(/[^a-z0-9]+/g, ' ').trim();
  const only = (what) => json({ detail: `This page is a recording. ${what} Get HERMES on GitHub to use it on your own projects.` }, 403);

  function answer(tape, question) {
    const q = words(question);
    if (tape[`POST /ask ${q}`]) return tape[`POST /ask ${q}`];
    const asked = new Set(q.split(' '));
    const names = ['mitmproxy', 'excalidraw', 'koa', 'httpx'];
    const name = names.find((n) => asked.has(n));
    if (name && (asked.has('safe') || asked.has('deploy'))) return tape[`POST /ask is ${name} safe to deploy`];
    if (name && tape[`POST /ask what is wrong with ${name}`]) return tape[`POST /ask what is wrong with ${name}`];
    const about = tape['POST /ask what can you do'];
    return { ...about, answer: 'This page is a recording, so it only knows a few questions. Try one of these:\n• Is mitmproxy safe to deploy?\n• What is wrong with excalidraw?\n• What should I fix first?\n• Which project needs attention most?' };
  }

  function mission(d) {
    const { frames } = d.replay;
    if (!replayStart) return frames[frames.length - 1][1];
    const at = ((RealDate.now() - replayStart) / 1000) * SPEED;
    return frames.filter((f) => f[0] <= at).pop()?.[1] || frames[0][1];
  }

  window.fetch = async (input, init = {}) => {
    const url = String(input?.url || input);
    if (!url.startsWith(API)) return real(input, init);
    const d = await data;
    const u = new URL(url);
    const method = (init.method || 'GET').toUpperCase();
    if (method === 'GET') {
      if (u.pathname === '/health') return json({ ...d.tape['GET /health'], status: 'ok', network: 'ok' });
      if (u.pathname === `/v2/missions/${d.replay.id}`) return json(mission(d));
      u.searchParams.sort();
      const hit = d.tape[`GET ${u.pathname}${u.search}`] ?? d.tape[`GET ${u.pathname}`];
      return hit === undefined ? only('This part was not recorded.') : json(hit);
    }
    if (u.pathname === '/ask') return json(answer(d.tape, JSON.parse(init.body || '{}').question));
    if (u.pathname === '/local/session') return json({ session_token: 'demo' });
    if (u.pathname.endsWith('/approve')) return only('On your computer, this makes a local git branch with exactly the files that were tested.');
    if (u.pathname.endsWith('/prove')) return only('Press "Watch a real fix test" at the top to see one.');
    return only('On your computer, this button works.');
  };

  const bar = document.createElement('aside');
  bar.id = 'demo-bar';
  bar.setAttribute('aria-label', 'About this demo');
  bar.innerHTML = `<p><b>Recorded demo.</b> Real results on open-source projects, 28 December 2026.</p><p><button type="button">Watch a real fix test</button><a href="${REPO}">GitHub</a></p>`;
  const css = document.createElement('style');
  css.textContent = `#demo-bar{position:relative;z-index:60;display:flex;flex-wrap:wrap;gap:6px 20px;align-items:center;justify-content:space-between;padding:8px 20px;background:#17203a;color:#fff;font:15px/1.45 inherit;font-family:inherit}
#demo-bar p,#demo-bar b{color:#fff}#demo-bar p{margin:0;display:flex;gap:6px 14px;align-items:center;flex-wrap:wrap}#demo-bar a{color:#fff;padding:8px 4px}
#demo-bar button{font:inherit;font-weight:600;color:#17203a;background:#dfe6f6;border:0;border-radius:6px;padding:9px 14px;min-height:40px;cursor:pointer}
#demo-bar :focus-visible{outline:3px solid #9db0dc;outline-offset:2px}
a[href="#/today"].nav-link,li:has(>a[href="#/today"].nav-link),#btn-top-search,.connection-indicator,a[href="#/changes"].subnav-link{display:none}`;
  document.head.append(css);
  const place = () => { if (!bar.isConnected) document.body.prepend(bar); };
  document.addEventListener('DOMContentLoaded', place);
  if (document.body) place();
  bar.querySelector('button').addEventListener('click', async () => {
    const d = await data;
    replayStart = RealDate.now();
    location.hash = '#/brief';
    setTimeout(() => { location.hash = `#/missions?id=${d.replay.id}`; }, 60);
  });
  if (!location.hash) location.hash = '#/brief';
})();
