"""Command line helpers.

    python -m app.cli init-db            apply database/schema.sql to the configured database
    python -m app.cli db-url             print the database URL in use (starts the embedded server if enabled)
    python -m app.cli stop-embedded-db   stop the embedded PostgreSQL server
    python -m app.cli extract <file>     run read + extract + validate on one file, print JSON (no DB)
    python -m app.cli drain              process every queued job, then exit
"""
from __future__ import annotations

import json
import sys
from pathlib import Path


def main(argv: list[str]) -> int:
    if not argv:
        print(__doc__)
        return 1
    cmd = argv[0]
    if cmd == "init-db":
        from .db import apply_schema, resolve_url

        apply_schema(resolve_url())
        print("schema applied")
    elif cmd == "db-url":
        from .db import resolve_url

        url = resolve_url()
        print(url.split("@")[0].rsplit(":", 1)[0] + ":***@" + url.split("@")[1] if "@" in url else url)
    elif cmd == "stop-embedded-db":
        import pgserver

        from .config import get_settings

        srv = pgserver.get_server(str(get_settings().storage_root / "pgdata"), cleanup_mode=None)
        srv.cleanup()
        print("stopped")
    elif cmd == "extract":
        from .extraction.extractor import Extractor
        from .processing.detect import sniff
        from .processing.readers import read_pages
        from .validation.rules import validate

        path = Path(argv[1])
        kind, _ = sniff(path.read_bytes()[:8192], path.name, path)
        pages = list(read_pages(path, kind))
        use_llm = "--no-llm" not in argv
        out = []
        for inv in Extractor(use_llm=use_llm).extract_document(pages, kind):
            issues, status = validate(inv)
            d = inv.to_json()
            d["status"] = status
            d["issues"] = [i.__dict__ for i in issues]
            out.append(d)
        print(json.dumps(out, indent=2, default=str))
    elif cmd == "drain":
        from .worker import drain

        print(f"processed {drain()} job(s)")
    else:
        print(__doc__)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
