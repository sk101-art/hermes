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
