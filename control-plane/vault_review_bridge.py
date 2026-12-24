"""Durable Ariadne bridge for the framework's human review queue."""
from __future__ import annotations

import json
import os
import subprocess
import sys
import threading
import time
import uuid
from pathlib import Path

_lock = threading.RLock()
_cache = None
_cache_at = 0.0
_jobs = {}
_released_presentations = set()
JOB_DIR = None


def configure_job_dir(path):
    global JOB_DIR
    JOB_DIR = Path(path)


def _save_job(job_id, value):
    if JOB_DIR is None:
        return
    JOB_DIR.mkdir(parents=True, exist_ok=True)
    path = JOB_DIR / (job_id + ".json")
    tmp = path.with_name(job_id + "." + uuid.uuid4().hex + ".tmp")
    try:
        tmp.write_text(json.dumps(value, ensure_ascii=True, indent=2), encoding="utf-8")
        # Windows readers and security scanners can briefly hold the destination.
        for attempt in range(12):
            try:
                os.replace(tmp, path)
                return
            except PermissionError:
                if attempt == 11:
                    raise
                time.sleep(min(0.05 * (attempt + 1), 0.5))
    finally:
        try:
            tmp.unlink(missing_ok=True)
        except OSError:
            pass


def invalidate():
    global _cache
    with _lock:
        _cache = None


def _redact_discarded_jobs(key, current_id):
    """Remove document details from earlier local reports for this revision."""
    with _lock:
        candidates = dict(_jobs)
        if JOB_DIR is not None and JOB_DIR.is_dir():
            for path in JOB_DIR.glob("*.json"):
                job = json.loads(path.read_text(encoding="utf-8"))
                candidates.setdefault(path.stem, job)
        for job_id, job in candidates.items():
            if job_id == current_id or job.get("key") != key:
                continue
            if job.get("state") == "running":
                raise RuntimeError("An earlier review operation is still running.")
            clean = {k: job[k] for k in ("job_id", "key", "action", "state", "started_at", "finished_at", "acknowledged_at") if k in job}
            clean.update(title="Discarded document", message="Document details removed after discard.",
                         report={"title": "Discarded document", "action": job.get("action"),
                                 "operation_status": job.get("state"), "review_resolved": True,
                                 "additional_action_required": False})
            _save_job(job_id, clean)
            if job_id in _jobs:
                _jobs[job_id] = clean


def command(system, root, control, model, context, output, ollama, embedding, embedding_context, *args):
    env = os.environ.copy()
    env.update(ARIADNE_VAULT_ROOT=str(root), ARIADNE_CONTROL_PLANE=str(control),
               ARIADNE_CHAT_MODEL=str(model), ARIADNE_VAULT_INGESTION_MODEL=str(model),
               ARIADNE_VAULT_INGESTION_CONTEXT=str(context), ARIADNE_NUM_CTX=str(context),
               ARIADNE_NUM_PREDICT=str(output), ARIADNE_OLLAMA_URL=str(ollama),
               VAULT_ENRICHMENT_OLLAMA_URL=str(ollama), ARIADNE_EMBEDDING_MODEL=str(embedding),
               ARIADNE_EMBEDDING_CONTEXT=str(embedding_context), PYTHONIOENCODING="utf-8")
    return [sys.executable, "-u", str(system / "vault_review.py"), "--vault", str(root), *args], env


def read(system, root, control, model, context, output, ollama, embedding, embedding_context, *args):
    cmd, env = command(system, root, control, model, context, output, ollama, embedding, embedding_context, *args)
    proc = subprocess.run(cmd, env=env, capture_output=True, text=True, encoding="utf-8", timeout=120)
    if proc.returncode:
        raise RuntimeError(proc.stderr[-1600:] or "Review queue could not be read.")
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


def start(config, key, action, on_state=None, title=None, confirmed=False, on_job_state=None):
    if not isinstance(key, str) or len(key) != 64 or any(c not in "0123456789abcdef" for c in key):
        raise ValueError("Invalid review key.")
    if action not in {"retry", "retain", "archive", "defer", "discard"}:
        raise ValueError("Invalid disposition.")
    if action == "discard" and confirmed is not True:
        raise ValueError("Explicit confirmation is required to discard a document.")
    with _lock:
        if any(j["state"] == "running" for j in _jobs.values()):
            raise RuntimeError("A review operation is already running.")
        job_id = uuid.uuid4().hex
        job = {"job_id": job_id, "key": key, "action": action, "title": "Discard document" if action == "discard" else str(title or "Selected document")[:300], "state": "running",
               "message": "Action accepted. Preparing the document operation.",
               "started_at": time.time()}
        _jobs[job_id] = job
        _save_job(job_id, job)

    def notify(state, message):
        if on_job_state:
            on_job_state(job_id, state, message)
        elif on_state:
            on_state(state, message)

    if on_state or on_job_state:
        try:
            notify("working", "Vault review · " + action.replace("_", " "))
        except Exception:
            pass

    def worker():
        args = ["resolve", "--key", key, "--action", action]
        if action == "discard":
            args.append("--confirm-discard")
        cmd, env = command(*config, *args)
        lines = []
        last_saved = time.monotonic()
        try:
            process = subprocess.Popen(cmd, env=env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                                       text=True, encoding="utf-8", errors="replace", bufsize=1)
            with _lock:
                job["message"] = "Running " + action.replace("_", " ") + " for this document."
                try:
                    _save_job(job_id, job)
                except OSError:
                    job["progress_persistence_delayed"] = True
            for line in process.stdout or ():
                line = line.strip()
                if not line:
                    continue
                lines.append(line)
                with _lock:
                    job["message"] = line[:600]
                    if time.monotonic() - last_saved >= 5:
                        try:
                            _save_job(job_id, job)
                            last_saved = time.monotonic()
                        except OSError:
                            # A progress write must never abandon a live subprocess.
                            job["progress_persistence_delayed"] = True
            code = process.wait()
            payload = None
            for line in reversed(lines):
                try:
                    candidate = json.loads(line)
                except json.JSONDecodeError:
                    continue
                if isinstance(candidate, dict) and "report" in candidate:
                    payload = candidate
                    break
            if payload is None:
                report = {"title": "Review operation", "action": action,
                          "operation_status": "error", "error": "\n".join(lines[-12:]) or
                          f"Review process exited with code {code}.",
                          "additional_action_required": True}
                report["error"] = f"Review worker exited without a result (code {code}). Refresh the queue to check the operation state."
            else:
                report = payload["report"]
            state = report.get("operation_status") if report.get("operation_status") in {"complete", "warning"} else "error"
            final = {"job_id": job_id, "key": key, "action": action, "title": job.get("title"), "state": state,
                     "started_at": job.get("started_at"),
                     "message": report.get("error") or ("Action complete." if state == "complete" else "Action failed."),
                     "report": report, "finished_at": time.time()}
        except Exception as exc:
            final = {"job_id": job_id, "key": key, "action": action, "title": job.get("title"), "state": "error",
                     "started_at": job.get("started_at"),
                     "message": str(exc), "report": {"title": "Review operation", "action": action,
                     "operation_status": "error", "error": str(exc), "additional_action_required": True},
                     "finished_at": time.time()}
        with _lock:
            _jobs[job_id] = final
            try:
                _save_job(job_id, final)
            except OSError as exc:
                final["persistence_warning"] = str(exc)
            invalidate()
            if job_id not in _released_presentations:
                try:
                    tone = "success" if final["state"] == "complete" else "warning"
                    final_report = final.get("report") or {}
                    notify(tone, final_report.get("title", "Vault review") + " · " + final["message"])
                except Exception:
                    pass
            _released_presentations.discard(job_id)

    threading.Thread(target=worker, daemon=True).start()
    return job_id


def release_presentation(job_id, on_job_state):
    """Leave the report intact while retiring its foreground avatar cue."""
    with _lock:
        job = status(job_id)  # Validate the ID and ensure this is a real job.
        if job.get("state") == "running":
            _released_presentations.add(job_id)
        on_job_state(job_id, "idle", None)


def status(job_id):
    if not isinstance(job_id, str) or len(job_id) != 32 or any(c not in "0123456789abcdef" for c in job_id):
        raise ValueError("Invalid review operation ID.")
    with _lock:
        if job_id in _jobs:
            return dict(_jobs[job_id])
    if JOB_DIR is not None:
        path = JOB_DIR / (job_id + ".json")
        if path.is_file():
            with _lock:
                job = json.loads(path.read_text(encoding="utf-8"))
                if job.get("state") == "running":
                    message = "The core restarted before this review result was recorded. Refresh the queue to check for pending cleanup."
                    job = {**job, "state": "error", "message": message, "finished_at": time.time(),
                           "report": {"title": job.get("title", "Review operation"), "action": job.get("action"),
                                      "operation_status": "error", "error": message, "additional_action_required": True}}
                    _jobs[job_id] = job
                    try:
                        _save_job(job_id, job)
                    except OSError as exc:
                        job["persistence_warning"] = str(exc)
                return dict(job)
    raise ValueError("Review operation is no longer available. Refresh the queue.")


def acknowledge(job_id, on_state=None):
    """Persist that the operator read a finished report and clear avatar status."""
    if not isinstance(job_id, str) or len(job_id) != 32 or any(c not in "0123456789abcdef" for c in job_id):
        raise ValueError("Invalid review operation ID.")
    with _lock:
        job = _jobs.get(job_id)
        if job is None:
            if JOB_DIR is None:
                raise ValueError("Review operation is no longer available. Refresh the queue.")
            path = JOB_DIR / (job_id + ".json")
            if not path.is_file():
                raise ValueError("Review operation is no longer available. Refresh the queue.")
            job = status(job_id)
        if job.get("state") == "running":
            raise RuntimeError("This review operation is still running.")
        if (job.get("report") or {}).get("local_history_cleanup_pending"):
            _redact_discarded_jobs(job["key"], job_id)
            report = {**job["report"], "operation_status": "complete", "additional_action_required": False}
            report.pop("local_history_cleanup_pending", None)
            report.pop("error", None)
            job = {**job, "state": "complete", "report": report, "message": "Local review history cleanup verified."}
            _jobs[job_id] = job
            _save_job(job_id, job)
            if on_state:
                try:
                    on_state("success", "Discard history cleanup verified. Review the updated result.")
                except Exception:
                    pass
            return {**job, "cleanup_recovered": True}
        if not job.get("acknowledged_at"):
            job = {**job, "acknowledged_at": time.time()}
            _jobs[job_id] = job
            _save_job(job_id, job)
        result = dict(job)
    if on_state:
        try:
            on_state("idle", "Vault review ready for the next document.")
        except Exception:
            pass
    return result
