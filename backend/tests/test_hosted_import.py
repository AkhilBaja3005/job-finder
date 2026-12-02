"""Import the app the way the hosted container does: working directory /app/backend, no editable install, no PYTHONPATH.

A module that only imports under the test runner's sys.path tweaks (conftest.py) crashed the hosted server once (PR 190).
This runs a clean interpreter from the backend folder, so that kind of crash fails CI instead of production."""
import os
import subprocess
import sys
from pathlib import Path

BACKEND = Path(__file__).resolve().parents[1]

SNIPPET = r"""
import sys, importlib.util
import main
assert main.app is not None
from fastapi.testclient import TestClient
c = TestClient(main.app)
assert c.get("/healthz").status_code == 200
assert c.get("/metrics").status_code == 200
assert c.get("/queue/status/none").status_code == 404
print("HOSTED-IMPORT-OK")
"""


def test_app_imports_from_the_backend_folder_without_help(tmp_path):
    env = {k: v for k, v in os.environ.items() if k not in ("PYTHONPATH", "VIRTUAL_ENV_PROMPT")}
    env.update({"JOB_FINDER_ROOT": str(tmp_path), "JOB_FINDER_STORE": "memory", "JOB_FINDER_RATE_LIMIT": "0"})
    out = subprocess.run([sys.executable, "-c", SNIPPET], cwd=str(BACKEND), env=env, capture_output=True, text=True, timeout=180)
    assert "HOSTED-IMPORT-OK" in out.stdout, out.stderr[-2000:]


def test_dockerfile_still_starts_from_the_backend_folder():
    docker = (BACKEND.parent / "Dockerfile").read_text(encoding="utf-8")
    assert "WORKDIR /app/backend" in docker and 'CMD ["python", "main.py"]' in docker
