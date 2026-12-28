"""Records the public demo: opens every page of a running HERMES, keeps each answer it gives, and films one real fix test.

    python frontend/demo/record.py --replay CARD_ID     # HERMES must be running on port 8765

Use it only with public projects: what is recorded here is published."""
import argparse
import json
import re
import time
import urllib.request
from pathlib import Path
from urllib.parse import parse_qsl, quote, urlencode, urlsplit

from playwright.sync_api import sync_playwright

BASE = "http://127.0.0.1:8765"
OUT = Path(__file__).parent / "tape.json"
QUESTIONS = ["Is mitmproxy safe to deploy?", "Is excalidraw safe to deploy?", "Is koa safe to deploy?", "Is httpx safe to deploy?", "What is wrong with excalidraw?", "What should I fix first?",
             "Which project needs attention most?", "What should I fix first in mitmproxy?", "What is wrong with mitmproxy?", "What can you do?"]


def key(method: str, url: str, body: str = "") -> str:
    u = urlsplit(url)
    q = urlencode(sorted(parse_qsl(u.query)))
    k = f"{method} {u.path}" + (f"?{q}" if q else "")
    if u.path == "/ask" and body:
        k += " " + re.sub(r"[^a-z0-9]+", " ", json.loads(body)["question"].lower()).strip()
    return k


def call(path: str, body=None):
    r = urllib.request.Request(BASE + path, data=None if body is None else json.dumps(body).encode(), headers={"Content-Type": "application/json", "X-Hermes-Client": "hermes-ui"})
    return json.load(urllib.request.build_opener(urllib.request.ProxyHandler({})).open(r, timeout=60))


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--replay", required=True, help="card id of the fix whose test is filmed")
    ap.add_argument("--chrome", default=None)
    a = ap.parse_args()
    tape, frames = {}, []

    # 1. film a real test, one frame each time something changes
    call(f"/actions/{a.replay}/prove", {})
    time.sleep(1)
    mid = next(m["id"] for m in call("/v2/missions")["all"] if m["card_id"] == a.replay)
    t0, last = time.time(), ""
    while time.time() - t0 < 900:
        m = call(f"/v2/missions/{mid}")
        s = json.dumps({k: v for k, v in m.items() if k != "updated_at"}, sort_keys=True)
        if s != last:
            frames.append([round(time.time() - t0, 1), m])
            last = s
        if m["state"] not in ("queued", "running"):
            break
        time.sleep(0.5)

    # 2. open every page and keep what it asked for
    names = [p["project"] for p in call("/v2/projects")["projects"]]
    missions = [m["id"] for m in call("/v2/missions")["all"]]
    pages = ["brief", "health", "radar", "missions", "agents", "runtime", "changes", "ask", "projects"]
    pages += [f"health?project={quote(n)}{t}" for n in names for t in ("", "&tab=about", "&tab=packages", "&tab=history", "&tab=what", "&tab=deps")] + [f"missions?id={i}" for i in missions]
    with sync_playwright() as p:
        b = p.chromium.launch(executable_path=a.chrome, args=["--no-sandbox"])
        pg = b.new_page(viewport={"width": 1360, "height": 850})

        def keep(r) -> None:
            if r.url.startswith(BASE) and "json" in (r.headers.get("content-type") or "") and r.status == 200:
                try:
                    tape[key(r.request.method, r.url, r.request.post_data or "")] = r.json()
                except Exception:
                    pass
        pg.on("response", keep)
        for x in pages:
            pg.goto("about:blank")
            pg.goto(f"{BASE}/#/{x}", wait_until="networkidle")
            pg.wait_for_timeout(900)
        b.close()
    for q in QUESTIONS:
        for project in (None,):
            r = call("/ask", {"question": q, "project": project})
            r.pop("upgrade_id", None)
            tape[key("POST", "/ask", json.dumps({"question": q}))] = r
    tape = {k: v for k, v in tape.items() if not k.startswith(("POST /local", "GET /v2/telegram"))}
    text = json.dumps({"recorded": int(time.time() * 1000), "tape": tape, "replay": {"id": mid, "frames": frames}}, ensure_ascii=False, separators=(",", ":"))
    text = re.sub(r"/(?:tmp|home|Users)/[^\"\s,]*?/([\w.-]+)(?=[\"\s,])", r"\1", text)  # no folder names of the recording computer
    OUT.write_text(text, encoding="utf-8")
    print(len(tape), "answers,", len(frames), "frames,", round(len(text) / 1e6, 2), "MB")


if __name__ == "__main__":
    main()
