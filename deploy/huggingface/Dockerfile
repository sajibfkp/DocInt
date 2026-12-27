# One container for the public demo on Hugging Face Spaces (Docker SDK):
# Next.js UI on :7860 (public) -> FastAPI on 127.0.0.1:8000 -> embedded PostgreSQL + pgvector (pgserver).
# Rule-based extraction only (no Ollama, no cloud key). Data is lost when the Space restarts.

FROM node:22-slim AS web
WORKDIR /web
COPY frontend/package.json frontend/package-lock.json ./
RUN npm ci
COPY frontend/ ./
# Hugging Face shows the app inside an iframe on huggingface.co, so allow that origin to frame it.
ENV DOCINT_FRAME_ANCESTORS="https://huggingface.co"
RUN npm run build

FROM python:3.12-slim
RUN apt-get update \
 && apt-get install -y --no-install-recommends libgl1 libglib2.0-0 libgomp1 curl \
 && rm -rf /var/lib/apt/lists/*
COPY --from=web /usr/local/bin/node /usr/local/bin/node
RUN useradd -m -u 1000 user
WORKDIR /home/user/app
COPY backend/requirements.txt backend/requirements.txt
RUN pip install --no-cache-dir -r backend/requirements.txt
COPY --chown=user backend/ backend/
COPY --chown=user config/appsettings.example.json config/appsettings.example.json
COPY --chown=user database/ database/
COPY --chown=user samples/data/ samples/data/
COPY --chown=user deploy/huggingface/start.sh deploy/huggingface/start.sh
COPY --from=web --chown=user /web frontend/
USER user
ENV HOME=/home/user PYTHONUNBUFFERED=1 NODE_ENV=production \
    DOCINT__Ollama__Enabled=false \
    DOCINT__Storage__Root=/home/user/app/storage \
    DOCINT__Security__MaxUploadMb=20 \
    DOCINT__Security__MaxFilesPerUpload=20
EXPOSE 7860
CMD ["bash", "deploy/huggingface/start.sh"]
