"""The one LLM adapter (CLAUDE.md "Backend design: rules + LLM").

Nothing outside this module knows which provider is used. Settings come from the
environment or the repo-root ``.env`` (gitignored; template in backend/.env.example):

    LLM_PROVIDER=gemini | off      (off = rules only; fuzzy items get needs_review)
    LLM_MODEL=gemini-3.5-flash     (Google routes this deprecated ID to gemini-3.6-flash)
    GEMINI_API_KEY=...             (never in code, docs or git)

Production (Group IT policy, business_context.md §4 item 1): point LLM_PROVIDER at a
DHL-hosted or DHL-approved model by adding one class here; callers do not change.

Safety: callers pass email/remark/document text inside ``data`` (sent as quoted JSON),
never inside the system instruction, and every answer is a JSON object that the caller
validates before use. ``store=False`` asks the provider not to keep the interaction.
Answers are cached on disk (outputs/.cache, gitignored), so re-running the pipeline
after every drop-in does not call the model again for emails it has already seen.
"""

from __future__ import annotations

import hashlib
import json
import os
import threading
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Protocol

from backend.rules import REPO_ROOT

ENV_FILE = REPO_ROOT / ".env"
CACHE_FILE = REPO_ROOT / "outputs" / ".cache" / "llm_cache.json"
DEFAULT_MODELS = {"gemini": "gemini-3.5-flash"}


class LLMError(RuntimeError):
    """The model could not be reached or did not return valid JSON."""


class LLM(Protocol):
    provider: str
    model: str
    available: bool

    def json(self, task: str, system: str, data: dict[str, Any], schema: dict[str, Any]) -> dict[str, Any]: ...


# --------------------------------------------------------------------------- settings

def read_env_file(path: Path = ENV_FILE) -> dict[str, str]:
    """Minimal KEY=VALUE reader (no extra dependency). Comments and blank lines skipped."""
    out: dict[str, str] = {}
    if not path.exists():
        return out
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, _, value = line.partition("=")
        out[key.strip()] = value.strip().strip('"').strip("'")
    return out


@dataclass(frozen=True)
class Settings:
    provider: str
    model: str
    api_key: str | None

    @classmethod
    def load(cls, env_file: Path = ENV_FILE) -> Settings:
        env = {**read_env_file(env_file), **os.environ}  # real environment wins over .env
        provider = env.get("LLM_PROVIDER", "off").strip().lower() or "off"
        model = env.get("LLM_MODEL") or DEFAULT_MODELS.get(provider, "")
        key = env.get("GEMINI_API_KEY") or env.get("GOOGLE_API_KEY") if provider == "gemini" else None
        return cls(provider=provider, model=model, api_key=key or None)


# --------------------------------------------------------------------------- cache

class JsonCache:
    def __init__(self, path: Path | None = CACHE_FILE):
        self.path = path
        self._lock = threading.Lock()
        self._data: dict[str, Any] = {}
        if path and path.exists():
            try:
                self._data = json.loads(path.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                self._data = {}

    @staticmethod
    def key(*parts: Any) -> str:
        return hashlib.sha256(json.dumps(parts, sort_keys=True, ensure_ascii=False).encode()).hexdigest()

    def get(self, key: str) -> Any:
        return self._data.get(key)

    def put(self, key: str, value: Any) -> None:
        with self._lock:
            self._data[key] = value
            if self.path:
                self.path.parent.mkdir(parents=True, exist_ok=True)
                self.path.write_text(json.dumps(self._data, ensure_ascii=False, indent=1), encoding="utf-8")


# --------------------------------------------------------------------------- providers

class OffLLM:
    """No model: everything fuzzy stays with rules and is flagged for a human."""
    provider, model, available = "off", "", False

    def json(self, task, system, data, schema):
        raise LLMError("LLM_PROVIDER is off")


class GeminiLLM:
    """Google Gemini through the google-genai SDK's Interactions API (JSON schema output)."""
    provider = "gemini"

    def __init__(self, model: str, api_key: str, cache: JsonCache | None = None, timeout_s: float = 30.0,
                 attempts: int = 3, backoff_s: float = 1.0):
        from google import genai  # imported here so the app runs without the SDK when LLM_PROVIDER=off

        self.model = model
        self.available = True
        self.cache = cache or JsonCache(None)
        self.timeout_s = timeout_s
        self.attempts, self.backoff_s = attempts, backoff_s
        self._client = genai.Client(api_key=api_key)

    def json(self, task: str, system: str, data: dict[str, Any], schema: dict[str, Any]) -> dict[str, Any]:
        k = JsonCache.key(self.provider, self.model, task, system, data, schema)
        hit = self.cache.get(k)
        if hit is not None:
            return hit
        last: Exception | None = None
        for attempt in range(self.attempts):  # transient errors (rate limit, timeout) are common under load
            try:
                interaction = self._client.interactions.create(
                    model=self.model,
                    system_instruction=system,
                    input=json.dumps(data, ensure_ascii=False),  # untrusted text travels as quoted JSON data
                    response_format={"type": "text", "mime_type": "application/json", "schema": schema},
                    store=False,
                    timeout=self.timeout_s,
                )
                result = json.loads(interaction.output_text or "")
                break
            except Exception as e:  # network, quota, safety block, bad JSON: retry, then the caller falls back
                last = e
                if attempt + 1 < self.attempts:
                    time.sleep(self.backoff_s * (2 ** attempt))
        else:
            raise LLMError(f"{type(last).__name__}: {last}") from None
        if not isinstance(result, dict):
            raise LLMError("model did not return a JSON object")
        self.cache.put(k, result)
        return result


def get_llm(settings: Settings | None = None, cache: JsonCache | None = None) -> LLM:
    s = settings or Settings.load()
    if s.provider == "gemini":
        if not s.api_key:
            return OffLLM()  # no key: run on rules, report llm.available = false
        return GeminiLLM(s.model, s.api_key, cache or JsonCache())
    return OffLLM()
