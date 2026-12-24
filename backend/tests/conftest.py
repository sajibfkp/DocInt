"""Test fixtures: a private embedded PostgreSQL+pgvector, isolated storage, fake LLM providers."""
from __future__ import annotations

import hashlib
import json
import math
import os
import sys
import tempfile
from pathlib import Path

import pytest

BACKEND = Path(__file__).resolve().parents[1]
REPO = BACKEND.parent
SAMPLES = REPO / "samples"
sys.path.insert(0, str(BACKEND))
sys.path.insert(0, str(SAMPLES))

TEST_KEY = "test-key-123"
_TMP = Path(tempfile.mkdtemp(prefix="docint-test-"))
_CFG = _TMP / "appsettings.test.json"
_CFG.write_text(json.dumps({
    "Database": {"UseEmbedded": False, "Url": "postgresql://placeholder/x"},
    "Llm": {"Provider": "none", "ApiKey": "", "CircuitBreakSeconds": 30, "MaxParallel": 2},
    "Ollama": {"Enabled": False},
    "Security": {"ApiKeys": [TEST_KEY], "MaxUploadMb": 5, "MaxFilesPerUpload": 50},
    "Storage": {"Root": str(_TMP / "storage")},
    "Worker": {"InProcess": False, "MaxAttempts": 2},
}), encoding="utf-8")
os.environ["DOCINT_CONFIG"] = str(_CFG)
os.environ["DOCINT_NO_WORKER"] = "1"

from app.llm.providers import EMBED_DIM, LlmError, Provider  # noqa: E402


class FakeLlm(Provider):
    """Returns a fixed JSON answer (or a callable's answer)."""

    def __init__(self, name="fake-cloud", answer=None, model="fake-1"):
        super().__init__(timeout=1)
        self.name, self.model, self.answer, self.calls = name, model, answer, 0

    def complete_json(self, system, user):
        self.calls += 1
        a = self.answer(user) if callable(self.answer) else self.answer
        return a if isinstance(a, str) else json.dumps(a)


class FailingLlm(Provider):
    def __init__(self, name="dead-cloud"):
        super().__init__(timeout=1)
        self.name, self.model, self.calls = name, "x", 0

    def complete_json(self, system, user):
        self.calls += 1
        raise LlmError(f"{self.name}: timeout after 1s")

    def embed(self, texts):
        raise LlmError(f"{self.name}: down")


class HashEmbedder(Provider):
    """Deterministic bag-of-words embedding: similar texts -> similar vectors (for semantic search tests)."""
    name, model, embedding_model = "fake-embed", "", "hash-768"

    def __init__(self):
        super().__init__(timeout=1)

    def embed(self, texts):
        out = []
        for t in texts:
            v = [0.0] * EMBED_DIM
            for w in t.lower().split():
                v[int(hashlib.md5(w.encode()).hexdigest(), 16) % EMBED_DIM] += 1.0
            n = math.sqrt(sum(x * x for x in v)) or 1.0
            out.append([x / n for x in v])
        return out


@pytest.fixture(scope="session")
def samples():
    labels = SAMPLES / "labels.json"
    if not labels.exists():
        import generate_samples

        generate_samples.generate()
    return json.loads(labels.read_text(encoding="utf-8"))


@pytest.fixture(scope="session")
def data_dir(samples):
    return SAMPLES / "data"


@pytest.fixture(scope="session")
def pg_url():
    import pgserver

    srv = pgserver.get_server(str(_TMP / "pgdata"), cleanup_mode="stop")
    srv.psql("CREATE DATABASE docint_test;")
    url = srv.get_uri().rsplit("/", 1)[0] + "/docint_test"
    yield url


@pytest.fixture(scope="session")
def app_env(pg_url):
    from app import db
    from app.config import get_settings
    from app.llm.router import LlmRouter, set_router

    get_settings.cache_clear()
    db.reset_for_tests(pg_url)
    db.get_pool()
    router = LlmRouter(get_settings(), providers=[], embedders=[HashEmbedder()])
    set_router(router)
    yield router
    db.close_pool()


@pytest.fixture()
def client(app_env):
    from fastapi.testclient import TestClient

    from app.main import app

    with TestClient(app) as c:
        c.headers.update({"X-API-Key": TEST_KEY})
        yield c


@pytest.fixture()
def clean_db(app_env):
    from app.db import connection

    with connection() as conn:
        conn.execute("TRUNCATE document, cross_check_run RESTART IDENTITY CASCADE")
    yield
