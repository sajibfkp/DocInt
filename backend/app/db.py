"""Connection pool + schema bootstrap. Plain SQL via psycopg 3 (no ORM)."""
from __future__ import annotations

import logging
import threading
import time
from contextlib import contextmanager
from pathlib import Path

import psycopg
from psycopg.rows import dict_row
from psycopg_pool import ConnectionPool

from .config import REPO_ROOT, Settings, get_settings

log = logging.getLogger("docint.db")

SCHEMA_FILE = REPO_ROOT / "database" / "schema.sql"

_pool: ConnectionPool | None = None
_pool_lock = threading.Lock()
_db_url: str | None = None


def embedded_url(settings: Settings) -> str:
    """Start (or attach to) the embedded PostgreSQL+pgvector server and return a URL for db 'docint'."""
    import pgserver  # optional dependency, only needed for UseEmbedded

    data_dir = settings.storage_root / "pgdata"
    # pgserver waits only 10 s for pg_ctl; after an unclean stop PostgreSQL runs crash recovery first and keeps
    # starting in the background, so retry instead of failing the API start.
    last: Exception | None = None
    for attempt in range(12):
        try:
            srv = pgserver.get_server(str(data_dir), cleanup_mode=None)
            srv.get_uri()  # raises if the instance never finished starting
            break
        except Exception as exc:  # TimeoutExpired / CalledProcessError while recovering
            last = exc
            # pgserver caches the instance before startup completes; drop it so the next attempt starts fresh
            pgserver.PostgresServer._instances.pop(data_dir.expanduser().resolve(), None)
            log.warning("embedded PostgreSQL not ready (attempt %s): %s", attempt + 1, type(exc).__name__)
            time.sleep(5)
    else:
        raise RuntimeError(f"embedded PostgreSQL did not start: {last}")
    exists = srv.psql("SELECT 1 FROM pg_database WHERE datname='docint';")
    if "1 row" not in exists:
        srv.psql("CREATE DATABASE docint;")
    return with_database(srv.get_uri(), "docint")


def with_database(uri: str, dbname: str) -> str:
    """Swap the database name in a PostgreSQL URI. On Linux pgserver returns a unix socket in the query string
    (postgresql://postgres:@/postgres?host=/path/to/pgdata), so only the URL path may change."""
    from urllib.parse import urlsplit, urlunsplit

    parts = urlsplit(uri)
    return urlunsplit(parts._replace(path="/" + dbname))


def resolve_url(settings: Settings | None = None) -> str:
    global _db_url
    if _db_url:
        return _db_url
    settings = settings or get_settings()
    _db_url = embedded_url(settings) if settings.Database.UseEmbedded else settings.Database.Url
    return _db_url


def _configure(conn: psycopg.Connection) -> None:
    try:
        from pgvector.psycopg import register_vector

        register_vector(conn)
    except Exception as exc:  # extension missing until init-db ran
        log.debug("pgvector not registered yet: %s", exc)
    conn.commit()


def apply_schema(url: str | None = None) -> None:
    url = url or resolve_url()
    sql = Path(SCHEMA_FILE).read_text(encoding="utf-8")
    with psycopg.connect(url, autocommit=True) as conn:
        conn.execute(sql)
    log.info("schema applied from %s", SCHEMA_FILE)


def get_pool() -> ConnectionPool:
    global _pool
    if _pool is None:
        with _pool_lock:
            if _pool is None:
                s = get_settings()
                url = resolve_url(s)
                apply_schema(url)
                _pool = ConnectionPool(
                    url,
                    min_size=s.Database.PoolMin,
                    max_size=s.Database.PoolMax,
                    kwargs={"row_factory": dict_row},
                    configure=_configure,
                    open=True,
                )
    return _pool


@contextmanager
def connection():
    with get_pool().connection() as conn:
        yield conn


def close_pool() -> None:
    global _pool
    if _pool is not None:
        _pool.close()
    _pool = None


def reset_for_tests(url: str) -> None:
    """Point the module at a specific database (tests)."""
    global _db_url
    close_pool()
    _db_url = url
