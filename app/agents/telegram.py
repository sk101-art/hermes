"""HERMES on your phone: a Telegram bot that HERMES runs itself. No n8n, no public address, no extra program.

Setup: TELEGRAM_BOT_TOKEN in config/llm.env, send /start to your bot, put the number it answers in TELEGRAM_CHAT_ID.
Only that one chat is ever obeyed. The bot can show things, start a fix test and make a local branch. It cannot merge,
push or change a file in a project. The token never appears in a log or an error."""
from __future__ import annotations

import hashlib
import html
import io
import json
import os
import re
import threading
import time
from datetime import datetime
from typing import Any, Callable, Dict, List, Optional, Tuple

import requests

COMMANDS = [("today", "Is it safe to deploy?"), ("fixes", "Fixes that are ready, and ones to test"), ("projects", "Your projects, and what HERMES may do"),
            ("similar", "New projects like yours"), ("week", "What HERMES did this week"), ("help", "What you can ask")]
WORD_MARK = {"Fix before deploy": "🟥", "Caution": "🟧", "Safe to deploy": "🟩", "Not checked": "⬜"}
STEP_MARK = {"ok": "✅", "bad": "❌", "warn": "🟠", "skip": "▫️"}
FRAMES = ["▌▪▐", "▖▪▝", "▗▪▘", "▐▪▌"]  # the H, on the move
STATUS: Dict[str, str] = {"state": "off", "say": "No Telegram bot is set up.", "bot": ""}


def esc(s: Any) -> str:
    return html.escape(str(s or ""), quote=False)


def key_of(name: str) -> str:
    return hashlib.sha1(name.encode()).hexdigest()[:10]


def cut(s: str, n: int) -> str:
    s = re.sub(r"\s+", " ", str(s or "").replace("`", "")).strip()
    return s if len(s) <= n else s[: n - 1].rsplit(" ", 1)[0] + "…"


def progress(m: Dict[str, Any], frame: int = 0) -> str:
    """A running or finished test as one message. The same message is edited again and again, so it moves."""
    busy = m["state"] in ("queued", "running")
    lines = [f"<b>{esc(m['title'])}</b>", f"in {esc(m['project'])}", ""]
    if m["state"] == "queued":
        lines.append(f"{FRAMES[frame % 4]} Waiting for its turn")
    for s in m["steps"]:
        now = s["state"] == "now"
        lines.append(f"{FRAMES[frame % 4] if now else STEP_MARK.get(s['state'], '•')} {'<b>' if now else ''}{esc(s['title'])}{'</b>' if now else ''}")
        if s["lines"] and (now or s["state"] in ("bad", "warn")):
            lines.append(f"      <i>{esc(cut(s['lines'][-1], 130))}</i>")
    if not busy:
        head = {"Safe to merge": "🟩 <b>Safe to merge</b>", "Breaks tests": "🟥 <b>Breaks your code</b>"}.get(m["verdict"], f"🟧 <b>{esc(m['verdict'] or 'Stopped')}</b>")
        lines += ["", head, esc(cut(m["reason"], 400))]
    return "\n".join(lines)[:4000]


def card_image(rows: List[Tuple[str, str]], title: str) -> Optional[bytes]:
    """The morning picture: one block per project in HERMES's colours. None when Pillow is not installed."""
    try:
        from PIL import Image, ImageDraw, ImageFont
    except ImportError:
        return None

    def font(size: int, bold: bool = False) -> Any:
        for f in (("segoeuib.ttf", "arialbd.ttf", "DejaVuSans-Bold.ttf") if bold else ("segoeui.ttf", "arial.ttf", "DejaVuSans.ttf")):
            try:
                return ImageFont.truetype(f, size)
            except OSError:
                continue
        return ImageFont.load_default(size)
    ink, paper = "#17203A", "#FFFFFF"
    back = {"Fix before deploy": ("#17203A", "#FFFFFF"), "Caution": ("#7C96CE", "#0E1630"), "Safe to deploy": ("#CFDCF6", "#17203A"), "Not checked": ("#EEF1F8", "#17203A")}
    rows = rows[:8] or [("No project yet", "Not checked")]
    two = len(rows) > 3
    cols, w = (2 if two else 1), 1080
    line = -(-len(rows) // cols)
    h = 250 + line * 170 + 40
    im = Image.new("RGB", (w, h), paper)
    d = ImageDraw.Draw(im)
    for x, y0, y1, c in ((60, 60, 130, ink), (110, 60, 130, "#C9D6F2")):  # the H
        d.rectangle([x, y0, x + 24, y1], fill=c)
    d.rectangle([86, 86, 108, 104], fill="#7C96CE")
    d.text((160, 62), "hermes", font=font(52, True), fill=ink)
    d.text((60, 165), title, font=font(40), fill=ink)
    cw = (w - 120 - (cols - 1) * 8) // cols
    for i, (name, word) in enumerate(rows):
        x, y = 60 + (i % cols) * (cw + 8), 240 + (i // cols) * 170
        bg, fg = back.get(word, back["Not checked"])
        d.rounded_rectangle([x, y, x + cw, y + 162], 14, fill=bg)
        f = font(44, True)
        while d.textlength(name, font=f) > cw - 56 and len(name) > 4:
            name = name[:-2].rstrip("…") + "…"
        d.text((x + 28, y + 26), name, font=f, fill=fg)
        d.text((x + 28, y + 92), word, font=font(34), fill=fg)
    out = io.BytesIO()
    im.save(out, "PNG")
    return out.getvalue()


def _http(url: str, data: Dict[str, Any], files: Optional[Dict[str, Any]], timeout: float) -> Tuple[int, Dict[str, Any]]:
    r = requests.post(url, data=data, files=files, timeout=timeout) if files else requests.post(url, json=data, timeout=timeout)
    try:
        return r.status_code, r.json()
    except ValueError:
        return r.status_code, {}


class Bot:
    def __init__(self, token: str, chat: str, open_store: Callable[[], Any], projects: Callable[[], List[Tuple[str, str]]], make_client: Callable[[Any], Any],
                 approve: Callable[[str], Dict[str, Any]], http: Callable = _http, now: Callable[[], datetime] = lambda: datetime.now()):
        self.token, self.chat, self.http, self.now = token, str(chat or "").strip(), http, now
        self.open_store, self.projects, self.make_client, self.approve = open_store, projects, make_client, approve
        self.offset, self.frame = 0, 0
        self.drawn: Dict[str, str] = {}

    # --- talking to Telegram
    def call(self, method: str, files: Optional[Dict[str, Any]] = None, timeout: float = 20, **data: Any) -> Any:
        """The result, or None. Errors are kept as words only: the address holds the token, so it is never shown."""
        try:
            code, body = self.http(f"https://api.telegram.org/bot{self.token}/{method}", data, files, timeout)
        except requests.RequestException:
            STATUS.update(state="problem", say="Telegram could not be reached. HERMES tries again by itself.")
            return None
        if code == 200 and body.get("ok"):
            return body.get("result")
        if code == 401 or code == 404:
            STATUS.update(state="problem", say="Telegram refused the bot token. Copy it again from BotFather into config/llm.env.")
        elif code == 409:
            STATUS.update(state="problem", say="Another program is reading this bot. Turn off the old \"HERMES approve fix\" workflow in n8n.")
        elif code == 429:
            time.sleep(min(int(((body.get("parameters") or {}).get("retry_after")) or 3), 30))
        elif "chat not found" in str(body.get("description", "")).lower():
            STATUS.update(state="problem", say="Telegram does not know that chat. Send /start to your bot, then check TELEGRAM_CHAT_ID.")
        return None

    def say(self, text: str, buttons: Optional[List[List[Tuple[str, str]]]] = None, image: Optional[bytes] = None) -> Optional[int]:
        mk = {"reply_markup": {"inline_keyboard": [[{"text": t, "callback_data": d[:64]} for t, d in row] for row in buttons]}} if buttons else {}
        if image:
            data = {"chat_id": self.chat, "caption": text[:1000], "parse_mode": "HTML", **({"reply_markup": json.dumps(mk["reply_markup"])} if mk else {})}
            res = self.call("sendPhoto", files={"photo": ("hermes.png", image, "image/png")}, timeout=60, **data)
            if res:
                return res.get("message_id")
        res = self.call("sendMessage", chat_id=self.chat, text=text[:4090], parse_mode="HTML", disable_web_page_preview=True, **mk)
        return (res or {}).get("message_id")

    def edit(self, mid: int, text: str, buttons: Optional[List[List[Tuple[str, str]]]] = None) -> None:
        mk = {"reply_markup": {"inline_keyboard": [[{"text": t, "callback_data": d[:64]} for t, d in row] for row in buttons]}} if buttons else {}
        self.call("editMessageText", chat_id=self.chat, message_id=mid, text=text[:4090], parse_mode="HTML", disable_web_page_preview=True, **mk)

    def hello(self) -> bool:
        me = self.call("getMe")
        if not me:
            return False
        self.call("setMyCommands", commands=[{"command": c, "description": d} for c, d in COMMANDS])
        name = "@" + str(me.get("username") or "")
        STATUS.update(state="on" if self.chat else "needs_chat", bot=name,
                      say=f"Connected as {name}." if self.chat else f"{name} works. Send it /start in Telegram, then put the number it answers into TELEGRAM_CHAT_ID in config/llm.env and restart HERMES.")
        return True

    # --- reading
    def poll(self, wait_s: int = 20) -> int:
        ups = self._long_poll(wait_s)
        for u in ups or []:
            self.offset = max(self.offset, int(u["update_id"]) + 1)
            try:
                self.handle(u)
            except Exception as exc:  # one bad message must not stop the bot
                print(f"[HERMES] The Telegram bot could not answer one message ({type(exc).__name__}).", flush=True)
                if self.chat:
                    self.say("Something went wrong with that one. Try again, or open HERMES on your computer.")
        return len(ups or [])

    def _long_poll(self, wait_s: int) -> Any:
        try:
            code, body = self.http(f"https://api.telegram.org/bot{self.token}/getUpdates", {"offset": self.offset, "timeout": wait_s, "limit": 20, "allowed_updates": ["message", "callback_query"]}, None, wait_s + 10)
        except requests.RequestException:
            STATUS.update(state="problem", say="Telegram could not be reached. HERMES tries again by itself.")
            _stop.wait(5)
            return None
        if code == 200 and body.get("ok"):
            if STATUS["state"] == "problem":
                self.hello()
            return body.get("result")
        if code == 409:
            STATUS.update(state="problem", say="Another program is reading this bot. Turn off the old \"HERMES approve fix\" workflow in n8n.")
        _stop.wait(10)
        return None

    def handle(self, u: Dict[str, Any]) -> None:
        cq, msg = u.get("callback_query"), u.get("message") or {}
        chat = (cq.get("message") or {}).get("chat") if cq else msg.get("chat")
        cid = str((chat or {}).get("id", ""))
        text = str(msg.get("text") or "").strip()
        if not self.chat:
            if text.startswith("/start") and (chat or {}).get("type") == "private":
                self.call("sendMessage", chat_id=cid, text=f"Your number is {cid}\n\nPut TELEGRAM_CHAT_ID={cid} into config/llm.env on your computer and restart HERMES. After that I only listen to you.")
            return
        if cid != self.chat or (chat or {}).get("type", "private") != "private":
            return  # a stranger gets no answer at all
        st = self.open_store()
        try:
            if cq:
                self.press(st, str(cq.get("data") or ""), str(cq.get("id")))
            elif text:
                self.read(st, text)
        finally:
            st.close()

    def read(self, st: Any, text: str) -> None:
        cmd, _, rest = text.partition(" ")
        cmd = cmd.split("@")[0].lower()
        todo = {"/today": self.today, "/fixes": self.fixes, "/projects": self.plist, "/similar": self.similar, "/week": self.week}.get(cmd)
        if todo:
            todo(st)
        elif cmd in ("/start", "/help"):
            self.say("<b>Hello, this is HERMES.</b>\nI watch your projects, test fixes in private copies, and tell you what is safe.\n\nWrite a question in your own words, like\n<i>what should I fix first?</i>\n<i>is the shop safe to deploy?</i>\n\nI never merge or push. Only you do.", MENU)
        elif cmd == "/ask":
            self.ask(st, rest) if rest.strip() else self.say("Just write your question, no command needed.")
        elif cmd.startswith("/"):
            self.say("I don't know that one. Pick something:", MENU)
        else:
            self.ask(st, text)

    def press(self, st: Any, data: str, cq_id: str) -> None:
        kind, _, arg = data.partition(":")
        done = {"test": "Starting the test", "branch": "Making the branch", "how": "", "lv": "Saved"}.get(kind, "")
        self.call("answerCallbackQuery", callback_query_id=cq_id, text=done)
        if kind == "menu" and arg in ("today", "fixes", "projects", "similar", "week"):
            self.read(st, "/" + arg)
        elif kind == "test":
            self.test(st, arg)
        elif kind == "branch":
            self.branch(st, arg)
        elif kind == "how":
            self.how(st, arg)
        elif kind == "lv":
            self.level(st, *arg.split(":", 1))

    # --- answers
    def wall(self, st: Any) -> List[Tuple[str, Dict[str, Any]]]:
        from app.agents.status import project_status

        order = {"Fix before deploy": 0, "Not checked": 1, "Caution": 2, "Safe to deploy": 3}
        return sorted(((n, project_status(st, n)) for n, _p in self.projects() if st.get_dossier(n)), key=lambda x: order.get(x[1]["word"], 1))

    def today(self, st: Any, morning: bool = False) -> None:
        w = self.wall(st)
        if not w:
            self.say("No project has been checked yet. Add one in HERMES on your computer.")
            return
        bad = sum(1 for _n, s in w if s["word"] == "Fix before deploy")
        head = f"{bad} of {len(w)} projects need a fix before deploy" if bad else "Nothing blocks a deploy" if all(s["word"] in ("Safe to deploy", "Caution") for _n, s in w) else "Some projects are not fully checked"
        from app.agents.missions import Missions

        ready = {m["card_id"] for m in Missions(st).recent(30) if m["state"] == "ready" and (st.get_card(m["card_id"]) or {}).get("status") == "open"}  # one fix tested twice is one fix
        text = ("<b>Good morning.</b> " if morning else "") + f"<b>{esc(head)}.</b>\n\n" + "\n".join(f"{WORD_MARK.get(s['word'], '⬜')} <b>{esc(n)}</b>: {esc(cut(s.get('reason') or s['word'], 90))}" for n, s in w[:7])
        if len(w) > 7:
            text += f"\nand {len(w) - 7} more"
        if ready:
            text += f"\n\n✅ {len(ready)} tested fix{'es are' if len(ready) != 1 else ' is'} ready."
        self.say(text, [[("Ready fixes" if ready else "What can be fixed", "menu:fixes"), ("Projects", "menu:projects")]], card_image([(n, s["word"]) for n, s in w], cut(head, 46)))

    def fixes(self, st: Any) -> None:
        from app.agents.missions import Missions

        ms, seen, rows, btn = Missions(st), set(), [], []
        live = {n for n, _p in self.projects()}
        for m in ms.recent(40):
            c = st.get_card(m["card_id"]) or {}
            if m["card_id"] in seen or c.get("status") != "open" or m["project"] not in live:
                continue
            seen.add(m["card_id"])
            if m["state"] == "ready" and len(rows) < 5:
                rows.append(f"🟩 <b>{esc(m['title'])}</b> in {esc(m['project'])}\n{esc(cut(m['reason'], 160))}")
                btn.append([(f"Create branch {len(rows)}", f"branch:{m['card_id']}"), (f"How it was tested {len(rows)}", f"how:{m['id']}")])
            elif m["state"] == "needs you" and len(rows) < 5:
                rows.append(f"🟧 <b>{esc(m['title'])}</b> in {esc(m['project'])}\n{esc(cut(m['reason'], 160))}")
                btn.append([(f"Test again {len(rows)}", f"test:{m['card_id']}"), (f"How it was tested {len(rows)}", f"how:{m['id']}")])
        more = [c for c in st.open_cards() if c.get("patch") and c.get("kind") == "security" and c["id"] not in seen and c.get("project") in live]
        more.sort(key=lambda c: ({"critical": 0, "high": 1, "plan": 2}.get(c["severity"], 3), c.get("exposure") == "dev"))
        for c in more[: max(0, 6 - len(rows))]:
            rows.append(f"▫️ <b>{esc(c['headline'])}</b> in {esc(c['project'])}\nNot tested yet.")
            btn.append([(f"Test fix {len(rows)}", f"test:{c['id']}")])
        self.say("\n\n".join(rows) if rows else "There is nothing to fix right now that HERMES can test by itself.", btn or MENU)

    def test(self, st: Any, card_id: str) -> None:
        from app.agents import missions as ms

        card, roots = st.get_card(card_id), dict(self.projects())
        if not card or not card.get("patch") or card["project"] not in roots:
            self.say("That fix is gone. The problem may be solved already.")
            return
        m = ms.Missions(st).queue(card, "you", ms.code_key(roots[card["project"]]))
        mid = self.say(progress(m))
        if mid:
            live = self._state(st)
            live.setdefault("live", {})[m["id"]] = mid
            self._save(st, live)
        ms.wake()

    def branch(self, st: Any, card_id: str) -> None:
        from app.agents.missions import Missions

        m = Missions(st).for_card(card_id)
        if not m or not m["result"].get("ok") or m["verdict"] == "Breaks tests":
            self.say("Test this fix first. A branch is only made from a tested fix.", [[("Test it", f"test:{card_id}")]])
            return
        r = self.approve(card_id)
        self.say(f"✅ Branch <code>{esc(r.get('branch'))}</code> is on your computer.\nNothing was pushed. Look at it and merge it yourself." if r.get("ok") else f"The branch could not be made: {esc(cut(r.get('error') or 'unknown reason', 300))}")

    def how(self, st: Any, mission_id: str) -> None:
        from app.agents.missions import Missions

        m = Missions(st).get(mission_id)
        if not m:
            self.say("I no longer have that test.")
            return
        r = m["result"]
        out = [progress(m), "", "<b>What the Sceptic asked</b>"] + [f"{'✅' if d['held'] else '❌' if d.get('serious') else '▫️'} {esc(d['text'])}" for d in r.get("sceptic") or []]
        for e in r.get("edits") or []:
            out += ["", f"<b>Repair in {esc(e['file'])}</b>", f"<pre>- {esc(cut(e['removed'], 300))}\n+ {esc(cut(e['added'], 300))}</pre>"]
        ok = m["state"] == "ready" and (st.get_card(m["card_id"]) or {}).get("status") == "open"
        text = "\n".join(out)
        if len(text) > 4000:  # never cut inside a tag
            text = progress(m)
        self.say(text, [[("Create branch", f"branch:{m['card_id']}")]] if ok else None)

    def plist(self, st: Any) -> None:
        from app.agents.missions import Missions

        ms, w = Missions(st), self.wall(st)
        rows, btn = [], []
        for n, s in w[:12]:
            on = ms.level(n) != "watch"
            rows.append(f"{WORD_MARK.get(s['word'], '⬜')} <b>{esc(n)}</b>: {esc(s['word'])}. HERMES {'prepares fixes' if on else 'only looks'}.")
            btn.append([(f"{cut(n, 22)}: {'only look' if on else 'prepare fixes'}", f"lv:{key_of(n)}:{'watch' if on else 'notify'}")])
        self.say("\n".join(rows) + "\n\nTap to change what HERMES may do. It never merges or pushes." if rows else "No project has been checked yet.", btn or None)

    def level(self, st: Any, key: str, level: str) -> None:
        from app.agents import missions as ms

        name = next((n for n, _p in self.projects() if key_of(n) == key), None)
        if name and level in ms.LEVELS:
            ms.Missions(st).set_level(name, level)
            ms.wake()
            self.say(f"HERMES will only look at <b>{esc(name)}</b> from now on." if level == "watch" else f"HERMES now tests fixes for <b>{esc(name)}</b> in private copies and writes to you when a test is finished.")

    def similar(self, st: Any) -> None:
        from app.agents.similar import overview

        rows = [(p["project"], i) for p in overview(st, [n for n, _p in self.projects()]) for i in p["items"]]
        rows.sort(key=lambda x: (not x[1]["is_new"], -x[1]["score"]))
        self.say("\n\n".join(f"{'🆕 ' if i['is_new'] else ''}<a href=\"{html.escape(i['url'])}\">{esc(i['full_name'])}</a>, like {esc(p)}\n{esc(cut(i['what'], 130))}" for p, i in rows[:6])
                 if rows else "Nothing close enough was found yet. HERMES asks GitHub different questions every day.")

    def week(self, st: Any) -> None:
        self.say(weekly_text(st, [n for n, _p in self.projects()]), [[("Today", "menu:today"), ("Fixes", "menu:fixes")]])

    def ask(self, st: Any, q: str) -> None:
        from app.agents.ask import ask, thinking

        from app.agents.store import LiveOnly

        q, st = q.strip()[:500], LiveOnly(st, [n for n, _p in self.projects()])
        mid = self.say(f"{FRAMES[0]} <i>Reading your projects…</i>")
        res = ask(st, q, self.make_client(st))
        steps = thinking(st, res, q)
        text = "\n".join(f"▫️ <i>{esc(s['title'])}</i>" for s in steps[:4]) + f"\n\n{esc(res.get('answer') or 'I found nothing about that.')}"
        self.edit(mid, text[:4000], [[("Fixes", "menu:fixes"), ("Today", "menu:today")]]) if mid else self.say(text)

    # --- speaking first
    def _state(self, st: Any) -> Dict[str, Any]:
        try:
            return json.loads(st.get_fact("*", "telegram").get("note") or "{}")
        except ValueError:
            return {}

    def _save(self, st: Any, d: Dict[str, Any]) -> None:
        st.put_fact("*", "telegram", note=json.dumps(d))

    def push(self, st: Any) -> bool:
        """Live tests, finished fixes, urgent news, and the morning message. True while something is moving."""
        from app.agents.missions import Missions

        if not self.chat:
            return False
        s, ms = self._state(st), Missions(st)
        before = json.dumps(s, sort_keys=True)
        if "event" not in s:  # first start: nothing from the past is sent
            last = st.recent_sync_events(1)
            s.update(event=last[0]["id"] if last else 0, told=[m["id"] for m in ms.recent(100)], live={})
        self.frame += 1
        for mid, msg in list((s.get("live") or {}).items()):
            m = ms.get(mid)
            if not m:
                s["live"].pop(mid)
                continue
            busy = m["state"] in ("queued", "running")
            text = progress(m, self.frame)
            if text != self.drawn.get(mid):
                self.drawn[mid] = text
                self.edit(msg, text, None if busy else self._after(m))
            if not busy:
                s["live"].pop(mid)
                self.drawn.pop(mid, None)
                s["told"] = [*s.get("told", []), mid][-200:]
        now = self.now()
        if not 7 <= now.hour < 22:  # nights are quiet; what waited comes with the morning
            if json.dumps(s, sort_keys=True) != before:
                self._save(st, s)
            return bool(s.get("live"))
        look: List[Dict[str, Any]] = []
        for m in reversed(ms.recent(30)):
            if m["state"] in ("ready", "needs you") and m["id"] not in s.get("told", []) and m["id"] not in s.get("live", {}):
                s["told"] = [*s.get("told", []), m["id"]][-200:]
                if ms.level(m["project"]) != "notify":
                    continue
                if m["state"] == "ready":
                    self.say("<b>A fix is ready.</b>\n\n" + progress(m), self._after(m))
                else:
                    look.append(m)
        if look:  # one message, however many tests ended this way
            self.say("<b>Tested, but not proved safe.</b>\n\n" + "\n\n".join(f"{'🟥' if m['verdict'] == 'Breaks tests' else '🟧'} <b>{esc(m['title'])}</b> in {esc(m['project'])}\n{esc(cut(m['reason'], 260))}" for m in look[:6]),
                     [[(f"How it was tested {i}" if len(look) > 1 else "How it was tested", f"how:{m['id']}")] for i, m in enumerate(look[:6], 1)])
        ev = st.sync_events_since(int(s.get("event") or 0), 50)
        if ev:
            s["event"] = ev[-1]["id"]
            lines = [f"🟥 <b>{esc(e['project'])}</b>: {esc(cut(e['message'], 200))}" for e in ev if e["kind"] == "urgent"]
            if lines:
                self.say("\n".join(lines[:8]), [[("See fixes", "menu:fixes")]])
            for e in ev:
                n = re.search(r"Found (\d+)", e["message"]) if e["kind"] == "similar" else None
                if n:
                    found = s.setdefault("found", {})
                    found[e["project"]] = found.get(e["project"], 0) + int(n.group(1))
                    s["found_at"] = now.isoformat()
        if s.get("found") and (now - datetime.fromisoformat(s["found_at"])).total_seconds() >= 600:  # one message for the whole round
            found = s.pop("found")
            total = sum(found.values())
            self.say(f"🆕 <b>{total} new project{'s' if total != 1 else ''} like yours</b>\n" + "\n".join(f"{esc(p)}: {c}" for p, c in sorted(found.items(), key=lambda x: -x[1])[:10]), [[("Show them", "menu:similar")]])
        day = now.date().isoformat()
        at = re.fullmatch(r"(\d{1,2}):(\d{2})", os.environ.get("HERMES_MORNING_AT", "07:30").strip())
        h, mi = (int(at.group(1)), int(at.group(2))) if at else (7, 30)
        if s.get("day") != day and (now.hour, now.minute) >= (h, mi):
            s["day"] = day
            if now.hour < 12:  # a computer switched on in the evening does not say good morning
                self.today(st, morning=True)
        if json.dumps(s, sort_keys=True) != before:
            self._save(st, s)
        return bool(s.get("live"))

    @staticmethod
    def _after(m: Dict[str, Any]) -> List[List[Tuple[str, str]]]:
        row = [("How it was tested", f"how:{m['id']}")]
        return [[("Create branch", f"branch:{m['card_id']}"), *row]] if m["state"] == "ready" else [row]


MENU = [[("Today", "menu:today"), ("Fixes", "menu:fixes")], [("Projects", "menu:projects"), ("Similar projects", "menu:similar")], [("This week", "menu:week")]]


def weekly(st: Any, names: List[str], days: int = 7) -> Dict[str, Any]:
    """Counted from what was written down, nothing estimated."""
    from datetime import timedelta, timezone

    from app.agents.missions import Missions
    from app.agents.similar import overview
    from app.agents.status import project_status

    since = (datetime.now(timezone.utc) - timedelta(days=days)).isoformat()
    ms = [m for m in Missions(st).recent(100) if m["created_at"] >= since]
    kept = [dict(r) for r in st.conn.execute("SELECT * FROM lessons WHERE created_at >= ? AND result = 'kept'", (since,)).fetchall()]
    return {"tested": len(ms), "proved": sum(m["verdict"] == "Safe to merge" for m in ms), "broke": sum(m["verdict"] == "Breaks tests" for m in ms),
            "by_itself": sum(m["trigger_by"] in ("new flaw", "code changed") for m in ms), "kept": len(kept), "similar_new": sum(p["new"] for p in overview(st, names)),
            "projects": [{"project": n, **project_status(st, n)} for n in names if st.get_dossier(n)]}


def weekly_text(st: Any, names: List[str]) -> str:
    w = weekly(st, names)
    s = lambda n, one, many: f"{n} {one if n == 1 else many}"  # noqa: E731
    lines = ["<b>Your week with HERMES</b>", "", f"🔧 {s(w['tested'], 'fix was', 'fixes were')} tested, {w['by_itself']} without being asked", f"✅ {w['proved']} proved safe, ❌ {w['broke']} would have broken your code",
             f"🌿 {s(w['kept'], 'fix', 'fixes')} kept by you", f"🆕 {s(w['similar_new'], 'new project', 'new projects')} like yours", ""]
    return "\n".join(lines + [f"{WORD_MARK.get(p['word'], '⬜')} {esc(p['project'])}: {esc(p['word'])}" for p in w["projects"][:12]])


# --- n8n: optional, gets every event ------------------------------------------------------------------------------

def push_n8n(st: Any, post: Callable = requests.post) -> int:
    """Send new events to HERMES_N8N_EVENTS_WEBHOOK, in order. An event is only ticked off when n8n took it."""
    url = (os.environ.get("HERMES_N8N_EVENTS_WEBHOOK") or "").strip()
    if not url:
        return 0
    f = st.get_fact("*", "n8n-events")
    if not f.get("note"):
        last = st.recent_sync_events(1)
        st.put_fact("*", "n8n-events", note=str(last[0]["id"] if last else 0))
        return 0
    sent = 0
    for e in st.sync_events_since(int(f["note"]), 20):
        if e["kind"] in ("ready", "urgent", "similar", "mission", "memory", "failed"):
            try:
                if post(url, json={"kind": e["kind"], "project": e["project"], "message": e["message"], "at": e["created_at"]}, timeout=5).status_code >= 300:
                    break
            except requests.RequestException:
                break
            sent += 1
        st.put_fact("*", "n8n-events", note=str(e["id"]))
    return sent


# --- running ----------------------------------------------------------------------------------------------------

_stop = threading.Event()
_threads: List[threading.Thread] = []
BOT: Optional[Bot] = None


def start_background(open_store: Callable, projects: Callable, make_client: Callable, approve: Callable) -> bool:
    global BOT
    if any(t.is_alive() for t in _threads):
        return False
    from app.llm.client import load_llm_env

    load_llm_env()
    _stop.clear()
    token = (os.environ.get("TELEGRAM_BOT_TOKEN") or "").strip()
    BOT = Bot(token, os.environ.get("TELEGRAM_CHAT_ID", ""), open_store, projects, make_client, approve) if token else None
    if not token:
        STATUS.update(state="off", say="No Telegram bot is set up.", bot="")

    def listen() -> None:
        assert BOT is not None
        while not _stop.is_set() and not BOT.hello():
            _stop.wait(30)
        while not _stop.is_set():
            BOT.poll()

    def speak() -> None:
        while not _stop.is_set():
            moving = False
            try:
                st = open_store()
                try:
                    push_n8n(st)
                    moving = bool(BOT and STATUS["state"] == "on" and BOT.push(st))
                finally:
                    st.close()
            except Exception as exc:
                print(f"[HERMES] A message could not be sent ({type(exc).__name__}).", flush=True)
            _stop.wait(2 if moving else 5)

    _threads[:] = [threading.Thread(target=speak, name="hermes-speak", daemon=True)] + ([threading.Thread(target=listen, name="hermes-telegram", daemon=True)] if BOT else [])
    for t in _threads:
        t.start()
    return True


def stop_background() -> None:
    _stop.set()
