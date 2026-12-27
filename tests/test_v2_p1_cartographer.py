"""Tests for HERMES v2 Phase P1: Cartographer dossier builder."""
import json
from pathlib import Path

from app.agents.cartographer import build_dossier, render_dossier_markdown


def test_cartographer_scans_mixed_project(tmp_path):
    (tmp_path / "README.md").write_text("# Demo\n\nA local demo tool.\n\n- Audits packages\n", encoding="utf-8")
    (tmp_path / "requirements.txt").write_text("requests>=2.31.0\npytest==8.0.0\n", encoding="utf-8")
    (tmp_path / "package.json").write_text(
        json.dumps({"dependencies": {"vite": "^8.2.0"}, "scripts": {"dev": "vite"}}),
        encoding="utf-8",
    )
    (tmp_path / "package-lock.json").write_text(
        json.dumps({"packages": {"node_modules/vite": {"version": "8.2.2"}}}),
        encoding="utf-8",
    )
    (tmp_path / "main.py").write_text("import os\n\ndef run():\n    return 1\n", encoding="utf-8")

    d = build_dossier(tmp_path, project_name="Demo")
    assert d.status == "ok"
    assert set(d.stack) == {"python", "node"}
    assert "```mermaid" in render_dossier_markdown(d)
    by_name = {dep.name: dep for dep in d.dependencies}
    assert by_name["requests"].floor_version == "2.31.0"
    assert by_name["pytest"].locked_version == "8.0.0"
    assert by_name["vite"].locked_version == "8.2.2"


def test_cartographer_missing_dir_reports_failure_reason(tmp_path):
    missing = tmp_path / "does-not-exist"
    d = build_dossier(missing, project_name="Missing")
    assert d.status == "failed"
    assert d.failure_reason is not None
    assert "does not exist" in d.failure_reason.lower()


def test_cartographer_scans_hermes_repo():
    root = Path(__file__).resolve().parent.parent
    d = build_dossier(root, project_name="hermes")
    assert d.status == "ok"
    assert "python" in d.stack
    assert "node" in d.stack
    assert len(d.dependencies) > 0
    assert len(d.stack) == len(set(d.stack))
    forbidden = {"Flask", "NATS", "RabbitMQ (pika)", "Prometheus", "ChromaDB", "Redis", "Postgres", "OpenAI client"}
    assert not (set(d.infra) & forbidden), f"False-positive infra found: {set(d.infra) & forbidden}"


def test_cartographer_per_package_version_and_ignores_venv_and_validation(tmp_path):
    (tmp_path / "requirements.txt").write_text("uvicorn==0.35.0\npyyaml==6.0.1\n", encoding="utf-8")
    (tmp_path / ".venv-phase1" / "Lib" / "site-packages").mkdir(parents=True)
    (tmp_path / ".venv-phase1" / "Lib" / "site-packages" / "package.json").write_text("{}", encoding="utf-8")
    (tmp_path / "app-codex-validation").mkdir()
    (tmp_path / "app-codex-validation" / "requirements.txt").write_text("fake==1.0.0\n", encoding="utf-8")
    (tmp_path / "examples" / "demo").mkdir(parents=True)
    (tmp_path / "examples" / "demo" / "requirements.txt").write_text("demo-only==9.9.9\n", encoding="utf-8")

    d = build_dossier(tmp_path, project_name="Clean")
    by_name = {dep.name: dep for dep in d.dependencies}
    assert by_name["uvicorn"].locked_version == "0.35.0"
    assert by_name["pyyaml"].locked_version == "6.0.1"
    assert "fake" not in by_name
    assert "demo-only" not in by_name
    assert all(".venv-phase1" not in m for m in d.manifests)


def test_cartographer_unrelated_folders_get_zero_edges(tmp_path):
    (tmp_path / "api").mkdir()
    (tmp_path / "ui").mkdir()
    (tmp_path / "api" / "server.py").write_text("import json\n", encoding="utf-8")
    (tmp_path / "ui" / "app.py").write_text("import os\n", encoding="utf-8")

    d = build_dossier(tmp_path, project_name="Unrelated")
    assert d.edges == []


def test_controller_grouping_and_cross_repo_classes(tmp_path):
    from app.agents.cartographer.scanner import verify_cross_repo_classes

    auth_dir = tmp_path / "svc" / "auth-service"
    auth_dir.mkdir(parents=True)
    (auth_dir / "AuthController.java").write_text(
        '@RequestMapping("/api/v1/auth")\n@PostMapping("/register")\n@PostMapping("/login")\n',
        encoding="utf-8",
    )
    d = build_dossier(tmp_path, project_name="grouped")
    texts = [c.text for c in d.capabilities]
    assert any(t.startswith("authentication") and "register" in t and "login" in t for t in texts)
    assert not any("REQUEST /api/v1/auth" in t for t in texts)

    other = tmp_path / "debate_repo"
    other.mkdir()
    (other / "critic.py").write_text("class Critic:\n    pass\n", encoding="utf-8")
    hits = verify_cross_repo_classes(["Critic"], {"debate": other})
    assert "debate" in hits
    assert hits["debate"][0].startswith("Critic@critic.py:1")


def test_verify_claim_cross_repo_derives_terms_dynamically(tmp_path):
    from app.agents.cartographer.scanner import verify_claim_cross_repo

    repo = tmp_path / "fixture_repo"
    repo.mkdir()
    (repo / "blinker.py").write_text("class QuantumBlinker:\n    pass\n", encoding="utf-8")
    hits = verify_claim_cross_repo("Runs a QuantumBlinker verification pipeline", {"fixture": repo})
    assert "fixture" in hits
    assert any(h.startswith("QuantumBlinker@blinker.py:1") for h in hits["fixture"])
