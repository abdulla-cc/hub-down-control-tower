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
    """Google Gemini through the google-genai SDK's Interactions API (JSON schema output).

    Never lets the app hang (measured: under rate limiting the SDK kept retrying inside one
    call and ignored its own timeout):
    - each attempt runs in a daemon thread with a hard deadline (``timeout_s``); a call that
      has not answered by then counts as failed, and the thread cannot block shutdown
    - the SDK's own retries are switched off; ours are ``attempts`` with a short back-off
    - after a timeout or a rate-limit error the model "cools down" for ``cooldown_s``:
      ``available`` is False, so every caller falls back to rules / templates at once
    """
    provider = "gemini"

    def __init__(self, model: str, api_key: str, cache: JsonCache | None = None, timeout_s: float = 10.0,
                 attempts: int = 2, backoff_s: float = 1.0, cooldown_s: float = 60.0):
        self.model = model
        self.cache = cache or JsonCache(None)
        self.timeout_s, self.attempts, self.backoff_s, self.cooldown_s = timeout_s, attempts, backoff_s, cooldown_s
        self._down_until = 0.0
        self.last_error: str | None = None
        self._client = None
        if api_key:
            from google import genai  # imported here so the app runs without the SDK when LLM_PROVIDER=off
            from google.genai import types

            self._client = genai.Client(api_key=api_key, http_options=types.HttpOptions(
                timeout=int(timeout_s * 1000), retry_options=types.HttpRetryOptions(attempts=1)))

    @property
    def available(self) -> bool:
        return time.monotonic() >= self._down_until

    def _send(self, system: str, data: dict[str, Any], schema: dict[str, Any]) -> str:
        """One raw request; returns the model's text. Replaced by fakes in tests."""
        interaction = self._client.interactions.create(
            model=self.model,
            system_instruction=system,
            input=json.dumps(data, ensure_ascii=False),  # untrusted text travels as quoted JSON data
            response_format={"type": "text", "mime_type": "application/json", "schema": schema},
            store=False,
            timeout=self.timeout_s,
        )
        return interaction.output_text or ""

    def _with_deadline(self, system, data, schema) -> str:
        box: dict[str, Any] = {}
        done = threading.Event()

        def run():
            try:
                box["text"] = self._send(system, data, schema)
            except Exception as e:  # handed to the caller below
                box["error"] = e
            finally:
                done.set()

        threading.Thread(target=run, daemon=True, name="gemini-call").start()
        if not done.wait(self.timeout_s):
            raise TimeoutError(f"no answer within {self.timeout_s:g} s")
        if "error" in box:
            raise box["error"]
        return box["text"]

    def _cool_down(self, why: str) -> None:
        self._down_until = time.monotonic() + self.cooldown_s
        self.last_error = why

    def json(self, task: str, system: str, data: dict[str, Any], schema: dict[str, Any]) -> dict[str, Any]:
        k = JsonCache.key(self.provider, self.model, task, system, data, schema)
        hit = self.cache.get(k)
        if hit is not None:
            return hit
        if not self.available:
            raise LLMError(f"LLM cooling down after: {self.last_error}")
        result: Any = None
        last = "no attempt made"
        for attempt in range(self.attempts):
            try:
                result = json.loads(self._with_deadline(system, data, schema))
                break
            except Exception as e:  # timeout, quota, network, safety block, bad JSON
                last = f"{type(e).__name__}: {e}"
                if isinstance(e, TimeoutError) or "429" in last or "RESOURCE_EXHAUSTED" in last.upper():
                    self._cool_down(last[:200])
                    break  # waiting again would only make the user wait longer
                if attempt + 1 < self.attempts:
                    time.sleep(self.backoff_s * (2 ** attempt))
        if result is None:
            raise LLMError(last)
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
