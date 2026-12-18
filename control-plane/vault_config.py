"""Single Ariadne configuration boundary for the authoritative KnowledgeVault."""

from __future__ import annotations

from pathlib import Path
from threading import Lock, Thread
import json
import os
import subprocess
import sys
import time

from ariadne_config import DEFAULT_STORAGE, configuration_snapshot

DEFAULT_VAULT_ROOT = Path(DEFAULT_STORAGE["knowledge_vault"])


_configuration = configuration_snapshot()
VAULT_ROOT = Path(_configuration["storage"]["knowledge_vault"])
VAULT_ROOT_SOURCE = str(_configuration["sources"]["knowledge_vault"])


_COUNT_CACHE = {}
_COUNT_LOCK = Lock()
_SNAPSHOT_LOCK = Lock()
_SNAPSHOTS = {}
_SNAPSHOT_RUNNING = set()
_SNAPSHOT_FAILURES = {}


def vault_counts_snapshot(root: Path | None = None) -> dict[str, object]:
    """Return UI counts without parsing the large embedding index on the HTTP process.

    CPython's JSON decoder can hold the GIL for seconds on a large index. A
    separate process keeps both the decoder and its memory outside the server.
    """
    root = root or VAULT_ROOT
    signature = _count_signature(root)
    with _SNAPSHOT_LOCK:
        previous = _SNAPSHOTS.get(root)
        if previous and previous[0] == signature:
            return {**previous[1], "snapshot_state": "ready"}
        failure_at = _SNAPSHOT_FAILURES.get(root)
        if root not in _SNAPSHOT_RUNNING and (failure_at is None or time.monotonic() - failure_at >= 30):
            _SNAPSHOT_RUNNING.add(root)
            Thread(target=_refresh_counts_snapshot, args=(root, signature),
                   name="vault-counts-snapshot", daemon=True).start()
        fallback = previous[1] if previous else {
            "root": str(root), "source": VAULT_ROOT_SOURCE if root == VAULT_ROOT else "explicit path",
            "available": root.is_dir(), "catalogue_records": 0, "embedding_documents": 0,
            "embedding_chunks": 0, "embedding_failures": 0,
        }
        return {**fallback, "snapshot_state": "refreshing" if root in _SNAPSHOT_RUNNING else "unavailable"}


def _refresh_counts_snapshot(root: Path, signature: tuple) -> None:
    try:
        executable = Path(sys.executable)
        if os.name == "nt" and executable.name.lower() == "pythonw.exe":
            executable = executable.with_name("python.exe")
        code = ("import json,sys; from pathlib import Path; sys.path.insert(0,sys.argv[1]); "
                "import vault_config; print(json.dumps(vault_config._read_vault_counts(Path(sys.argv[2]))))")
        result = subprocess.run(
            [str(executable), "-c", code, str(Path(__file__).resolve().parent), str(root)],
            capture_output=True, text=True, encoding="utf-8", timeout=180, check=True,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0) if os.name == "nt" else 0,
        )
        counts = json.loads(result.stdout)
        if not isinstance(counts, dict):
            raise ValueError("Invalid Vault count snapshot")
        with _SNAPSHOT_LOCK:
            if _count_signature(root) == signature:
                _SNAPSHOTS[root] = (signature, counts)
            _SNAPSHOT_FAILURES.pop(root, None)
    except (OSError, ValueError, subprocess.SubprocessError):
        with _SNAPSHOT_LOCK:
            _SNAPSHOT_FAILURES[root] = time.monotonic()
    finally:
        with _SNAPSHOT_LOCK:
            _SNAPSHOT_RUNNING.discard(root)


def _count_signature(root):
    signature = []
    for path in (root, root / "00_System" / "library.json", root / "00_System" / "Data" / "embedding-index.json"):
        try:
            info = path.stat()
            signature.append((info.st_mtime_ns, info.st_size))
        except OSError:
            signature.append(None)
    return tuple(signature)


def vault_counts(root: Path | None = None) -> dict[str, object]:
    """Reuse counts until their source files change; never cache embeddings."""
    root = root or VAULT_ROOT
    signature = _count_signature(root)
    with _COUNT_LOCK:
        cached = _COUNT_CACHE.get(root)
        if cached is not None and cached[0] == signature:
            return dict(cached[1])
        result = _read_vault_counts(root)
        _COUNT_CACHE[root] = (signature, result)
        return dict(result)


def _read_vault_counts(root: Path) -> dict[str, object]:
    """Return inspectable catalogue and embedding counts for startup/health."""
    root = root or VAULT_ROOT
    system = root / "00_System"
    result: dict[str, object] = {
        "root": str(root),
        "source": VAULT_ROOT_SOURCE if root == VAULT_ROOT else "explicit path",
        "available": root.is_dir(),
        "catalogue_records": 0,
        "embedding_documents": 0,
        "embedding_chunks": 0,
        "embedding_failures": 0,
    }
    try:
        catalogue = __import__("json").loads((system / "library.json").read_text(encoding="utf-8-sig"))
        result["catalogue_records"] = len(catalogue) if isinstance(catalogue, list) else 0
    except (OSError, ValueError, TypeError):
        pass
    try:
        index = __import__("json").loads((system / "Data" / "embedding-index.json").read_text(encoding="utf-8"))
        result["embedding_updated_at"] = index.get("updated_at") if isinstance(index, dict) else None
        entries = index.get("entries", {}) if isinstance(index, dict) else {}
        failures = index.get("failures", {}) if isinstance(index, dict) else {}
        result["embedding_chunks"] = len(entries) if isinstance(entries, dict) else 0
        result["embedding_failures"] = len(failures) if isinstance(failures, dict) else 0
        result["embedding_documents"] = len({str(item.get("path")) for item in entries.values() if isinstance(item, dict)})
    except (OSError, ValueError, TypeError, AttributeError):
        pass
    return result
