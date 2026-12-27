#!/usr/bin/env bash
# Container entry point: start the API (with its worker), load the sample documents once, then serve the UI on $PORT.
set -euo pipefail
cd /home/user/app

# A fresh random key per container start. Only the Next.js server (same container) knows it.
export DOCINT__Security__ApiKeys="$(python -c 'import secrets; print(secrets.token_urlsafe(32))')"

(cd backend && exec python -m uvicorn app.main:app --host 127.0.0.1 --port 8000 --workers 1) &

for i in $(seq 1 180); do
  curl -sf http://127.0.0.1:8000/api/health >/dev/null && break
  sleep 1
done
echo "API is up"

# Demo data: upload the labeled sample files in the background, one at a time (the worker processes them).
(
  for f in samples/data/*; do
    curl -s -o /dev/null -H "X-API-Key: ${DOCINT__Security__ApiKeys}" -F "files=@${f}" \
      http://127.0.0.1:8000/api/documents || true
  done
  echo "sample documents uploaded"
) &

cd frontend
export DOCINT_API_URL=http://127.0.0.1:8000 DOCINT_API_KEY="${DOCINT__Security__ApiKeys}" HOSTNAME=0.0.0.0
exec node server.js
