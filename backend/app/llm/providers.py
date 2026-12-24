"""LLM providers: OpenAI, Anthropic, Ollama. All speak plain HTTP via httpx.

Each provider exposes:
    complete_json(system, user) -> str      (raw model text, expected to be a JSON object)
    embed(texts) -> list[list[float]]       (768-dim vectors) — may raise NotSupported
"""
from __future__ import annotations

import time

import httpx

EMBED_DIM = 768


class LlmError(Exception):
    """Provider failed (network, timeout, HTTP error, bad payload)."""


class NotSupported(LlmError):
    pass


class Provider:
    name = "base"
    model = ""
    embedding_model = ""

    def __init__(self, timeout: float):
        self.timeout = timeout
        self.disabled_until = 0.0
        self.last_error: str | None = None

    # circuit breaker ---------------------------------------------------
    def available(self) -> bool:
        return time.time() >= self.disabled_until

    def trip(self, seconds: float, err: str) -> None:
        self.disabled_until = time.time() + seconds
        self.last_error = err

    def reset(self) -> None:
        self.disabled_until = 0.0
        self.last_error = None

    def complete_json(self, system: str, user: str) -> str:  # pragma: no cover - interface
        raise NotImplementedError

    def embed(self, texts: list[str]) -> list[list[float]]:
        raise NotSupported(f"{self.name} has no embedding endpoint")

    def _post(self, url: str, headers: dict, body: dict) -> dict:
        try:
            r = httpx.post(url, headers=headers, json=body, timeout=self.timeout)
        except httpx.TimeoutException as exc:
            raise LlmError(f"{self.name}: timeout after {self.timeout}s") from exc
        except httpx.HTTPError as exc:
            raise LlmError(f"{self.name}: connection error: {exc}") from exc
        if r.status_code >= 400:
            # never echo request headers (API key) into errors
            raise LlmError(f"{self.name}: HTTP {r.status_code}: {r.text[:300]}")
        try:
            return r.json()
        except ValueError as exc:
            raise LlmError(f"{self.name}: non-JSON response") from exc


class OpenAIProvider(Provider):
    name = "openai"

    def __init__(self, api_key: str, model: str, embedding_model: str, base_url: str, timeout: float):
        super().__init__(timeout)
        self.api_key = api_key
        self.model = model
        self.embedding_model = embedding_model
        self.base_url = (base_url or "https://api.openai.com").rstrip("/")

    @property
    def _headers(self):
        return {"Authorization": f"Bearer {self.api_key}", "Content-Type": "application/json"}

    def complete_json(self, system: str, user: str) -> str:
        data = self._post(
            f"{self.base_url}/v1/chat/completions",
            self._headers,
            {
                "model": self.model,
                "temperature": 0,
                "response_format": {"type": "json_object"},
                "messages": [{"role": "system", "content": system}, {"role": "user", "content": user}],
            },
        )
        try:
            return data["choices"][0]["message"]["content"]
        except (KeyError, IndexError, TypeError) as exc:
            raise LlmError("openai: unexpected response shape") from exc

    def embed(self, texts: list[str]) -> list[list[float]]:
        data = self._post(
            f"{self.base_url}/v1/embeddings",
            self._headers,
            {"model": self.embedding_model, "input": texts, "dimensions": EMBED_DIM},
        )
        try:
            vecs = [d["embedding"] for d in sorted(data["data"], key=lambda d: d["index"])]
        except (KeyError, TypeError) as exc:
            raise LlmError("openai: unexpected embeddings response") from exc
        return vecs


class AnthropicProvider(Provider):
    name = "anthropic"

    def __init__(self, api_key: str, model: str, base_url: str, timeout: float):
        super().__init__(timeout)
        self.api_key = api_key
        self.model = model
        self.base_url = (base_url or "https://api.anthropic.com").rstrip("/")

    def complete_json(self, system: str, user: str) -> str:
        data = self._post(
            f"{self.base_url}/v1/messages",
            {"x-api-key": self.api_key, "anthropic-version": "2023-06-01", "content-type": "application/json"},
            {
                "model": self.model,
                "max_tokens": 4096,
                "temperature": 0,
                "system": system,
                "messages": [{"role": "user", "content": user}],
            },
        )
        try:
            return "".join(b.get("text", "") for b in data["content"] if b.get("type") == "text")
        except (KeyError, TypeError) as exc:
            raise LlmError("anthropic: unexpected response shape") from exc


class OllamaProvider(Provider):
    name = "ollama"

    def __init__(self, base_url: str, model: str, embedding_model: str, timeout: float):
        super().__init__(timeout)
        self.base_url = base_url.rstrip("/")
        self.model = model
        self.embedding_model = embedding_model

    def complete_json(self, system: str, user: str) -> str:
        data = self._post(
            f"{self.base_url}/api/chat",
            {"Content-Type": "application/json"},
            {
                "model": self.model,
                "stream": False,
                "format": "json",
                "options": {"temperature": 0, "num_ctx": 8192},
                "messages": [{"role": "system", "content": system}, {"role": "user", "content": user}],
            },
        )
        try:
            return data["message"]["content"]
        except (KeyError, TypeError) as exc:
            raise LlmError("ollama: unexpected response shape") from exc

    def embed(self, texts: list[str]) -> list[list[float]]:
        data = self._post(
            f"{self.base_url}/api/embed",
            {"Content-Type": "application/json"},
            {"model": self.embedding_model, "input": texts},
        )
        vecs = data.get("embeddings")
        if not vecs or len(vecs) != len(texts):
            raise LlmError("ollama: unexpected embeddings response")
        if len(vecs[0]) != EMBED_DIM:
            raise LlmError(f"ollama: embedding model returns {len(vecs[0])} dims, schema expects {EMBED_DIM}")
        return vecs

    def ping(self) -> bool:
        try:
            r = httpx.get(f"{self.base_url}/api/tags", timeout=3)
            return r.status_code == 200
        except httpx.HTTPError:
            return False
