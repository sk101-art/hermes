"""No package-lock.json: JavaScript security is checked from resolved ranges, or reported as NOT checked (never silent)."""
import json

import app.agents.conductor as cd
from app.agents.scout.fetcher import Signal


def _proj(tmp_path):
    (tmp_path / "package.json").write_text(json.dumps({"name": "x", "dependencies": {"marked": "^0.3.6"}}))
    (tmp_path / "src").mkdir()
    (tmp_path / "src" / "a.js").write_text("import marked from 'marked';\nexport default (t) => marked(t);\n")
    return tmp_path


def _sig():
    lock = {"packages": {"": {"dependencies": {"marked": "^0.3.6"}}, "node_modules/marked": {"version": "0.3.19"}}}
    vulns = {"marked": {"name": "marked", "severity": "high", "isDirect": True, "range": "<4.0.10", "nodes": ["node_modules/marked"],
                        "via": [{"source": 1, "name": "marked", "title": "Inefficient regular expression in marked", "url": "https://github.com/advisories/GHSA-5v2h-r2cx-5xgj",
                                 "severity": "high", "range": "<4.0.10"}], "fixAvailable": {"name": "marked", "version": "4.0.10", "isSemVerMajor": True}}}
    return Signal(source="npm_audit", kind="advisories", subject="x", url=None,
                  payload={"vulnerabilities": vulns, "metadata": {}, "generated_lock": lock, "resolved_from_ranges": True})


def _stub_network(monkeypatch):
    monkeypatch.setattr(cd, "fetch_package_meta", lambda *a, **k: {})
    monkeypatch.setattr(cd, "fetch_kev", lambda *a, **k: set(), raising=False)
    monkeypatch.setattr(cd, "fetch_epss", lambda *a, **k: {}, raising=False)


def test_no_lockfile_is_checked_from_ranges(tmp_path, monkeypatch):
    _stub_network(monkeypatch)
    monkeypatch.setattr(cd, "fetch_npm_audit_from_ranges", lambda d, **k: _sig())
    r = cd.run_pipeline(_proj(tmp_path), "x", cache_path=tmp_path / "c.db", agents_db_path=tmp_path / "a.db", use_network=True)
    sec = [c for c in r["cards"] if c.get("kind") == "security"]
    assert sec, "a vulnerable dependency without a lockfile must still be found"
    assert not any("npm:" in u for u in r["unchecked"])


def test_unresolvable_ranges_are_reported_not_hidden(tmp_path, monkeypatch):
    _stub_network(monkeypatch)
    monkeypatch.setattr(cd, "fetch_npm_audit_from_ranges", lambda d, **k: None)
    r = cd.run_pipeline(_proj(tmp_path), "x", cache_path=tmp_path / "c.db", agents_db_path=tmp_path / "a.db", use_network=True)
    assert any("JavaScript security was NOT checked" in u for u in r["unchecked"])


def test_missing_timezone_database_uses_the_computer_clock_not_utc(monkeypatch):
    """Windows without `tzdata`: the morning run must stay at local 07:15, not move to UTC."""
    from datetime import datetime, timezone

    import app.runtime.timezone as tzm

    class _NoDB:
        @staticmethod
        def ZoneInfo(name):
            raise Exception("no time zone data")

        @staticmethod
        def available_timezones():
            return set()
    monkeypatch.setattr(tzm, "zoneinfo", _NoDB)
    tz, name, warn = tzm.get_effective_timezone({"runtime": {"timezone": "Asia/Kolkata"}})
    assert tz == datetime.now().astimezone().tzinfo and name == "Asia/Kolkata" and "pip install tzdata" in warn
    assert tz != timezone.utc or datetime.now().astimezone().utcoffset().total_seconds() == 0


def test_a_file_in_a_subfolder_is_named_with_its_folder_once(tmp_path, monkeypatch):
    _stub_network(monkeypatch)
    monkeypatch.setattr(cd, "fetch_npm_audit_from_ranges", lambda d, **k: _sig())
    (tmp_path / "web").mkdir()
    _proj(tmp_path / "web")
    r = cd.run_pipeline(tmp_path, "x", cache_path=tmp_path / "c.db", agents_db_path=tmp_path / "a.db", use_network=True)
    sites = [s for c in r["cards"] if c.get("kind") == "security" for s in c["call_sites"]]
    assert sites and all((tmp_path / s.rsplit(":", 1)[0]).is_file() for s in sites), sites
