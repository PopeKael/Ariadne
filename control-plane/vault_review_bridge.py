"""Ariadne bridge for the framework's durable human review queue."""
from __future__ import annotations

import json
import os
import subprocess
import threading
import time
import uuid

_lock = threading.RLock()
_cache = None
_cache_at = 0.0
_jobs = {}


def invalidate():
    global _cache
    with _lock:
        _cache = None


def command(system, root, control, model, context, output, ollama, embedding, embedding_context, *args):
    env = os.environ.copy()
    env.update(ARIADNE_VAULT_ROOT=str(root), ARIADNE_CONTROL_PLANE=str(control),
               ARIADNE_CHAT_MODEL=str(model), ARIADNE_VAULT_INGESTION_MODEL=str(model),
               ARIADNE_VAULT_INGESTION_CONTEXT=str(context), ARIADNE_NUM_CTX=str(context),
               ARIADNE_NUM_PREDICT=str(output), ARIADNE_OLLAMA_URL=str(ollama),
               VAULT_ENRICHMENT_OLLAMA_URL=str(ollama), ARIADNE_EMBEDDING_MODEL=str(embedding),
               ARIADNE_EMBEDDING_CONTEXT=str(embedding_context), PYTHONIOENCODING="utf-8")
    return [__import__("sys").executable, str(system / "vault_review.py"), "--vault", str(root), *args], env


def read(system, root, control, model, context, output, ollama, *args):
    cmd, env = command(system, root, control, model, context, output, ollama, *args)
    proc = subprocess.run(cmd, env=env, capture_output=True, text=True, encoding="utf-8", timeout=90)
    if proc.returncode:
        raise RuntimeError(proc.stderr[-1200:] or "Review queue could not be read.")
    return json.loads(proc.stdout)


def listing(config):
    global _cache, _cache_at
    with _lock:
        if _cache is not None and time.monotonic() - _cache_at < 15:
            return _cache
    rows = read(*config, "list")
    with _lock:
        _cache, _cache_at = rows, time.monotonic()
    return rows


def start(config, key, action):
    if not isinstance(key, str) or len(key) != 64 or any(c not in "0123456789abcdef" for c in key):
        raise ValueError("Invalid review key.")
    if action not in {"retry", "retain", "archive", "defer"}:
        raise ValueError("Invalid disposition.")
    with _lock:
        if any(j["state"] == "running" for j in _jobs.values()):
            raise RuntimeError("A review operation is already running.")
        job_id = uuid.uuid4().hex
        _jobs[job_id] = {"state": "running", "message": "Review operation in progress."}
    def worker():
        cmd, env = command(*config, "resolve", "--key", key, "--action", action)
        try:
            proc = subprocess.run(cmd, env=env, capture_output=True, text=True, encoding="utf-8")
            message = "Disposition recorded." if proc.returncode == 0 else (proc.stderr[-1200:] or "Review operation failed.")
            result = {"state": "complete" if proc.returncode == 0 else "error", "message": message}
        except Exception as exc:
            result = {"state": "error", "message": str(exc)}
        with _lock:
            _jobs[job_id] = result
            invalidate()
    threading.Thread(target=worker, daemon=True).start()
    return job_id


def status(job_id):
    with _lock:
        if job_id not in _jobs:
            raise ValueError("Review operation is no longer available. Refresh the queue.")
        return dict(_jobs[job_id])
