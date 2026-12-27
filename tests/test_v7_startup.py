"""Auto-sync is an extra: whatever goes wrong there, the API must still start."""
import sys
import types

import pytest

import app.agents.synchronizer as sy


class _Sync:
    debounce_s = 20
    watching = None

    def __init__(self, paths):
        self.paths = paths

    def projects_fn(self):
        return [(str(i), str(p)) for i, p in enumerate(self.paths)]

    def tick(self):
        pass


@pytest.fixture(autouse=True)
def _clean():
    yield
    sy.stop_background()
    if sy._thread:
        sy._thread.join(3)


class _Observer:
    """Same rule as watchdog: a refused folder raises from start(), or from schedule() once started."""
    refuse = ""

    def __init__(self):
        self.paths, self.running = [], False

    def _open(self, path):
        if path == self.refuse:
            raise OSError(5, "Access is denied")

    def start(self):
        for p in self.paths:
            self._open(p)
        self.running = True

    def schedule(self, _handler, path, recursive=False):
        if self.running:
            self._open(path)
        self.paths.append(path)

    def stop(self):
        self.running = False


def test_one_folder_the_system_refuses_does_not_stop_the_others(tmp_path, monkeypatch):
    bad, good = tmp_path / "bad", tmp_path / "good"
    bad.mkdir(), good.mkdir()
    ev, ob = types.ModuleType("watchdog.events"), types.ModuleType("watchdog.observers")
    ev.FileSystemEventHandler, ob.Observer = object, type("O", (_Observer,), {"refuse": str(bad)})
    monkeypatch.setitem(sys.modules, "watchdog", types.ModuleType("watchdog"))
    monkeypatch.setitem(sys.modules, "watchdog.events", ev)
    monkeypatch.setitem(sys.modules, "watchdog.observers", ob)
    s = _Sync([bad, good])
    assert sy.start_background(s, interval_s=1) is True
    assert s.watching is True and sy._observer.paths == [str(good)]


def test_a_broken_watcher_falls_back_to_polling(tmp_path, monkeypatch):
    def boom(_s):
        raise RuntimeError("x")
    monkeypatch.setattr(sy, "_start_watcher", boom)
    s = _Sync([tmp_path])
    assert sy.start_background(s, interval_s=1) is True and s.watching is False


def test_api_starts_even_when_sync_cannot(monkeypatch, capsys):
    import app.api.v2_routes as r

    monkeypatch.delenv("HERMES_SYNC", raising=False)
    monkeypatch.delenv("HERMES_API_INLINE_WORKER", raising=False)

    def boom():
        raise OSError("disk")
    monkeypatch.setattr(r, "make_synchronizer", boom)
    r._start_synchronizer()
    assert "auto-sync could not start" in capsys.readouterr().out
