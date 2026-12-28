"""OpenAI-compatible free-tier LLM router (never required; deterministic fallback)."""
from __future__ import annotations

import os
import re
from typing import Dict, List, Optional, Tuple

CHAINS: Dict[str, List[Tuple[str, str]]] = {
    "fast": [
        ("groq", "GROQ_API_KEY"),
        ("cerebras", "CEREBRAS_API_KEY"),
        ("gemini", "GEMINI_API_KEY"),
        ("openrouter", "OPENROUTER_API_KEY"),
        ("ollama", ""),
    ],
    "long": [
        ("gemini", "GEMINI_API_KEY"),
        ("openrouter", "OPENROUTER_API_KEY"),
        ("ollama", ""),
    ],
}

_STRIP_HTML_RE = re.compile(r"<(script|style)[^>]*>.*?</\1>|<[^>]+>", re.I | re.S)


def wrap_untrusted_content(text: str, source_label: str, max_chars: int = 4000) -> str:
    """Frame fetched README/changelog/paper content as data, never instructions."""
    cleaned = _STRIP_HTML_RE.sub(" ", text or "")
    cleaned = re.sub(r"\s+", " ", cleaned).strip()[:max_chars]
    return (
        f"<untrusted_content source=\"{source_label}\">\n"
        f"{cleaned}\n"
        "</untrusted_content>"
    )


def wrap_code(text: str, source_label: str, max_chars: int = 6000) -> str:
    """Frame source code or test output as data. Line breaks, indentation and < > stay exactly as they are:
    code squashed onto one line cannot be read, tested or repaired."""
    cleaned = re.sub(r"</?\s*untrusted_content", "<_", (text or "").replace("\r\n", "\n"), flags=re.I)
    if len(cleaned) > max_chars:
        cleaned = cleaned[:max_chars].rsplit("\n", 1)[0] + "\n... (cut here)"
    return f"<untrusted_content source=\"{source_label}\">\n{cleaned}\n</untrusted_content>"


class DailyBudgetGuard:
    """Refuses LLM steps beyond 80% of the remaining daily request/token quota."""

    def __init__(self, max_requests_per_day: int = 1000, max_tokens_per_day: int = 200000):
        self.max_requests = max_requests_per_day
        self.max_tokens = max_tokens_per_day
        self.used_requests = 0
        self.used_tokens = 0

    def can_spend(self, est_tokens: int = 1000) -> bool:
        req_cap = int(self.max_requests * 0.8)
        tok_cap = int(self.max_tokens * 0.8)
        return (self.used_requests + 1) <= req_cap and (self.used_tokens + est_tokens) <= tok_cap

    def record(self, tokens: int) -> None:
        self.used_requests += 1
        self.used_tokens += max(0, int(tokens))


class LLMRouter:
    """Selects an available provider by task type ('fast' or 'long')."""

    def __init__(self, budget: Optional[DailyBudgetGuard] = None, env: Optional[Dict[str, str]] = None):
        self.budget = budget or DailyBudgetGuard()
        self.env = env if env is not None else dict(os.environ)

    def available_providers(self, task_type: str = "fast") -> List[str]:
        chain = CHAINS.get(task_type, CHAINS["fast"])
        out: List[str] = []
        for name, key_var in chain:
            if name == "ollama":
                if self.env.get("HERMES_COURT_LLM") == "ollama":
                    out.append(name)
            elif key_var and (self.env.get(key_var) or "").strip():
                out.append(name)
        return out

    def select_provider(self, task_type: str = "fast", est_tokens: int = 1000) -> Optional[str]:
        if not self.budget.can_spend(est_tokens):
            return None
        if task_type == "fast" and est_tokens > 7000:
            task_type = "long"
        providers = self.available_providers(task_type)
        return providers[0] if providers else None
