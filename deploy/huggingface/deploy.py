"""Publish the demo to a Hugging Face Space (Docker SDK).

Needs a Hugging Face PRO plan (Docker Spaces are not free). One-time: create a free account at huggingface.co, make a token with "write" access
(Settings -> Access Tokens), then in a terminal:  backend\\.venv\\Scripts\\hf auth login
Deploy (from the repository root):  backend\\.venv\\Scripts\\python deploy\\huggingface\\deploy.py [space-name]

Uploads the committed files (git archive HEAD), with the Space header prepended to README.md
and the Dockerfile at the root. The Space then builds and starts by itself.
"""
from __future__ import annotations

import io
import pathlib
import subprocess
import sys
import tarfile
import tempfile

from huggingface_hub import HfApi

ROOT = pathlib.Path(__file__).resolve().parents[2]
HERE = pathlib.Path(__file__).resolve().parent
# Only what the image needs (keeps the upload small).
INCLUDE = ("backend/", "frontend/", "config/appsettings.example.json", "database/", "samples/data/",
           "deploy/start.sh", "README.md", "LICENSE")
SKIP = ("backend/tests/",)


def main() -> None:
    api = HfApi()
    user = api.whoami()["name"]
    repo_id = f"{user}/{sys.argv[1] if len(sys.argv) > 1 else 'DocInt'}"
    api.create_repo(repo_id, repo_type="space", space_sdk="docker", exist_ok=True)

    archive = subprocess.run(["git", "archive", "--format=tar", "HEAD"], cwd=ROOT, check=True,
                             capture_output=True).stdout
    with tempfile.TemporaryDirectory() as tmp:
        out = pathlib.Path(tmp)
        with tarfile.open(fileobj=io.BytesIO(archive)) as tar:
            members = [m for m in tar.getmembers()
                       if m.name.startswith(INCLUDE) and not m.name.startswith(SKIP)]
            tar.extractall(out, members=members, filter="data")
        dockerfile = (HERE.parent / "Dockerfile").read_text(encoding="utf-8")
        (out / "Dockerfile").write_text(dockerfile.replace('ARG FRAME_ANCESTORS=""', 'ARG FRAME_ANCESTORS="https://huggingface.co"'), encoding="utf-8")
        (out / ".dockerignore").write_text("**/node_modules\n**/.next\n**/.venv\nstorage\n", encoding="utf-8")
        readme = (HERE / "README.md").read_text(encoding="utf-8") + (out / "README.md").read_text(encoding="utf-8")
        (out / "README.md").write_text(readme, encoding="utf-8")
        api.upload_folder(repo_id=repo_id, repo_type="space", folder_path=str(out),
                          commit_message="Deploy DocInt demo", delete_patterns=["*"])
    print(f"Space:  https://huggingface.co/spaces/{repo_id}")
    print(f"Direct: https://{repo_id.replace('/', '-').replace('_', '-').lower()}.hf.space")


if __name__ == "__main__":
    main()
