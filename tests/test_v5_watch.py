"""Instant sync: file events wake the loop, bursts coalesce, hidden folders are ignored, polling still works."""
import time

import app.agents.synchronizer as sy


class _FakeSync:
    def __init__(self, root):
        self.root, self.ticks, self.debounce_s = str(root), 0, 20

    def projects_fn(self):
        return [("p", self.root)]

    def tick(self):
        self.ticks += 1
        return {"actions": []}


def test_ignore_rule():
    for path in ("/x/.git/HEAD", "/x/node_modules/a.js", "C:\\\\x\\\\.venv\\\\y.py", "/x/.agent/skills/a.py", "/x/build/out.js"):
        assert sy.WATCH_IGNORE.search(path), path
    assert not sy.WATCH_IGNORE.search("/x/src/app.py")


def test_wake_runs_a_tick_without_waiting_for_the_poll(tmp_path, monkeypatch):
    monkeypatch.setattr(sy, "_start_watcher", lambda s: False)
    s = _FakeSync(tmp_path)
    sy.stop_background()
    sy._thread = None
    assert sy.start_background(s, interval_s=60)
    try:
        sy.wake("test")
        for _ in range(100):
            if s.ticks:
                break
            time.sleep(0.05)
        assert s.ticks >= 1  # woke instantly; the 60 s poll did not have to elapse
    finally:
        sy.stop_background()
        sy._thread = None


def test_real_watcher_sees_a_save_and_coalesces_a_burst(tmp_path, monkeypatch):
    try:
        import watchdog  # noqa: F401
    except Exception:
        return  # optional dependency: polling covers this case
    s = _FakeSync(tmp_path)
    sy.stop_background()
    sy._thread = None
    sy._wake.clear()
    assert sy.start_background(s, interval_s=60)
    try:
        assert s.debounce_s == 0 and getattr(s, "watching", False)
        time.sleep(0.3)
        for i in range(30):
            (tmp_path / f"f{i}.py").write_text("x = 1\n")
        (tmp_path / ".hidden").mkdir()
        for _ in range(120):
            if s.ticks:
                break
            time.sleep(0.05)
        time.sleep(2.5)
        assert 1 <= s.ticks <= 2  # 30 saves -> one re-scan (two at most if the burst straddles the window)
    finally:
        sy.stop_background()
        sy._thread = None
