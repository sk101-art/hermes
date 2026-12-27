"""Offline tests for HERMES v2 Phase P2: Scout cache + Guardian advisory analysis."""
from app.agents.guardian import analyze_npm_audit, analyze_pypi_signal, min_safe_version
from app.agents.scout import HttpCache, Signal


def test_http_cache_roundtrip(tmp_path):
    cache = HttpCache(tmp_path / "cache.db")
    try:
        assert cache.get("pypi:requests==2.31.0") is None
        cache.set("pypi:requests==2.31.0", {"vulnerabilities": [{"id": "CVE-1"}]}, ttl_seconds=60)
        assert cache.get("pypi:requests==2.31.0") == {"vulnerabilities": [{"id": "CVE-1"}]}
    finally:
        cache.close()


def test_guardian_computes_safe_version_for_requests_and_mcp():
    assert min_safe_version([["2.32.0", "2.32.4"], ["2.33.0"]]) == "2.33.0"
    sig = Signal(
        source="pypi",
        kind="advisories",
        subject="mcp",
        version="1.2.0",
        url="https://pypi.org/pypi/mcp/1.2.0/json",
        payload={"vulnerabilities": [{"id": "GHSA-mcp-1", "fixed_in": ["1.28.1"], "summary": "Input handling issue"}]},
    )
    findings = analyze_pypi_signal(sig, version_kind="floor")
    assert len(findings) == 1
    assert findings[0].safe_version == "1.28.1"
    assert findings[0].version_kind == "floor"


def test_guardian_parses_npm_audit_critical_and_high():
    sig = Signal(
        source="npm_audit",
        kind="advisories",
        subject="frontend",
        payload={
            "vulnerabilities": {
                "vite": {
                    "severity": "critical",
                    "isDirect": True,
                    "range": "<=8.4.5",
                    "via": [{"title": "launch-editor escapeCmdArgs omits % escaping on Windows", "source": 123, "url": "https://npmjs.com/advisories/123"}],
                    "fixAvailable": {"name": "vite", "version": "8.4.6"},
                },
                "dep-a": {"severity": "high", "isDirect": False, "via": ["other"], "fixAvailable": True},
            }
        },
    )
    findings = analyze_npm_audit(sig)
    by_pkg = {f.package: f for f in findings}
    assert by_pkg["vite"].severity == "critical"
    assert by_pkg["vite"].safe_version == "8.4.6"
    assert by_pkg["dep-a"].severity == "high"


def test_exposure_severity_and_action_wording():
    from app.agents.guardian.analyzer import card_severity, format_action

    # Floor-only critical -> capped at plan (fresh-install risk)
    sev, label = card_severity(["critical"], current_count=0, floor_count=2)
    assert sev == "plan"
    assert label == "fresh-install risk"

    # Current moderate -> plan, current critical -> critical
    assert card_severity(["plan"], current_count=1, floor_count=1)[0] == "plan"
    assert card_severity(["critical"], current_count=1, floor_count=1)[0] == "critical"

    # Floor-only action wording
    act = format_action("sentence-transformers", "5.6.0", "6.0.0", floor_only=True, manifest_file="requirements.txt")
    assert "raise the floor in requirements.txt to >=5.6.0" in act
    assert "installed 6.0.0 is already safe" in act

    # Never suggest a downgrade when current >= safe
    nd = format_action("fastapi", "0.109.1", "0.128.8", floor_only=False, manifest_file="requirements.txt")
    assert "already >= 0.109.1" in nd
    assert "upgrade fastapi" not in nd


def test_fixed_event_never_yields_no_fix_released():
    from app.agents.guardian.analyzer import analyze_pypi_signal

    sig = Signal(
        source="pypi",
        kind="advisories",
        subject="example-pkg",
        version="1.0.0",
        url="https://pypi.org/pypi/example-pkg/1.0.0/json",
        payload={"vulnerabilities": [{"id": "GHSA-test-fixed", "fixed_in": ["1.0.1"], "summary": "Fix available"}]},
    )
    findings = analyze_pypi_signal(sig, version_kind="installed")
    assert len(findings) == 1
    assert findings[0].safe_version == "1.0.1"
    assert "no fix released" not in (findings[0].action or "").lower()


def test_downgrade_uncalled_drops_one_level_and_cites_call_sites():
    from app.agents.guardian.analyzer import downgrade_uncalled

    sev, reason = downgrade_uncalled(
        "high",
        vulnerable_fn_called=False,
        call_sites=["AuthController.java:82", "JwtUtil.java:48", "JwtUtil.java:58"],
    )
    assert sev == "plan"
    assert "AuthController.java:82" in reason
    assert "JwtUtil.java:48" in reason

    kept_sev, _ = downgrade_uncalled("high", vulnerable_fn_called=True)
    assert kept_sev == "high"


def test_conductor_stubbed_maven_cards_and_severities(tmp_path, monkeypatch):
    from app.agents.conductor import run_pipeline

    (tmp_path / "pom.xml").write_text("<project></project>", encoding="utf-8")
    (tmp_path / "AuthController.java").write_text(
        "class AuthController { void f(String t) { Jwts.parser().parseSignedClaims(t); } }\n",
        encoding="utf-8",
    )
    monkeypatch.setattr(
        "app.agents.conductor.scan_maven_services",
        lambda *_a, **_kw: {
            "counts": {},
            "checked": 3,
            "advisories": [
                {"name": "org.springframework.boot:spring-boot-starter-actuator", "version": "3.2.5", "id": "GHSA-mgvc-8q2h-5pgc"},
                {"name": "org.postgresql:postgresql", "version": "42.6.2", "id": "GHSA-98qh-xjc8-98pq"},
                {"name": "io.jsonwebtoken:jjwt-impl", "version": "0.12.5", "id": "GHSA-j78m-9g88-c867"},
            ],
        },
    )
    res = run_pipeline(
        tmp_path, "stub-java",
        cache_path=tmp_path / "cache.db",
        agents_db_path=tmp_path / "agents.db",
        use_network=True,
    )
    by_title = {c["title"]: c for c in res["cards"]}
    for c in res["cards"]:
        for field in ("severity", "title", "action", "evidence", "why_it_matters"):
            assert c.get(field), f"Card missing {field}: {c}"
    assert any("org.springframework.boot:spring-boot-starter-actuator@3.2.5" in c["title"] for c in res["cards"])


def test_npm_audit_timeout_reported_as_unchecked(tmp_path, monkeypatch):
    from app.agents.conductor import run_pipeline

    (tmp_path / "package.json").write_text('{"dependencies":{"left-pad":"1.0.0"}}', encoding="utf-8")
    (tmp_path / "package-lock.json").write_text('{"packages":{}}', encoding="utf-8")
    monkeypatch.setattr("app.agents.conductor.fetch_npm_audit", lambda *_a, **_kw: None)
    res = run_pipeline(tmp_path, "timeout-proj", cache_path=tmp_path / "cache.db", agents_db_path=tmp_path / "agents.db", use_network=True)
    assert res["failed_sources"] >= 1
    assert any("npm_audit" in u for u in res["unchecked"])
    assert res["cards"] == []  # a failed source never looks clean: it is listed as unchecked


def test_no_placeholder_evidence_in_cards():
    import re
    from app.agents.guardian.analyzer import analyze_npm_audit

    sig = Signal(
        source="npm_audit",
        kind="advisories",
        subject="app",
        payload={
            "vulnerabilities": {
                "pkg-a": {"severity": "high", "isDirect": True, "via": [{"url": "https://github.com/advisories/GHSA-1234-5678-9abc"}], "fixAvailable": True}
            }
        },
    )
    findings = analyze_npm_audit(sig, locked_versions={"pkg-a": "1.0.0"})
    assert re.match(r"^(GHSA-|CVE-|https://)", findings[0].advisory_id, re.I)


def test_merge_splits_shipped_and_dev_cards(tmp_path, monkeypatch):
    from app.agents.conductor import run_pipeline

    (tmp_path / "package.json").write_text('{"dependencies":{"shipped":"1.0.0"},"devDependencies":{"devtool":"1.0.0"}}', encoding="utf-8")
    (tmp_path / "package-lock.json").write_text(
        '{"packages":{"node_modules/shipped":{"version":"1.0.0"},"node_modules/devtool":{"version":"1.0.0","dev":true}}}',
        encoding="utf-8",
    )
    sig = Signal(
        source="npm_audit",
        kind="advisories",
        subject="proj",
        payload={
            "vulnerabilities": {
                "shipped": {"severity": "critical", "isDirect": True, "via": [{"url": "https://github.com/advisories/GHSA-aaaa-bbbb-cccc"}], "fixAvailable": True},
                "devtool": {"severity": "critical", "isDirect": True, "via": [{"url": "https://github.com/advisories/GHSA-dddd-eeee-ffff"}], "fixAvailable": True},
            }
        },
    )
    monkeypatch.setattr("app.agents.conductor.fetch_npm_audit", lambda *_a, **_kw: sig)
    res = run_pipeline(tmp_path, "split-proj", cache_path=tmp_path / "cache.db", agents_db_path=tmp_path / "agents.db", use_network=True)
    assert len(res["cards"]) == 2
    sevs = sorted(c["severity"] for c in res["cards"])
    assert sevs == ["critical", "plan"]


def test_compute_shipped_npm_reachability():
    from app.agents.guardian.analyzer import compute_shipped_npm

    pkg_json = {"dependencies": {"next": "16.0.0"}, "devDependencies": {"vitest": "3.0.0"}}
    lock = {
        "packages": {
            "node_modules/next": {"version": "16.0.0", "dependencies": {"postcss": "8.5.0"}},
            "node_modules/postcss": {"version": "8.5.0"},
            "node_modules/vitest": {"version": "3.0.0", "dependencies": {"tinypool": "1.1.0"}},
            "node_modules/tinypool": {"version": "1.1.0"},
        }
    }
    shipped, paths = compute_shipped_npm(pkg_json, lock)
    assert "next" in shipped
    assert "postcss" in shipped
    assert paths["postcss"] == ["next", "postcss"]
    assert "vitest" not in shipped
    assert "tinypool" not in shipped


def test_find_shipped_js_imports_overrides_dev(tmp_path):
    from app.agents.guardian.analyzer import find_shipped_js_imports

    (tmp_path / "src").mkdir()
    (tmp_path / "src" / "app.ts").write_text("import sharp from 'sharp';\n", encoding="utf-8")
    (tmp_path / "src" / "app.test.ts").write_text("import vitest from 'vitest';\n", encoding="utf-8")
    (tmp_path / "vite.config.ts").write_text("import vite from 'vite';\n", encoding="utf-8")
    (tmp_path / "eslint.config.mjs").write_text("import tsEslint from 'typescript-eslint';\n", encoding="utf-8")
    found = find_shipped_js_imports(tmp_path, ["sharp", "vitest", "vite", "typescript-eslint"])
    assert found == {"sharp": "src/app.ts:1"}


def test_conductor_reachability_and_import_override(tmp_path, monkeypatch):
    from app.agents.conductor import run_pipeline

    (tmp_path / "src").mkdir()
    (tmp_path / "src" / "main.ts").write_text("import impdev from 'impdev';\n", encoding="utf-8")
    (tmp_path / "package.json").write_text('{"dependencies":{},"devDependencies":{"devroot":"1.0.0","impdev":"1.0.0"}}', encoding="utf-8")
    (tmp_path / "package-lock.json").write_text(
        '{"packages":{"node_modules/devroot":{"version":"1.0.0","dependencies":{"devtrans":"1.0.0"}},"node_modules/devtrans":{"version":"1.0.0"},"node_modules/impdev":{"version":"1.0.0"}}}',
        encoding="utf-8",
    )
    sig = Signal(
        source="npm_audit",
        kind="advisories",
        subject="proj",
        payload={
            "vulnerabilities": {
                "devtrans": {"severity": "critical", "isDirect": False, "via": [{"url": "https://github.com/advisories/GHSA-1111-2222-3333"}], "fixAvailable": True},
                "impdev": {"severity": "critical", "isDirect": True, "via": [{"url": "https://github.com/advisories/GHSA-4444-5555-6666"}], "fixAvailable": True},
            }
        },
    )
    monkeypatch.setattr("app.agents.conductor.fetch_npm_audit", lambda *_a, **_kw: sig)
    res = run_pipeline(tmp_path, "reach-proj", cache_path=tmp_path / "cache.db", agents_db_path=tmp_path / "agents.db", use_network=True)
    by_sev = {c["severity"]: c for c in res["cards"]}
    assert "impdev" in by_sev["critical"]["title"]
    assert "src/main.ts:1" in by_sev["critical"]["call_sites"]
    assert "devtrans" in by_sev["plan"]["title"]
