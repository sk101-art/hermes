"""The Telegram bot, the event feed for n8n, the weekly count and the deploy gate. No network, no real token."""
import json
from datetime import datetime

import pytest
import requests

from app.agents import missions as ms
from app.agents import telegram as tg
from app.agents.store import AgentStore

TOKEN = "123:fake"
CARD = {"id": "c1", "run_id": "r", "agent": "guardian", "kind": "security", "headline": "Upgrade <libx> to 2.0", "severity": "critical", "confidence": 0.9, "project": "shop",
        "summary": "s", "why_it_matters": "w", "do_this": "Upgrade it", "evidence": [], "patch": {"command": "pip install libx==2.0", "package": "libx", "version": "2.0", "ecosystem": "PyPI"}, "facts": {"package": "libx", "fix": "2.0"}, "status": "open"}


class Fake:
    def __init__(self):
        self.sent, self.inbox, self.fail = [], [], None

    def __call__(self, url, data, files, timeout):
        assert url.startswith(f"https://api.telegram.org/bot{TOKEN}/")
        m = url.rsplit("/", 1)[1]
        if self.fail:
            return self.fail
        if m == "getUpdates":
            got, self.inbox = self.inbox, []
            return 200, {"ok": True, "result": got}
        self.sent.append((m, data))
        return 200, {"ok": True, "result": {"message_id": len(self.sent), "username": "my_bot"}}

    def texts(self):
        return [d.get("text") or d.get("caption") or "" for m, d in self.sent if m in ("sendMessage", "sendPhoto", "editMessageText")]


@pytest.fixture
def bot(tmp_path, monkeypatch):
    monkeypatch.setattr(ms, "code_key", lambda p: "k")
    monkeypatch.setattr(ms, "wake", lambda: None)
    monkeypatch.setitem(tg.STATUS, "state", "on")
    db = tmp_path / "a.db"
    st = AgentStore(db)
    st.save_dossier("shop", {"project_name": "shop", "summary": "a shop"}, "r")
    st.save_cards("shop", "r", [dict(CARD)])
    f, asked = Fake(), []
    b = tg.Bot(TOKEN, "42", lambda: AgentStore(db), lambda: [("shop", str(tmp_path))], lambda s: None, lambda cid: asked.append(cid) or {"ok": True, "branch": "hermes/libx"},
               http=f, now=lambda: datetime(2026, 12, 28, 10, 0))
    b.f, b.st, b.asked, b.n = f, st, asked, 0
    yield b
    st.close()


def _msg(b, text, chat=42):
    b.n += 1
    b.f.inbox.append({"update_id": b.n, "message": {"text": text, "chat": {"id": chat, "type": "private"}}})
    b.poll(0)


def _tap(b, data, chat=42):
    b.n += 1
    b.f.inbox.append({"update_id": b.n, "callback_query": {"id": "q", "data": data, "message": {"chat": {"id": chat, "type": "private"}}}})
    b.poll(0)


def _finish(b, verdict="Safe to merge", state="ready"):
    m = ms.Missions(b.st).for_card("c1")
    b.st.conn.execute("UPDATE missions SET state=?, verdict=?, reason='Your tests pass.', result_json=? WHERE id=?", (state, verdict, json.dumps({"ok": True}), m["id"]))
    b.st.conn.commit()
    return m["id"]


def test_strangers_get_no_answer(bot):
    _msg(bot, "/today", chat=7)
    _tap(bot, "branch:c1", chat=7)
    assert bot.f.sent == [] and bot.asked == []


def test_first_start_tells_the_number_and_nothing_else(bot):
    bot.chat = ""
    _msg(bot, "/today", chat=7)
    assert bot.f.sent == []
    _msg(bot, "/start", chat=7)
    assert "TELEGRAM_CHAT_ID=7" in bot.f.texts()[0]
    assert bot.push(bot.st) is False


def test_buttons_never_carry_a_local_address(bot):
    for c in ("/start", "/today", "/fixes", "/projects", "/similar", "/week", "/nonsense"):
        _msg(bot, c)
    raw = json.dumps(bot.f.sent)
    assert "127.0.0.1" not in raw and "localhost" not in raw and TOKEN not in raw
    assert "Upgrade &lt;libx&gt; to 2.0" in "".join(bot.f.texts())  # project text can never break a message


def test_a_test_moves_in_one_message_and_ends_with_a_branch_button(bot):
    bot.push(bot.st)  # first start
    _tap(bot, "test:c1")
    assert bot.push(bot.st) is True
    mid = _finish(bot)
    assert bot.push(bot.st) is False
    edits = [d for m, d in bot.f.sent if m == "editMessageText"]
    assert len({d["message_id"] for d in edits}) == 1 and "Safe to merge" in edits[-1]["text"]
    assert f"how:{mid}" in json.dumps(edits[-1]) and "branch:c1" in json.dumps(edits[-1])
    _tap(bot, "branch:c1")
    assert bot.asked == ["c1"] and "Nothing was pushed" in bot.f.texts()[-1]


def test_no_branch_without_a_tested_fix(bot):
    _tap(bot, "branch:c1")
    assert bot.asked == [] and "Test this fix first" in bot.f.texts()[-1]
    _tap(bot, "test:c1")
    _finish(bot, "Breaks tests", "needs you")
    _tap(bot, "branch:c1")
    assert bot.asked == []


def test_first_start_sends_nothing_old_and_new_things_come_once(bot):
    bot.st.add_sync_event("shop", "urgent", "old")
    bot.push(bot.st)
    assert "old" not in "".join(bot.f.texts())
    bot.st.add_sync_event("shop", "urgent", "Upgrade liby")
    bot.st.add_sync_event("shop", "synced", "noise")
    n = len(bot.f.sent)
    bot.push(bot.st)
    bot.push(bot.st)
    assert len(bot.f.sent) == n + 1 and "Upgrade liby" in bot.f.texts()[-1]


def test_morning_comes_once_and_nights_are_quiet(bot):
    bot.now = lambda: datetime(2026, 12, 29, 5, 0)
    bot.push(bot.st)
    bot.st.add_sync_event("shop", "urgent", "at night")
    bot.push(bot.st)
    assert bot.f.sent == []
    bot.now = lambda: datetime(2026, 12, 29, 7, 31)
    bot.push(bot.st)
    bot.push(bot.st)
    t = bot.f.texts()
    assert sum("Good morning" in x for x in t) == 1 and sum("at night" in x for x in t) == 1


def test_problems_are_said_in_words_and_the_token_stays_out(bot, capsys):
    for fail, word in (((401, {}), "refused the bot token"), ((409, {}), "Another program"), ((400, {"description": "Bad Request: chat not found"}), "/start")):
        bot.f.fail = fail
        assert bot.say("x") is None and word in tg.STATUS["say"]

    def down(*a):
        raise requests.ConnectionError(f"https://api.telegram.org/bot{TOKEN}/sendMessage")
    bot.http = down
    assert bot.say("x") is None
    out = capsys.readouterr()
    assert TOKEN not in tg.STATUS["say"] + out.out + out.err


def test_project_level_from_the_phone(bot):
    _tap(bot, f"lv:{tg.key_of('shop')}:notify")
    assert ms.Missions(bot.st).level("shop") == "notify"
    _tap(bot, f"lv:{tg.key_of('shop')}:merge")
    assert ms.Missions(bot.st).level("shop") == "notify"


def test_events_reach_n8n_in_order_and_wait_when_it_is_off(bot, monkeypatch):
    got, up = [], [False]

    class R:
        status_code = 200

    def post(url, json, timeout):
        if not up[0]:
            raise requests.ConnectionError("off")
        got.append(json["message"])
        return R()
    assert tg.push_n8n(bot.st, post) == 0
    monkeypatch.setenv("HERMES_N8N_EVENTS_WEBHOOK", "http://127.0.0.1:5678/webhook/hermes-events")
    tg.push_n8n(bot.st, post)
    for i in (1, 2):
        bot.st.add_sync_event("shop", "urgent", f"e{i}")
    assert tg.push_n8n(bot.st, post) == 0
    up[0] = True
    assert tg.push_n8n(bot.st, post) == 2 and got == ["e1", "e2"] and tg.push_n8n(bot.st, post) == 0


def test_week_is_counted_and_picture_is_optional(bot, monkeypatch):
    _tap(bot, "test:c1")
    _finish(bot)
    w = tg.weekly(bot.st, ["shop"])
    assert w["tested"] == 1 and w["proved"] == 1 and w["broke"] == 0 and "1 fix was tested" in tg.weekly_text(bot.st, ["shop"])
    import builtins
    real = builtins.__import__
    monkeypatch.setattr(builtins, "__import__", lambda n, *a, **k: (_ for _ in ()).throw(ImportError()) if n == "PIL" else real(n, *a, **k))
    assert tg.card_image([("a", "Caution")], "t") is None


def test_ask_only_knows_projects_still_in_the_list(bot):
    bot.st.save_dossier("gone", {"project_name": "gone", "summary": "old"}, "r")
    bot.st.save_cards("gone", "r", [{**CARD, "id": "c9", "project": "gone", "headline": "Old problem"}])
    _msg(bot, "what should I fix first?")
    assert "gone" not in bot.f.texts()[-1] and "Old problem" not in bot.f.texts()[-1] and "libx" in bot.f.texts()[-1]


def test_a_fix_tested_twice_is_counted_once(bot):
    for _ in range(2):
        _tap(bot, "test:c1")
        _finish(bot)
    assert len(ms.Missions(bot.st).recent(9)) == 2
    _msg(bot, "/today")
    assert "1 tested fix is ready" in "".join(bot.f.texts())


def test_similar_projects_arrive_as_one_message_when_the_round_is_over(bot):
    bot.push(bot.st)
    bot.st.add_sync_event("shop", "similar", "Found 8 new projects like shop.")
    bot.push(bot.st)
    bot.st.add_sync_event("rag", "similar", "Found 1 new project like rag.")
    bot.now = lambda: datetime(2026, 12, 28, 10, 2)
    bot.push(bot.st)
    assert not any("new project" in t for t in bot.f.texts())
    bot.now = lambda: datetime(2026, 12, 28, 10, 13)
    bot.push(bot.st)
    bot.push(bot.st)
    got = [t for t in bot.f.texts() if "new project" in t]
    assert len(got) == 1 and "9 new projects" in got[0] and "shop: 8" in got[0]


def test_help_names_a_real_project(bot):
    _msg(bot, "hi")
    assert "Is shop safe to deploy?" in bot.f.texts()[-1] and "&lt;project" not in bot.f.texts()[-1]


def test_no_install_command_is_made_up_for_a_gpu_build():
    from app.agents.guardian.analyzer import _build_action

    t = _build_action("torch", "2.13.0", "cu121")
    assert "pip install" not in t and "+cu121" not in t and "2.13.0 or newer" in t


def test_a_test_that_needs_a_look_is_told_too(bot):
    bot.push(bot.st)
    ms.Missions(bot.st).set_level("shop", "notify")
    ms.Missions(bot.st).queue(bot.st.get_card("c1"), "new flaw", "k")
    mid = _finish(bot, "Review needed", "needs you")
    bot.push(bot.st)
    bot.push(bot.st)
    got = [t for t in bot.f.texts() if "not proved safe" in t]
    assert len(got) == 1 and f"how:{mid}" in json.dumps(bot.f.sent)
    _msg(bot, "/fixes")
    assert "test:c1" in json.dumps(bot.f.sent[-1])  # it can be tried again from the phone
