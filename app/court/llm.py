"""Model layer: local-first (Ollama), optional Gemini, and no-LLM rules mode.

Every call asks for JSON that must validate against a Pydantic schema. Invalid output
is retried once with the validation error fed back; if it still fails, the caller
falls back to deterministic rules instead of storing garbage.
"""
from __future__ import annotations

import json
import os
import time
from dataclasses import dataclass, field
from typing import Any, Callable, Dict, List, Optional, Type, TypeVar

import requests
from pydantic import BaseModel, ValidationError

T = TypeVar("T", bound=BaseModel)


@dataclass
class CallStats:
    calls: int = 0
    failures: int = 0
    retries: int = 0
    latency_ms: float = 0.0
    prompt_chars: int = 0
    log: List[Dict[str, Any]] = field(default_factory=list)

    def record(self, role: str, ok: bool, ms: float, chars: int) -> None:
        self.calls += 1
        self.failures += 0 if ok else 1
        self.latency_ms += ms
        self.prompt_chars += chars
        self.log.append({"role": role, "ok": ok, "ms": round(ms, 1), "chars": chars})


class LLM:
    """Base class. Subclasses implement `_complete(system, user, schema) -> str`."""

    name = "none"

    def __init__(self) -> None:
        self.stats = CallStats()

    def available(self) -> bool:
        return False

    def _complete(self, system: str, user: str, schema: Dict[str, Any]) -> str:  # pragma: no cover
        raise NotImplementedError

    def structured(self, role: str, system: str, user: str, model: Type[T]) -> Optional[T]:
        schema = model.model_json_schema()
        prompt = user
        for attempt in range(2):
            t0 = time.perf_counter()
            try:
                raw = self._complete(system, prompt, schema)
                parsed = model.model_validate(json.loads(_strip_fences(raw)))
                self.stats.record(role, True, (time.perf_counter() - t0) * 1000, len(system) + len(prompt))
                return parsed
            except (ValidationError, json.JSONDecodeError, ValueError) as e:
                self.stats.record(role, False, (time.perf_counter() - t0) * 1000, len(system) + len(prompt))
                if attempt == 0:
                    self.stats.retries += 1
                    prompt = f"{user}\n\nYour previous answer was invalid: {str(e)[:400]}\nReturn ONLY valid JSON for the schema."
            except requests.RequestException:
                self.stats.record(role, False, (time.perf_counter() - t0) * 1000, len(system) + len(prompt))
                return None
        return None


class NoLLM(LLM):
    """Rules mode: every agent uses its deterministic fallback."""

    name = "rules"


class OllamaLLM(LLM):
    name = "ollama"

    def __init__(self, model: Optional[str] = None, host: Optional[str] = None, timeout: float = 120.0) -> None:
        super().__init__()
        self.model = model or os.getenv("HERMES_COURT_MODEL", "qwen2.5:3b")
        self.host = (host or os.getenv("OLLAMA_HOST", "http://127.0.0.1:11434")).rstrip("/")
        self.timeout = timeout
        self.name = f"ollama:{self.model}"

    def available(self) -> bool:
        try:
            tags = requests.get(f"{self.host}/api/tags", timeout=2).json()
            return any(m.get("name", "").startswith(self.model.split(":")[0]) for m in tags.get("models", []))
        except Exception:
            return False

    def _complete(self, system: str, user: str, schema: Dict[str, Any]) -> str:
        r = requests.post(
            f"{self.host}/api/chat",
            json={
                "model": self.model,
                "stream": False,
                "format": schema,  # Ollama structured outputs: constrain decoding to the schema
                "options": {"temperature": 0},
                "messages": [{"role": "system", "content": system}, {"role": "user", "content": user}],
            },
            timeout=self.timeout,
        )
        r.raise_for_status()
        return r.json()["message"]["content"]


class GeminiLLM(LLM):
    name = "gemini"

    def __init__(self, model: Optional[str] = None, api_key: Optional[str] = None, timeout: float = 60.0) -> None:
        super().__init__()
        self.model = model or os.getenv("HERMES_COURT_GEMINI_MODEL", "gemini-2.5-flash-lite")
        self.api_key = api_key or os.getenv("GEMINI_API_KEY", "")
        self.timeout = timeout
        self.name = f"gemini:{self.model}"

    def available(self) -> bool:
        return bool(self.api_key)

    def _complete(self, system: str, user: str, schema: Dict[str, Any]) -> str:
        url = f"https://generativelanguage.googleapis.com/v1beta/models/{self.model}:generateContent"
        r = requests.post(
            url,
            params={"key": self.api_key},
            json={
                "systemInstruction": {"parts": [{"text": system}]},
                "contents": [{"role": "user", "parts": [{"text": user}]}],
                "generationConfig": {"temperature": 0, "responseMimeType": "application/json"},
            },
            timeout=self.timeout,
        )
        r.raise_for_status()
        return r.json()["candidates"][0]["content"]["parts"][0]["text"]


class ScriptedLLM(LLM):
    """Deterministic test double: answers come from a function of (role, user)."""

    name = "scripted"

    def __init__(self, responder: Callable[[str, str], Dict[str, Any]]) -> None:
        super().__init__()
        self.responder = responder
        self._role = ""

    def available(self) -> bool:
        return True

    def structured(self, role: str, system: str, user: str, model: Type[T]) -> Optional[T]:
        self._role = role
        return super().structured(role, system, user, model)

    def _complete(self, system: str, user: str, schema: Dict[str, Any]) -> str:
        return json.dumps(self.responder(self._role, user))


def pick_llm(preference: Optional[str] = None) -> LLM:
    """`rules`, `ollama`, `gemini`, or auto (Ollama if running, else Gemini if keyed, else rules)."""
    pref = (preference or os.getenv("HERMES_COURT_LLM", "auto")).lower()
    if pref == "rules":
        return NoLLM()
    if pref in ("ollama", "auto"):
        o = OllamaLLM()
        if o.available():
            return o
        if pref == "ollama":
            return NoLLM()
    if pref in ("gemini", "auto"):
        g = GeminiLLM()
        if g.available():
            return g
    return NoLLM()


def _strip_fences(s: str) -> str:
    s = s.strip()
    if s.startswith("```"):
        s = s.split("\n", 1)[1] if "\n" in s else s
        s = s.rsplit("```", 1)[0]
    return s.strip()
