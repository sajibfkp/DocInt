"""Configuration: config/appsettings.json, overridden by DOCINT__Section__Key env vars.

Lookup order for the file: $DOCINT_CONFIG, then <repo>/config/appsettings.json,
then <repo>/config/appsettings.example.json (so a fresh clone runs out of the box).
"""
from __future__ import annotations

import json
import os
from dataclasses import dataclass, field
from functools import lru_cache
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
BACKEND_ROOT = REPO_ROOT / "backend"


def _coerce(value: str, current):
    if isinstance(current, bool):
        return value.strip().lower() in ("1", "true", "yes", "on")
    if isinstance(current, int):
        return int(value)
    if isinstance(current, float):
        return float(value)
    if isinstance(current, list):
        try:
            parsed = json.loads(value)
            return parsed if isinstance(parsed, list) else [parsed]
        except json.JSONDecodeError:
            return [v.strip() for v in value.split(",") if v.strip()]
    return value


def _strip_comments(d):
    if isinstance(d, dict):
        return {k: _strip_comments(v) for k, v in d.items() if not k.startswith("_")}
    return d


def load_raw(path: str | os.PathLike | None = None) -> dict:
    candidates = []
    if path:
        candidates.append(Path(path))
    if os.environ.get("DOCINT_CONFIG"):
        candidates.append(Path(os.environ["DOCINT_CONFIG"]))
    candidates += [REPO_ROOT / "config" / "appsettings.json", REPO_ROOT / "config" / "appsettings.example.json"]
    raw: dict = {}
    for c in candidates:
        if c.is_file():
            raw = _strip_comments(json.loads(c.read_text(encoding="utf-8")))
            raw["_source"] = str(c)
            break
    # env overrides: DOCINT__Llm__ApiKey=...
    for key, value in os.environ.items():
        if not key.startswith("DOCINT__"):
            continue
        parts = key.split("__")[1:]
        if len(parts) != 2:
            continue
        section, name = parts
        sec = next((s for s in raw if s.lower() == section.lower()), section)
        raw.setdefault(sec, {})
        existing = next((k for k in raw[sec] if k.lower() == name.lower()), name)
        raw[sec][existing] = _coerce(value, raw[sec].get(existing, ""))
    return raw


@dataclass
class LlmSettings:
    Provider: str = "openai"
    ApiKey: str = ""
    Model: str = "gpt-4o-mini"
    BaseUrl: str = ""
    EmbeddingModel: str = "text-embedding-3-small"
    TimeoutSeconds: float = 60
    MaxParallel: int = 4
    CircuitBreakSeconds: float = 120


@dataclass
class OllamaSettings:
    Enabled: bool = True
    BaseUrl: str = "http://localhost:11434"
    Model: str = "llama3.2:3b"
    EmbeddingModel: str = "nomic-embed-text"
    TimeoutSeconds: float = 240
    MaxParallel: int = 1


@dataclass
class ExtractionSettings:
    DateOrder: str = "MDY"
    MaxCharsPerCall: int = 14000
    LowConfidenceThreshold: float = 0.7


@dataclass
class SecuritySettings:
    ApiKeys: list = field(default_factory=lambda: ["dev-key-change-me"])
    MaxUploadMb: int = 100
    MaxFilesPerUpload: int = 50
    AllowedOrigins: list = field(default_factory=lambda: ["http://localhost:3000"])


@dataclass
class DatabaseSettings:
    UseEmbedded: bool = True
    Url: str = "postgresql://docint:docint@localhost:5432/docint"
    PoolMin: int = 1
    PoolMax: int = 10


@dataclass
class StorageSettings:
    Root: str = "../storage"


@dataclass
class WorkerSettings:
    InProcess: bool = True
    Concurrency: int = 2
    PollSeconds: float = 1.0
    MaxAttempts: int = 3
    StaleLockMinutes: int = 30
    OcrDpi: int = 220


@dataclass
class Settings:
    Database: DatabaseSettings = field(default_factory=DatabaseSettings)
    Llm: LlmSettings = field(default_factory=LlmSettings)
    Ollama: OllamaSettings = field(default_factory=OllamaSettings)
    Extraction: ExtractionSettings = field(default_factory=ExtractionSettings)
    Security: SecuritySettings = field(default_factory=SecuritySettings)
    Storage: StorageSettings = field(default_factory=StorageSettings)
    Worker: WorkerSettings = field(default_factory=WorkerSettings)
    source: str = ""

    @property
    def storage_root(self) -> Path:
        p = Path(self.Storage.Root)
        if not p.is_absolute():
            p = (BACKEND_ROOT / p).resolve()
        p.mkdir(parents=True, exist_ok=True)
        return p

    @property
    def cloud_llm_configured(self) -> bool:
        return self.Llm.Provider.lower() in ("openai", "anthropic") and bool(self.Llm.ApiKey.strip())


def build_settings(raw: dict) -> Settings:
    s = Settings(source=raw.get("_source", ""))
    for section_name in ("Database", "Llm", "Ollama", "Extraction", "Security", "Storage", "Worker"):
        section = getattr(s, section_name)
        values = next((v for k, v in raw.items() if k.lower() == section_name.lower()), {}) or {}
        for k, v in values.items():
            attr = next((a for a in vars(section) if a.lower() == k.lower()), None)
            if attr is None:
                continue
            cur = getattr(section, attr)
            if isinstance(v, str) and not isinstance(cur, str):
                v = _coerce(v, cur)
            setattr(section, attr, v)
    return s


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    return build_settings(load_raw())
