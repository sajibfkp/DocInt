"""Provider chain with fallback.

  cloud (OpenAI / Anthropic, only when an ApiKey is configured)
    -> local Ollama
      -> caller falls back to the rule-based extractor

A provider that errors or times out is "tripped" for CircuitBreakSeconds so a
1000-page batch doesn't wait for a dead endpoint on every segment.
"""
from __future__ import annotations

import logging
import threading
from dataclasses import dataclass

from ..config import Settings, get_settings
from .providers import AnthropicProvider, LlmError, NotSupported, OllamaProvider, OpenAIProvider, Provider

log = logging.getLogger("docint.llm")


@dataclass
class LlmResult:
    text: str
    provider: str
    model: str
    errors: list[str]


@dataclass
class EmbedResult:
    vectors: list[list[float]]
    model: str  # "<provider>:<model>", stored with the vector


class LlmRouter:
    def __init__(self, settings: Settings, providers: list[Provider] | None = None,
                 embedders: list[Provider] | None = None):
        self.settings = settings
        self.break_seconds = settings.Llm.CircuitBreakSeconds
        if providers is None:
            providers = []
            if settings.cloud_llm_configured:
                if settings.Llm.Provider.lower() == "openai":
                    providers.append(OpenAIProvider(settings.Llm.ApiKey, settings.Llm.Model, settings.Llm.EmbeddingModel,
                                                    settings.Llm.BaseUrl, settings.Llm.TimeoutSeconds))
                else:
                    providers.append(AnthropicProvider(settings.Llm.ApiKey, settings.Llm.Model,
                                                       settings.Llm.BaseUrl, settings.Llm.TimeoutSeconds))
            if settings.Ollama.Enabled:
                providers.append(OllamaProvider(settings.Ollama.BaseUrl, settings.Ollama.Model,
                                                settings.Ollama.EmbeddingModel, settings.Ollama.TimeoutSeconds))
        self.providers = providers
        # embeddings: providers that have an embeddings endpoint (Anthropic has none)
        self.embedders = embedders if embedders is not None else [
            p for p in providers if not isinstance(p, AnthropicProvider)]
        # per-provider concurrency (Ollama on a laptop: 1 request at a time)
        self._sems = {id(p): threading.Semaphore(
            settings.Ollama.MaxParallel if isinstance(p, OllamaProvider) else settings.Llm.MaxParallel)
            for p in set(self.providers) | set(self.embedders)}

    def chain_description(self) -> list[dict]:
        return [{"provider": p.name, "model": p.model, "available": p.available(), "last_error": p.last_error}
                for p in self.providers]

    def complete_json(self, system: str, user: str) -> LlmResult | None:
        errors: list[str] = []
        for p in self.providers:
            if not p.available():
                errors.append(f"{p.name}: skipped (circuit open: {p.last_error})")
                continue
            try:
                with self._sems[id(p)]:
                    text = p.complete_json(system, user)
                return LlmResult(text=text, provider=p.name, model=p.model, errors=errors)
            except LlmError as exc:
                log.warning("LLM provider %s failed: %s", p.name, exc)
                errors.append(str(exc))
                p.trip(self.break_seconds, str(exc))
        if not errors:
            return None  # no provider configured at all
        log.warning("all LLM providers failed: %s", errors)
        return LlmResult(text="", provider="none", model="", errors=errors)

    def embed(self, texts: list[str], prefer_model: str | None = None) -> EmbedResult | None:
        """Embed with the first working embedder (or the one producing `prefer_model`)."""
        order = list(self.embedders)
        if prefer_model:
            order.sort(key=lambda p: 0 if f"{p.name}:{p.embedding_model}" == prefer_model else 1)
        for p in order:
            if not p.available():
                continue
            try:
                with self._sems[id(p)]:
                    vecs = p.embed(texts)
                return EmbedResult(vectors=vecs, model=f"{p.name}:{p.embedding_model}")
            except NotSupported:
                continue
            except LlmError as exc:
                log.warning("embedding provider %s failed: %s", p.name, exc)
                p.trip(self.break_seconds, str(exc))
        return None

    def embedding_models(self) -> list[str]:
        return [f"{p.name}:{p.embedding_model}" for p in self.embedders]


_router: LlmRouter | None = None
_lock = threading.Lock()


def get_router() -> LlmRouter:
    global _router
    if _router is None:
        with _lock:
            if _router is None:
                _router = LlmRouter(get_settings())
    return _router


def set_router(router: LlmRouter | None) -> None:
    """Tests inject fakes here."""
    global _router
    _router = router
