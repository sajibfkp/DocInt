# One container for a public demo (Render, Hugging Face Spaces, any Docker host):
# Next.js UI on $PORT (public) -> FastAPI on 127.0.0.1:8000 -> embedded PostgreSQL + pgvector (pgserver).
# Rule-based extraction only (no Ollama, no cloud key). Data is lost when the container restarts.
# Tuned to fit in 512 MB RAM: standalone Next.js server, one worker.

FROM node:22-slim AS web
WORKDIR /web
COPY frontend/package.json frontend/package-lock.json ./
RUN npm ci
COPY frontend/ ./
# Origins allowed to show the UI in an iframe (Hugging Face needs "https://huggingface.co"); empty = none.
ARG FRAME_ANCESTORS=""
ENV DOCINT_FRAME_ANCESTORS=${FRAME_ANCESTORS} DOCINT_STANDALONE=1 NEXT_TELEMETRY_DISABLED=1
RUN npm run build && mkdir -p public \
 && cp -r .next/static .next/standalone/.next/static && cp -r public .next/standalone/public

FROM python:3.12-slim
RUN apt-get update \
 && apt-get install -y --no-install-recommends libgl1 libglib2.0-0 libgomp1 curl \
 && rm -rf /var/lib/apt/lists/*
COPY --from=web /usr/local/bin/node /usr/local/bin/node
RUN useradd -m -u 1000 user
WORKDIR /home/user/app
COPY backend/requirements.txt backend/requirements.txt
RUN pip install --no-cache-dir -r backend/requirements.txt
COPY --chown=user backend/app backend/app
COPY --chown=user config/appsettings.example.json config/appsettings.example.json
COPY --chown=user database/ database/
COPY --chown=user samples/data/ samples/data/
COPY --chown=user deploy/start.sh deploy/start.sh
COPY --from=web --chown=user /web/.next/standalone frontend/
# WORKDIR was created by root: give the app user its folder (storage/ holds uploads and the database).
RUN mkdir -p storage && chown -R user:user /home/user/app
USER user
ENV HOME=/home/user PYTHONUNBUFFERED=1 NODE_ENV=production PORT=7860 \
    MALLOC_ARENA_MAX=2 NODE_OPTIONS=--max-old-space-size=128 \
    DOCINT__Ollama__Enabled=false \
    DOCINT__Storage__Root=/home/user/app/storage \
    DOCINT__Worker__Concurrency=1 \
    DOCINT__Worker__OcrDpi=150 \
    OMP_NUM_THREADS=1 \
    DOCINT__Llm__MaxParallel=1 \
    DOCINT__Database__PoolMax=4 \
    DOCINT__Security__MaxUploadMb=20 \
    DOCINT__Security__MaxFilesPerUpload=20
EXPOSE 7860
CMD ["bash", "deploy/start.sh"]
