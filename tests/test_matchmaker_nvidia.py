"""Offline stubbed-HTTP tests for NVIDIA embeddings + reranking in Matchmaker."""
from types import SimpleNamespace

from app.agents.matchmaker.nvidia import NvidiaMatchmaker
from app.agents.scout.fetcher import HttpCache
from app.agents.store import AgentStore


def _make_resp(status_code=200, json_data=None, headers=None):
    return SimpleNamespace(status_code=status_code, json=lambda: json_data or {}, headers=headers or {})


def test_no_key_makes_zero_http_calls(tmp_path):
    calls = []
    nm = NvidiaMatchmaker(
        cache=HttpCache(tmp_path / "cache.db"),
        env={},
        post_fn=lambda *a, **kw: calls.append(a),
    )
    cands = [{"name": "a/b", "text": "hello", "url": "https://github.com/a/b"}]
    out, ranker = nm.rerank("query", cands)
    assert ranker == "keyword"
    assert out == cands
    assert calls == []


def test_60_candidates_batch_2_embed_calls_and_1_rerank_call(tmp_path):
    calls = []

    def fake_post(url, json=None, headers=None, timeout=15):
        calls.append((url, json))
        if "embeddings" in url:
            n = len(json["input"])
            return _make_resp(200, {"data": [{"index": i, "embedding": [1.0, float(i) / 100.0]} for i in range(n)]})
        return _make_resp(200, {"rankings": [{"index": i, "logit": float(100 - i)} for i in range(len(json["passages"]))]})

    cache = HttpCache(tmp_path / "cache.db")
    store = AgentStore(tmp_path / "agents.db")
    nm = NvidiaMatchmaker(cache=cache, store=store, env={"NVIDIA_API_KEY": "test-dummy-val"}, post_fn=fake_post)
    cands = [{"name": f"owner{i}/repo{i}", "text": f"tool {i}", "url": f"https://github.com/owner{i}/repo{i}"} for i in range(60)]
    out, ranker = nm.rerank("my project query", cands)
    assert ranker == "nvidia"
    assert len(out) == 20
    embed_calls = [c for c in calls if "embeddings" in c[0]]
    rerank_calls = [c for c in calls if "reranking" in c[0]]
    # 1 query call + 2 passage batch calls (50 + 10)
    assert len(embed_calls) == 3
    assert len(rerank_calls) == 1
    assert len(rerank_calls[0][1]["passages"]) == 20

    # Second run hits permanent embedding cache + 7d rerank cache -> 0 HTTP calls
    calls.clear()
    out2, ranker2 = nm.rerank("my project query", cands)
    assert ranker2 == "nvidia"
    assert calls == []
    cache.close()
    store.close()


def test_daily_cap_falls_back_without_http(tmp_path):
    cache = HttpCache(tmp_path / "cache.db")
    calls = []
    nm = NvidiaMatchmaker(
        cache=cache,
        env={"NVIDIA_API_KEY": "dummy", "HERMES_NVIDIA_DAILY_CALLS": "0"},
        post_fn=lambda *a, **kw: calls.append(a),
    )
    out, ranker = nm.rerank("q", [{"name": "a/b", "text": "t"}])
    assert ranker == "keyword"
    assert calls == []
    cache.close()


def test_429_retries_once_then_backs_off(tmp_path):
    calls = []

    def fake_429(*a, **kw):
        calls.append(1)
        return _make_resp(429, headers={"Retry-After": "0"})

    cache = HttpCache(tmp_path / "cache.db")
    nm = NvidiaMatchmaker(
        cache=cache,
        env={"NVIDIA_API_KEY": "dummy"},
        post_fn=fake_429,
        sleep_fn=lambda _s: None,
    )
    assert nm.embed(["hello"]) is None
    assert len(calls) == 2  # initial + 1 retry
    assert nm._backed_off() is True
    cache.close()


def test_snippets_zero_excludes_readme_text(tmp_path):
    bodies = []

    def fake_post(url, json=None, headers=None, timeout=15):
        bodies.append(json)
        if "embeddings" in url:
            return _make_resp(200, {"data": [{"index": i, "embedding": [1.0, 0.0]} for i in range(len(json["input"]))]})
        return _make_resp(200, {"rankings": [{"index": 0, "logit": 1.0}]})

    cache = HttpCache(tmp_path / "cache.db")
    nm = NvidiaMatchmaker(
        cache=cache,
        env={"NVIDIA_API_KEY": "dummy", "HERMES_LLM_CODE_SNIPPETS": "0"},
        post_fn=fake_post,
    )
    nm.rerank("proj", [{"name": "o/r", "description": "short desc", "text": "SECRET_README_BODY"}])
    assert all("SECRET_README_BODY" not in str(b) for b in bodies)
    cache.close()


def test_owner_diversity_cap_preserved(tmp_path):
    def fake_post(url, json=None, headers=None, timeout=15):
        if "embeddings" in url:
            return _make_resp(200, {"data": [{"index": i, "embedding": [1.0, 0.0]} for i in range(len(json["input"]))]})
        return _make_resp(200, {"rankings": [{"index": i, "logit": float(10 - i)} for i in range(len(json["passages"]))]})

    cache = HttpCache(tmp_path / "cache.db")
    nm = NvidiaMatchmaker(cache=cache, env={"NVIDIA_API_KEY": "dummy"}, post_fn=fake_post)
    cands = [{"name": f"sameowner/r{i}", "text": f"x{i}", "url": f"https://github.com/sameowner/r{i}"} for i in range(4)]
    out, _ = nm.rerank("q", cands)
    assert len(out) == 2
    cache.close()
