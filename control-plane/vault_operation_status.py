"""Presentation and durable snapshots for Knowledge Vault operations."""
import json
import os
from pathlib import Path
import tempfile

TERMINAL = {"complete", "error", "cancelled", "stopped", "interrupted"}
NAMES = {
    "ingest": "Knowledge Vault", "full_rebuild": "Vault rebuild",
    "embedding_status": "Embedding index", "embedding_rebuild": "Embedding rebuild",
    "embedding_calibrate": "Embedding calibration", "retrieval_evaluation": "Retrieval evaluation",
    "regression_tests": "Vault regression tests", "audit_failures": "Failure audit",
    "downloads_preview": "Filing preview", "downloads_apply": "Filing operation",
}


def presentation(job):
    """Derive every surface's status from the same backend snapshot."""
    state = job.get("state", "starting")
    action = job.get("action")
    name = NAMES.get(action, "Vault operation")
    stage = str(job.get("stage") or "").lower()
    result = job.get("result") or {}
    release = job.get("resource_release") or result.get("resource_release") or {}
    review = int(result.get("manual_review") or result.get("unresolved_count") or 0)
    title, detail, tone, avatar, speech = (
        f"Processing {name}", "Preparing the operation", "active", "loading_model",
        "Preparing the Knowledge Vault…")
    if state == "running":
        if stage == "initialisation" or str(job.get("message") or "").startswith("Preparing saved"):
            pass
        elif stage == "integration":
            detail, avatar, speech = "Updating the Knowledge Vault", "cross_referencing", "Updating the Knowledge Vault…"
        elif stage in {"embeddings", "embedding", "publication", "publishing"}:
            detail, avatar, speech = "Updating the semantic index", "working", "Updating the semantic index…"
        elif stage in {"verification", "verifying", "verify"}:
            detail, avatar, speech = "Verifying results", "working", "Verifying results…"
        elif action == "ingest":
            detail, avatar, speech = "Extracting source documents", "reading", "Reading and processing documents…"
        else:
            detail, avatar, speech = f"Running {name}", "working", f"Running {name}…"
    elif state in {"verifying", "verification"}:
        detail, avatar, speech = "Verifying results", "working", "Verifying results…"
    elif state in {"releasing", "stopping"}:
        detail, avatar, speech = "Releasing system resources", "working", "Releasing system resources…"
    elif state == "pausing":
        title, detail, avatar, speech = "Pausing process", "Saving the current checkpoint", "waiting", "Saving the current checkpoint…"
    elif state == "paused":
        title, detail, tone, avatar, speech = "Process paused", "Checkpoint saved. Resume when ready.", "review", "waiting", "The Vault process is paused."
    elif state in {"stopped", "interrupted", "cancelled"}:
        title, detail, tone, avatar, speech = "Process stopped", "Review the checkpoint before continuing.", "review", "warning", "The Vault process has stopped."
    elif state == "error":
        recovery = job.get("recovery") or {}
        error_line = next((line.strip() for line in reversed(str(job.get("output") or "").splitlines())
                           if line.startswith(("RuntimeError:", "ValueError:", "OSError:", "TimeoutError:"))), "")
        title, detail, tone, avatar, speech = (
            f"{name} needs attention",
            recovery.get("explanation") or error_line or job.get("message") or "The worker stopped before reporting a result. Review the diagnostic log.",
            "error", "error", "The Vault operation needs attention. Review the recovery options.")
    elif state == "complete":
        title, tone, avatar = "PROCESS FINISHED", "success", "success"
        detail = (f"{result.get('total_records')} processed · {result.get('accepted', 0)} accepted · {review} require manual review"
                  if "total_records" in result else f"{name} finished")
        speech = "Finished! You can now leave this page."
        # The operation completed. Outstanding reviews have their own live queue.
        if review:
            speech = "Finished! Review the outstanding records in the Vault Review Queue."
        if action in {"ingest", "full_rebuild"}:
            if release.get("verified") is True:
                detail += "\nResources released. Safe to leave this page."
            else:
                tone, avatar = "review", "warning"
                detail += "\nResource release unconfirmed. Review the results."
                speech = "Finished, but resource release is unconfirmed. Please review the results."
        else:
            detail += "\nSafe to leave this page."
    return {"title": title, "detail": detail, "tone": tone, "avatar": avatar, "speech": speech}


class VaultStatusStore:
    def __init__(self, path: Path):
        self.path = path

    def read(self):
        try:
            value = json.loads(self.path.read_text(encoding="utf-8"))
            return value if isinstance(value, dict) else None
        except (OSError, ValueError):
            return None

    def write(self, snapshot):
        self.path.parent.mkdir(parents=True, exist_ok=True)
        temporary = None
        try:
            with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", dir=self.path.parent,
                                             suffix=".tmp", delete=False) as stream:
                temporary = Path(stream.name)
                json.dump(snapshot, stream, ensure_ascii=False)
            os.replace(temporary, self.path)
        finally:
            if temporary:
                temporary.unlink(missing_ok=True)
