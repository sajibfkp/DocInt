# Deploying the demo

`deploy/Dockerfile` builds one container with everything: the Next.js UI (public, on `$PORT`), the FastAPI API and
worker (internal, 127.0.0.1:8000), an embedded PostgreSQL + pgvector, and OCR. It uses rule-based extraction only
(no Ollama, no cloud key) and loads 27 of the labeled sample documents at every start (the scans and photos
are skipped because OCR's memory peak does not fit in 512 MB next to everything else; set `SEED_OCR=1` on a
bigger host to include them, and visitors can still upload scans). Uploaded data is lost when the
container restarts, and anyone with the link can see everything in it, so treat it as a demo, not storage.

## Render (free)

1. Sign in at https://render.com with GitHub and allow Render to read this repository.
2. **New > Blueprint**, pick the repository, **Apply**. `render.yaml` creates the `docint` web service.
3. The first build takes about 10 minutes. The app is then at `https://docint-<something>.onrender.com`.

Free plan limits: 512 MB RAM (the image is tuned for it: one worker, OCR at 150 dpi), the service sleeps after 15 idle minutes and takes about
a minute to wake, and each wake-up starts with fresh sample data.

## Hugging Face Spaces (needs PRO)

`backend\.venv\Scripts\hf auth login`, then `backend\.venv\Scripts\python deploy\huggingface\deploy.py`.

## Any Docker host

```powershell
docker build -f deploy/Dockerfile -t docint .
docker run -p 7860:7860 docint
```
