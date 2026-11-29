"""Ariadne's reusable bridge to the installed, unmodified Qwen Code CLI."""
from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
import re
import queue
import shutil
import sys
import subprocess
import threading
import time
import uuid
from urllib.parse import urlsplit
from urllib.request import Request, urlopen
from typing import Any, Callable

from ollama_runtime import DEFAULT_ENDPOINT, inference_lease


WORKER_ROOT = Path(os.environ.get("ARIADNE_QWEN_WORKER_ROOT", r"F:\AI\Ariadne-Agent-Worker"))
_BRANCH_LAUNCHER = Path(__file__).resolve().parent / "plugins" / "qwen-code" / "Start-AriadneQwenCode.ps1"
LAUNCHER = Path(os.environ.get(
    "ARIADNE_QWEN_LAUNCHER",
    str(_BRANCH_LAUNCHER if _BRANCH_LAUNCHER.is_file() else (WORKER_ROOT / "Start-AriadneQwenCode.ps1")),
))
PINNED_NODE_TOOLS = WORKER_ROOT / "extensions" / "hermes-agent-pilot-profile" / "tools"
WORKSPACE_ROOT = Path(os.environ.get(
    "ARIADNE_CODING_WORKSPACE_ROOT", r"F:\AriadneLab\agent-workspaces"
)).resolve()
_RUNTIME_ROOT = os.environ.get("ARIADNE_CODING_RUNTIME_ROOT", "").strip()
EVIDENCE_ROOT = Path(os.environ.get(
    "ARIADNE_CODING_EVIDENCE_ROOT",
    str((Path(_RUNTIME_ROOT) / "ariadne-runs") if _RUNTIME_ROOT else (WORKER_ROOT / "logs" / "qwen-code" / "ariadne-runs")),
)).resolve()
QWEN_SESSION_ROOT = Path(os.environ.get(
    "ARIADNE_QWEN_SESSION_ROOT",
    str((Path(_RUNTIME_ROOT) / "sessions") if _RUNTIME_ROOT else (WORKER_ROOT / "logs" / "qwen-code" / "sessions")),
)).resolve()
RESULT_ROOT = WORKSPACE_ROOT / ".ariadne-results"
DEFAULT_MODEL = "ariadne-qwen-code:9b-32k"
DEFAULT_CONTEXT_TOKENS = 32_768
MAX_CONTEXT_TOKENS = 1_048_576
DEFAULT_IDLE_WATCHDOG_SECONDS = max(60, int(os.environ.get("ARIADNE_CODING_IDLE_SECONDS", "600")))
DEFAULT_MAX_RUN_SECONDS = max(120, int(os.environ.get("ARIADNE_CODING_MAX_SECONDS", "2700")))
QWEN_SYSTEM_PROMPT = (
    "You are Ariadne's local coding executor. Complete the user's software engineering task using only the "
    "native function tools included in this request. Invoke registered tools as function calls; "
    "never write pseudo-tool-call text, plans that pretend to be tool calls, or claims of work "
    "not performed. Use glob, grep_search, read_file, write_file, edit, and run_shell_command when those native tools are present. "
    "Keep all file paths and shell work inside the assigned Windows workspace directory. "
    "Use the exact assigned absolute Windows workspace path for file tools, and for run_shell_command "
    "omit directory or set directory to that exact absolute Windows workspace path (never '.' or a relative path). "
    "Do not use virtual paths such as /workspace. "
    "Plan cleanly, build complete implementations without stubs, write automated tests or verification "
    "scripts (including solvability/state checks for games or multi-step logic), run them via "
    "run_shell_command, fix any failures autonomously, and inspect your files before reporting completion. "
    "When finishing after tool calls, always emit a concise plain-text final summary outside thinking blocks."
)
PROCESS_POLL_INTERVAL_SECONDS = 1
CLIENT_HEARTBEAT_INTERVAL_SECONDS = 15
_RUN_LOCK = threading.Lock()
_RUN_WORKSPACES: dict[str, Path] = {}
_RUN_RESULTS: dict[str, dict[str, Any]] = {}


_ACTION_VERBS = (
    r"write|create|build|implement|develop|modify|change|edit|fix|repair|"
    r"debug|refactor|add|remove|update|test|run|verify|correct|restore|deliver"
)
_SUBJECT_TERMS = (
    r"code|coding|program|script|app|application|game|puzzle|website|web\s*app|web\s*page|webpage|"
    r"repository|repo|project|file|files|bug|error|test|tests|function|class|module|package|"
    r"software|utility|cli|api|server|client|component|widget|canvas|html5?|css|javascript|"
    r"vanilla\s+js|typescript|python|rust|json|sql|browser-based"
)
_FILE_EXT_RE = re.compile(
    r"\b[\w./\\-]+\.(?:py|rs|js|jsx|mjs|cjs|ts|tsx|html|htm|css|json|sql|go|java|cs|sh|ps1|md)\b",
    re.IGNORECASE,
)


def is_coding_intent(text: str) -> bool:
    """Recognize actionable coding requests, including structured specifications."""
    text = str(text or "").strip()
    if not text:
        return False
    # Capability statements/questions are conversation, not delegated work.
    if re.search(
        r"\b(?:they tell me|i(?:'ve| have) heard|i was told|apparently)\b.{0,100}"
        r"\b(?:you|ariadne)\s+(?:can|could|are able to)\s+(?:write|change|fix|create|build|edit)\b",
        text, re.IGNORECASE,
    ):
        return False
    action = re.search(rf"\b(?:{_ACTION_VERBS})\b", text, re.IGNORECASE)
    subject = re.search(rf"\b(?:{_SUBJECT_TERMS})\b", text, re.IGNORECASE) or _FILE_EXT_RE.search(text)
    if not action or not subject:
        return False
    # General capability or explanatory questions are not coding execution requests.
    if re.search(r"\b(?:can|could|would)\s+you\s+(?:write|create|build|code)\b", text, re.IGNORECASE) and not re.search(
        r"\b(?:that|which|to|for|in|into|from|using|named|called)\b|\.[A-Za-z0-9]{1,8}\b",
        text, re.IGNORECASE,
    ):
        return False
    if re.match(
        r"^\s*(?:what|why|when|where|who|which|how|does|do|did|is|are|was|were|explain|describe)\b",
        text, re.IGNORECASE,
    ) and text.rstrip().endswith("?"):
        return False
    # Match polite/explicit request anywhere, OR an imperative line/sentence
    # (including after Markdown headings, bullet prefixes, or section labels).
    polite_request = re.search(
        rf"\b(?:please|can you|could you|would you|i need you to|i want you to|help me|let's)\b.{{0,180}}\b(?:{_ACTION_VERBS})\b",
        text, re.IGNORECASE | re.DOTALL,
    )
    if polite_request:
        return True
    for raw_line in text.splitlines():
        cleaned = re.sub(r"^\s*(?:#{1,6}\s+|[-*•]\s+|\d+[.)]\s+|(?:task|objective|goal|request|prompt)\s*:\s*)", "", raw_line).strip()
        if not cleaned or cleaned.endswith("?"):
            continue
        if re.match(rf"^(?:please\s+)?(?:{_ACTION_VERBS})\b", cleaned, re.IGNORECASE):
            return True
    return False


def _within_root(path: Path, root: Path) -> bool:
    try:
        candidate = path.resolve()
        base = root.resolve()
        return os.path.commonpath((str(candidate), str(base))).casefold() == str(base).casefold()
    except (OSError, ValueError):
        return False


def _resolve_qwen_node() -> Path:
    """Resolve a supported Node runtime for the installed Qwen Code CLI."""
    candidates: list[Path] = []
    configured = os.environ.get("ARIADNE_QWEN_NODE", "").strip()
    if configured:
        candidates.append(Path(configured).expanduser())
    located = shutil.which("node.exe") or shutil.which("node")
    if located:
        candidates.append(Path(located))
    if PINNED_NODE_TOOLS.is_dir():
        candidates.extend(sorted(PINNED_NODE_TOOLS.glob("node-*/node.exe"), reverse=True))
    for candidate in candidates:
        try:
            candidate = candidate.absolute()
            if not candidate.is_file():
                continue
            result = subprocess.run(
                [str(candidate), "--version"], capture_output=True, text=True,
                encoding="utf-8", errors="replace", timeout=5, check=False,
                # Ariadne's Windows host may be a console-less process. A raw
                # console executable probe then gets its own visible window.
                # Keep the preflight consistent with the hidden Qwen launch.
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            )
            match = re.search(r"(?:^|v)(\d+)\.", result.stdout.strip())
            if result.returncode == 0 and match and int(match.group(1)) >= 22:
                return candidate
        except (OSError, subprocess.SubprocessError, ValueError):
            continue
    raise RuntimeError("Qwen Code requires Node.js 22 or newer, but no usable runtime was found.")


def _qwen_process_environment() -> dict[str, str]:
    node = _resolve_qwen_node()
    environment = os.environ.copy()
    # Qwen Code is a separate local coding runtime. Do not inherit the parent
    # Codex session hooks, prompt context, or provider credentials: this leaks
    # unrelated skill/memory instructions into its UserPromptSubmit context and
    # can route a local coding task through the wrong assistant context.
    for name in tuple(environment):
        if name.upper().startswith(("CODEX_", "OPENAI_")):
            environment.pop(name, None)
    current_path = environment.get("PATH", "")
    system_root = Path(environment.get("SystemRoot", r"C:\Windows"))
    required_paths = [
        node.parent,
        Path(sys.executable).resolve().parent,
        system_root / "System32",
        system_root / "System32" / "Wbem",
        system_root / "System32" / "WindowsPowerShell" / "v1.0",
    ]
    path_entries: list[str] = []
    seen: set[str] = set()
    for path in [*required_paths, *([Path(item) for item in current_path.split(os.pathsep) if item] if current_path else [])]:
        value = str(path)
        if value.casefold() not in seen:
            path_entries.append(value)
            seen.add(value.casefold())
    environment["PATH"] = os.pathsep.join(path_entries)
    # Qwen's Windows shell may not inherit the resolved PATH consistently
    # across its nested process boundary. Give the workspace guard and model
    # the exact Python and Node executables already verified by Ariadne.
    environment["ARIADNE_QWEN_PYTHON"] = str(Path(sys.executable).resolve())
    environment["ARIADNE_QWEN_NODE"] = str(node.resolve())
    environment.setdefault("QWEN_CODE_SUPPRESS_YOLO_WARNING", "1")
    environment.setdefault("QWEN_CODE_API_TIMEOUT_MS", "300000")
    environment.setdefault("QWEN_STREAM_IDLE_TIMEOUT_MS", "300000")
    return environment


def _file_hashes(root: Path) -> dict[str, str]:
    result: dict[str, str] = {}
    for path in root.rglob("*"):
        if not path.is_file() or any(part.casefold() in {".git", ".qwen", "node_modules"} for part in path.relative_to(root).parts):
            continue
        try:
            result[path.relative_to(root).as_posix()] = hashlib.sha256(path.read_bytes()).hexdigest()
        except OSError:
            continue
    return result


def _write_json_record(path: Path, result: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix(path.suffix + ".tmp")
    temporary.write_text(json.dumps(result, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    os.replace(temporary, path)


def _worker_lifecycle(session_runtime_dir: Path) -> list[dict[str, Any]]:
    path = session_runtime_dir / "ariadne-worker-lifecycle.jsonl"
    records: list[dict[str, Any]] = []
    try:
        for line in path.read_text(encoding="utf-8").splitlines():
            value = json.loads(line)
            if isinstance(value, dict):
                records.append(value)
    except (OSError, ValueError):
        pass
    return records


def _jsonl_records(path: Path) -> list[dict[str, Any]]:
    records: list[dict[str, Any]] = []
    try:
        for line in path.read_text(encoding="utf-8").splitlines():
            value = json.loads(line)
            if isinstance(value, dict):
                records.append(value)
    except (OSError, ValueError):
        pass
    return records


def _qwen_attempt_diagnostics(runtime_dir: Path, stdout: str, stderr: str) -> dict[str, Any]:
    """Summarize provider and Qwen stream activity without recording prompt or response bodies."""
    audit = _jsonl_records(runtime_dir / "ollama-api-boundary.jsonl")
    requests: dict[str, dict[str, Any]] = {}
    statuses: dict[str, int] = {}
    for event in audit:
        request_id = str(event.get("request_id") or "")
        if event.get("event") == "request":
            requests[request_id] = {
                "max_tokens": event.get("max_tokens"),
                "tool_count": event.get("tool_count"),
                "message_count": event.get("message_count"),
            }
        elif event.get("event") == "response":
            status = str(event.get("status", "unknown"))
            statuses[status] = statuses.get(status, 0) + 1
    retry_events = 0
    final_events = 0
    result_errors = 0
    native_tool_calls = 0
    for line in stdout.splitlines():
        try:
            event = json.loads(line)
        except (TypeError, ValueError, json.JSONDecodeError):
            continue
        if not isinstance(event, dict):
            continue
        if event.get("type") == "system" and event.get("subtype") == "retry":
            retry_events += 1
        elif event.get("type") == "assistant":
            message = event.get("message") if isinstance(event.get("message"), dict) else {}
            blocks = message.get("content") if isinstance(message.get("content"), list) else []
            native_tool_calls += sum(1 for block in blocks if isinstance(block, dict) and block.get("type") == "tool_use")
        elif event.get("type") == "result":
            final_events += 1
            result_errors += int(bool(event.get("is_error")))
    diag = {
        "ollama_requests": len(requests),
        "ollama_responses": sum(statuses.values()),
        "http_status_counts": statuses,
        "request_shapes": list(requests.values())[:20],
        "qwen_retry_events": retry_events,
        "qwen_final_result_events": final_events,
        "qwen_result_errors": result_errors,
        "native_tool_calls": native_tool_calls,
        "empty_response_errors": (stdout + "\n" + stderr).count("Model stream ended with empty response text"),
    }
    try:
        path = runtime_dir / "ariadne-harness-diagnostics.jsonl"
        with path.open("a", encoding="utf-8") as handle:
            handle.write(json.dumps({"event": "qwen_attempt_summary", **diag}, ensure_ascii=False) + "\n")
    except OSError:
        pass
    return diag


def create_context_model_profile(model: str, context_tokens: int, endpoint: str = DEFAULT_ENDPOINT) -> tuple[str, bool]:
    """Create a temporary Ollama model alias when OpenAI wire lacks num_ctx.

    Ollama's OpenAI-compatible endpoint cannot set a per-request context size.
    A deterministic, context-qualified alias lets Qwen Code use the configured
    registry model while Rust Host admits the actual alias at the same budget.
    """
    parsed = urlsplit(endpoint)
    if parsed.scheme != "http" or parsed.hostname not in {"127.0.0.1", "localhost", "::1"}:
        raise RuntimeError("Context-qualified Qwen profiles require Ariadne's local Ollama endpoint.")
    if not model or not 1_024 <= int(context_tokens) <= MAX_CONTEXT_TOKENS:
        raise ValueError("A configured model and valid registry context are required.")

    def api(path: str, payload: dict[str, Any]) -> dict[str, Any]:
        method = "GET" if path == "/api/tags" else "POST"
        request = Request(
            endpoint.rstrip("/") + path,
            data=None if method == "GET" else json.dumps(payload, separators=(",", ":")).encode("utf-8"),
            headers={} if method == "GET" else {"Content-Type": "application/json"}, method=method,
        )
        with urlopen(request, timeout=30) as response:
            result = json.loads(response.read().decode("utf-8"))
        if not isinstance(result, dict):
            raise RuntimeError(f"Ollama {path} returned an invalid response.")
        return result

    details = api("/api/show", {"model": model})
    parameters = str(details.get("parameters") or "")
    match = re.search(r"(?im)^\s*num_ctx\s+(\d+)\s*$", parameters)
    if match and int(match.group(1)) == int(context_tokens):
        return model, False

    fingerprint = hashlib.sha256(f"{model}\0{context_tokens}".encode("utf-8")).hexdigest()[:12]
    alias = f"ariadne-agent-{fingerprint}-ctx{int(context_tokens)}"
    tags = api("/api/tags", {})
    installed = {str(row.get("name") or row.get("model") or "") for row in tags.get("models", []) if isinstance(row, dict)}
    if alias in installed:
        alias_details = api("/api/show", {"model": alias})
        alias_match = re.search(r"(?im)^\s*num_ctx\s+(\d+)\s*$", str(alias_details.get("parameters") or ""))
        if alias_match and int(alias_match.group(1)) == int(context_tokens):
            return alias, False
        raise RuntimeError("A colliding Ariadne temporary model profile has a different context budget.")

    api("/api/create", {
        "model": alias, "from": model,
        "parameters": {"num_ctx": int(context_tokens)}, "stream": False,
    })
    alias_details = api("/api/show", {"model": alias})
    alias_match = re.search(r"(?im)^\s*num_ctx\s+(\d+)\s*$", str(alias_details.get("parameters") or ""))
    if not alias_match or int(alias_match.group(1)) != int(context_tokens):
        raise RuntimeError("Ollama did not confirm the temporary model's configured context budget.")
    return alias, True


def delete_context_model_profile(model: str, endpoint: str = DEFAULT_ENDPOINT) -> None:
    parsed = urlsplit(endpoint)
    if parsed.scheme != "http" or parsed.hostname not in {"127.0.0.1", "localhost", "::1"}:
        raise RuntimeError("Temporary model profile cleanup requires Ariadne's local Ollama endpoint.")
    request = Request(
        endpoint.rstrip("/") + "/api/delete",
        data=json.dumps({"model": model}, separators=(",", ":")).encode("utf-8"),
        headers={"Content-Type": "application/json"}, method="DELETE",
    )
    with urlopen(request, timeout=30) as response:
        if response.status not in (200, 204):
            raise RuntimeError(f"Ollama refused temporary profile cleanup (HTTP {response.status}).")


def coding_run_result(run_id: str) -> dict[str, Any] | None:
    if not re.fullmatch(r"[a-f0-9]{32}", str(run_id or "")):
        raise ValueError("Invalid coding run ID.")
    with _RUN_LOCK:
        result = _RUN_RESULTS.get(run_id)
    if result is not None:
        return result
    result_path = (RESULT_ROOT / f"{run_id}.json").resolve()
    legacy_path = (EVIDENCE_ROOT / f"{run_id}.json").resolve()
    if not _within_root(result_path, RESULT_ROOT) or not _within_root(legacy_path, EVIDENCE_ROOT):
        raise ValueError("Coding result path escaped its result directory.")
    path = result_path if result_path.is_file() else legacy_path
    try:
        value = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return None
    except (OSError, ValueError, json.JSONDecodeError) as exc:
        raise ValueError(f"Coding result could not be read: {exc}") from exc
    if not isinstance(value, dict) or value.get("run_id") != run_id:
        raise ValueError("Coding result record is invalid.")
    return value


def record_coding_verification(run_id: str, report: dict[str, Any]) -> dict[str, Any]:
    result = coding_run_result(run_id)
    if result is None:
        raise FileNotFoundError("Coding job has not produced its final result yet.")
    if not isinstance(report, dict) or len(json.dumps(report, ensure_ascii=False)) > 500_000:
        raise ValueError("Interactive verification report is invalid or too large.")
    if not isinstance(report.get("passed"), bool) or not isinstance(report.get("usable"), bool):
        raise ValueError("Interactive verification must include boolean passed and usable values.")
    actions = report.get("actions", [])
    errors = report.get("errors", [])
    if not isinstance(actions, list) or len(actions) > 100 or not isinstance(errors, list) or len(errors) > 100:
        raise ValueError("Interactive verification evidence exceeds its bounds.")
    if any(not isinstance(item, dict) or not isinstance(item.get("changed"), bool) for item in actions):
        raise ValueError("Interactive verification actions are malformed.")
    if any(not isinstance(item, str) for item in errors):
        raise ValueError("Interactive verification errors must be text.")
    report = {**report, "passed": report.get("passed") is True and report.get("usable") is True and not errors}
    result = {**result, "verification": report}
    _write_json_record(RESULT_ROOT / f"{run_id}.json", result)
    _write_json_record(EVIDENCE_ROOT / f"{run_id}.json", result)
    with _RUN_LOCK:
        _RUN_RESULTS[run_id] = result
    return result


def _coding_workspace(run_id: str) -> Path:
    if not re.fullmatch(r"[a-f0-9]{32}", str(run_id or "")):
        raise ValueError("Invalid coding run ID.")
    with _RUN_LOCK:
        workspace = _RUN_WORKSPACES.get(run_id)
    if workspace is None:
        result = coding_run_result(run_id)
        if result is None:
            raise FileNotFoundError("Coding workspace is not available yet.")
        workspace = Path(str(result.get("workspace") or "")).resolve()
    workspace = workspace.resolve()
    if workspace == WORKSPACE_ROOT or _within_root(workspace, RESULT_ROOT) or not _within_root(workspace, WORKSPACE_ROOT) or not workspace.is_dir():
        raise ValueError("Coding workspace is outside Ariadne's coding workspace root.")
    return workspace


def _workspace_file(run_id: str, relative_path: str) -> tuple[Path, Path]:
    root = _coding_workspace(run_id)
    relative = str(relative_path or "").replace("\\", "/")
    candidate = Path(relative)
    if candidate.is_absolute() or any(part == ".." for part in relative.split("/")):
        raise ValueError("Workspace path must be relative and may not traverse upward.")
    target = (root / candidate).resolve()
    if not _within_root(target, root):
        raise ValueError("Workspace path escaped the assigned project.")
    return root, target


def inspect_coding_workspace(run_id: str, relative_path: str = "", *, read_file: bool = False) -> dict[str, Any]:
    root, target = _workspace_file(run_id, relative_path)
    relative = target.relative_to(root).as_posix()
    if target.is_dir():
        entries = []
        for child in sorted(target.iterdir(), key=lambda item: (not item.is_dir(), item.name.casefold())):
            if child.name.casefold() in {".git", ".qwen", "node_modules"}:
                continue
            resolved = child.resolve()
            if not _within_root(resolved, root):
                continue
            try:
                size = child.stat().st_size if child.is_file() else None
            except OSError:
                continue
            entries.append({
                "name": child.name,
                "path": resolved.relative_to(root).as_posix(),
                "kind": "directory" if child.is_dir() else "file",
                "size": size,
            })
            if len(entries) >= 500:
                break
        return {"ok": True, "run_id": run_id, "workspace": str(root), "path": relative, "entries": entries}
    if not target.is_file():
        raise FileNotFoundError("Workspace path was not found.")
    size = target.stat().st_size
    if size > 2_000_000:
        raise ValueError("Files above 2 MB are not shown in the Chat workspace viewer.")
    if not read_file:
        return {"ok": True, "run_id": run_id, "workspace": str(root), "path": relative,
                "kind": "file", "size": size}
    raw = target.read_bytes()
    try:
        content = raw.decode("utf-8-sig")
    except UnicodeDecodeError as exc:
        raise ValueError("This file is binary and cannot be shown as source text.") from exc
    limit = 1_000_000
    return {"ok": True, "run_id": run_id, "workspace": str(root), "path": relative,
            "kind": "file", "size": size, "content": content[:limit], "truncated": len(content) > limit}


def coding_preview_entry(run_id: str) -> tuple[Path, str]:
    root = _coding_workspace(run_id)
    for candidate in ("index.html", "index.htm", "dist/index.html", "public/index.html"):
        path = (root / candidate).resolve()
        if _within_root(path, root) and path.is_file():
            return root, candidate
    raise FileNotFoundError("No index.html, dist/index.html, or public/index.html is available to preview.")


def coding_preview_file(run_id: str, relative_path: str) -> tuple[Path, Path, bytes]:
    root, target = _workspace_file(run_id, relative_path)
    if target.is_dir():
        target = (target / "index.html").resolve()
    if not target.is_file():
        raise FileNotFoundError("Preview asset was not found.")
    if target.suffix.casefold() not in {".html", ".htm", ".css", ".js", ".mjs", ".json", ".svg", ".png", ".jpg", ".jpeg", ".gif", ".webp", ".ico", ".txt", ".wasm", ".woff", ".woff2", ".ttf", ".otf", ".mp3", ".mp4", ".webm"}:
        raise ValueError("This file type is not available in the browser preview.")
    if target.stat().st_size > 10_000_000:
        raise ValueError("Preview files above 10 MB are not served.")
    return root, target, target.read_bytes()


def _parse_transcript(stdout: str, stderr: str, exit_code: int | None) -> tuple[str, list[dict[str, Any]], list[dict[str, Any]], list[str], int, dict[str, Any], dict[str, Any], bool]:
    messages: Any = None
    try:
        messages = json.loads(stdout.strip())
    except (ValueError, TypeError, json.JSONDecodeError):
        # Qwen's stream-json format emits one JSON event per line.
        start = stdout.find("[{")
        if start >= 0:
            try:
                messages = json.loads(stdout[start:].strip())
            except (ValueError, TypeError, json.JSONDecodeError):
                messages = None
        if messages is None:
            streamed: list[dict[str, Any]] = []
            for line in stdout.splitlines():
                try:
                    event = json.loads(line)
                except (ValueError, TypeError, json.JSONDecodeError):
                    continue
                if isinstance(event, dict):
                    streamed.append(event)
            messages = streamed or None
    if not isinstance(messages, list):
        errors = [stderr.strip()] if stderr.strip() else []
        if exit_code not in (None, 0) and not errors:
            errors.append(f"Qwen Code exited with code {exit_code}.")
        missing_result = exit_code == 0
        if missing_result:
            errors.append("Qwen Code exited successfully without emitting its final result event.")
        return stdout.strip()[-12_000:], [], [], errors, 0, {}, {}, missing_result

    tool_calls: list[dict[str, Any]] = []
    errors: list[str] = [stderr.strip()[:4_000]] if stderr.strip() else []
    summary_parts: list[str] = []
    assistant_messages = 0
    model_usage: dict[str, Any] = {}
    usage: dict[str, Any] = {}
    final_result_error = False
    final_result_seen = False
    for message in messages:
        if not isinstance(message, dict):
            continue
        kind = str(message.get("type") or "")
        if kind == "assistant":
            assistant_messages += 1
            body = message.get("message", {})
            blocks = body.get("content", []) if isinstance(body, dict) else []
            if isinstance(blocks, list):
                for block in blocks:
                    if not isinstance(block, dict):
                        continue
                    if block.get("type") == "text" and isinstance(block.get("text"), str):
                        summary_parts.append(block["text"])
                    elif block.get("type") == "tool_use":
                        call_input = block.get("input", {})
                        call = {"id": block.get("id"), "name": block.get("name"),
                                "input": call_input if isinstance(call_input, (dict, list, str, int, float, bool)) else {}}
                        tool_calls.append(call)
                        if str(call.get("name") or "").casefold() in {"run_shell_command", "shell", "execute"}:
                            data = call.get("input") if isinstance(call.get("input"), dict) else {}
                            command = str(data.get("command") or "")
        elif kind == "user":
            body = message.get("message", {})
            blocks = body.get("content", []) if isinstance(body, dict) else []
            if isinstance(blocks, list):
                for block in blocks:
                    if isinstance(block, dict) and block.get("type") == "tool_result":
                        if block.get("is_error"):
                            errors.append(str(block.get("content") or "Tool call failed.")[:2_000])
                        tool_use_id = block.get("tool_use_id")
                        for call in reversed(tool_calls):
                            if call.get("id") == tool_use_id:
                                call["result"] = block.get("content")
                                call["is_error"] = bool(block.get("is_error"))
                                break
        elif kind == "tool_result":
            # Qwen's OpenAI-compatible result content is a plain string, while
            # its canonical tool-result record carries structured execution
            # evidence (exitCode, outcome, cwd) in resultDisplay. Preserve it
            # so Ariadne can verify command runs without scraping display text.
            tool_result = message.get("toolCallResult", {})
            tool_use_id = tool_result.get("callId") if isinstance(tool_result, dict) else None
            for call in reversed(tool_calls):
                if call.get("id") == tool_use_id:
                    display = tool_result.get("resultDisplay")
                    if isinstance(display, dict):
                        call["result_display"] = display
                    status = tool_result.get("executionStatus")
                    if isinstance(status, str):
                        call["execution_status"] = status
                    break
        elif kind == "result":
            final_result_seen = True
            result = message.get("result")
            if isinstance(result, str) and result.strip():
                summary_parts.append(result)
            if message.get("is_error"):
                final_result_error = True
                errors.append(str(message.get("error") or "Qwen Code reported an unsuccessful result.")[:2_000])
            if isinstance(message.get("usage"), dict):
                usage = message["usage"]
            if isinstance(message.get("modelUsage"), dict):
                model_usage = message["modelUsage"]
    summary = "\n".join(dict.fromkeys(part.strip() for part in summary_parts if part.strip()))[-12_000:]
    if exit_code not in (None, 0):
        errors.append(f"Qwen Code exited with code {exit_code}.")
    elif exit_code == 0 and not final_result_seen:
        final_result_error = True
        errors.append("Qwen Code exited successfully without emitting its final result event.")
    tests = _extract_test_receipts(tool_calls)
    return summary, tool_calls, tests, errors, assistant_messages, usage, model_usage, final_result_error


_TEST_COMMAND_RE = re.compile(
    r"(?:^|[\s/\\\"'._-])(?:test|tests|pytest|unittest|py_compile|verify|check|spec|solv(?:e|ability))(?:$|[\s/\\\"'._-])|"
    r"\b(?:cargo\s+(?:test|check)|npm\s+(?:run\s+)?(?:test|check)|vitest|jest|go\s+test|mvn\s+test)\b|"
    r"\bnode\s+--(?:check|test)\b",
    re.IGNORECASE,
)


def _extract_test_receipts(tool_calls: list[dict[str, Any]],
                           workspace: str | Path | None = None) -> list[dict[str, Any]]:
    """Derive test/verification outcomes from structured exit codes and output."""
    tests: list[dict[str, Any]] = []
    ws_posix = str(workspace).replace("\\", "/").rstrip("/") if workspace else ""
    ws_root_posix = str(WORKSPACE_ROOT).replace("\\", "/").rstrip("/")
    for call in tool_calls:
        if str(call.get("name") or "").casefold() not in {"run_shell_command", "shell", "execute"}:
            continue
        data = call.get("input") if isinstance(call.get("input"), dict) else {}
        command = str(data.get("command") or "")
        match_subject = command.replace("\\", "/")
        for prefix in (ws_posix, ws_root_posix):
            if prefix:
                match_subject = re.sub(re.escape(prefix) + r"/?", "", match_subject, flags=re.IGNORECASE)
        if not _TEST_COMMAND_RE.search(match_subject):
            continue
        raw = call.get("result")
        captured = raw if isinstance(raw, str) else json.dumps(raw, ensure_ascii=False) if raw is not None else ""
        display = call.get("result_display") or call.get("resultDisplay")
        exit_code = display.get("exitCode") if isinstance(display, dict) and isinstance(display.get("exitCode"), int) and not isinstance(display.get("exitCode"), bool) else None
        if exit_code is None:
            match = re.search(r"(?:exit(?:ed)?(?: with)? (?:code|status)\s*[:=]?\s*)(\d+)", captured, re.IGNORECASE)
            if match:
                exit_code = int(match.group(1))
        if call.get("is_error") or (exit_code is not None and exit_code != 0) or re.search(
            r"(?:exit(?:ed)?(?: with)? (?:code|status)\s*[:=]?\s*[1-9]|\btests? failed\b|\b[1-9]\d*\s+tests?\s+failed\b|\bfailed\s*:\s*[1-9]\d*|\bsome tests failed\b|\bAssertionError\b|\bFAIL:\b)",
            captured, re.IGNORECASE,
        ):
            outcome = "failed"
        elif exit_code == 0 or re.search(
            r"(?:exit(?:ed)?(?: with)? (?:code|status)\s*[:=]?\s*0|\bpassed\b|\btests? passed\b|\b0 failures?\b|\bOK\b)",
            captured, re.IGNORECASE,
        ):
            outcome = "passed"
        elif call.get("result") is not None:
            outcome = "result captured"
        else:
            outcome = "command issued; result not captured"
        tests.append({"command": command, "result": outcome, "exit_code": exit_code, "output": captured[-2_000:]})
    return tests


def _shell_execution_receipts(tool_calls: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Keep command and exit evidence from Qwen Code shell tool results."""
    receipts: list[dict[str, Any]] = []
    for call in tool_calls:
        if str(call.get("name") or "").casefold() not in {"run_shell_command", "shell", "execute"}:
            continue
        data = call.get("input") if isinstance(call.get("input"), dict) else {}
        command = str(data.get("command") or "").strip()
        if not command:
            continue
        raw = call.get("result")
        if isinstance(raw, str):
            output = raw
        elif isinstance(raw, list):
            output = "\n".join(
                str(item.get("text") or item.get("content") or "")
                if isinstance(item, dict) else str(item)
                for item in raw
            )
        elif isinstance(raw, dict):
            output = str(raw.get("output") or raw.get("stdout") or raw.get("content") or json.dumps(raw, ensure_ascii=False))
        else:
            output = "" if raw is None else str(raw)
        exit_code = None
        display = call.get("result_display")
        if isinstance(display, dict):
            candidate = display.get("exitCode")
            if isinstance(candidate, int) and not isinstance(candidate, bool):
                exit_code = candidate
        if isinstance(raw, dict):
            candidate = next((raw[key] for key in ("exit_code", "exitCode", "returncode") if key in raw), None)
            if isinstance(candidate, int) and not isinstance(candidate, bool):
                exit_code = candidate
        if exit_code is None:
            match = re.search(r"(?:exit(?:ed)?(?: with)? (?:code|status)\s*[:=]?\s*)(\d+)", output, re.IGNORECASE)
            if match:
                exit_code = int(match.group(1))
        failed = bool(call.get("is_error")) or (exit_code is not None and exit_code != 0)
        if not output and isinstance(display, dict):
            output = str(display.get("output") or display.get("text") or "")
        receipts.append({
            "command": command,
            "exit_code": exit_code,
            "result": "failed" if failed else "passed" if exit_code == 0 else "unverified",
            "output": output[-4_000:],
        })
    return receipts


def _enrich_tool_calls_from_qwen_runtime(tool_calls: list[dict[str, Any]], runtime_dir: Path) -> None:
    """Attach Qwen's structured tool-result metadata to the streamed calls."""
    calls = {str(call.get("id")): call for call in tool_calls if call.get("id")}
    if not calls or not _within_root(runtime_dir, QWEN_SESSION_ROOT) or not runtime_dir.is_dir():
        return
    for transcript in runtime_dir.rglob("*.jsonl"):
        try:
            if transcript.stat().st_size > 25_000_000:
                continue
            for line in transcript.read_text(encoding="utf-8").splitlines():
                try:
                    event = json.loads(line)
                except (ValueError, json.JSONDecodeError):
                    continue
                if not isinstance(event, dict) or event.get("type") != "tool_result":
                    continue
                record = event.get("toolCallResult")
                if not isinstance(record, dict):
                    continue
                call = calls.get(str(record.get("callId") or ""))
                if call is None:
                    continue
                display = record.get("resultDisplay")
                if isinstance(display, dict):
                    call["result_display"] = display
                status = record.get("executionStatus")
                if isinstance(status, str):
                    call["execution_status"] = status
        except OSError:
            continue


def _normalize_test_command(command: str, workspace: str | Path | None = None) -> str:
    """Canonicalize a verification command so resolved retries match initial runs."""
    normalized = str(command or "").strip().replace("\\", "/")
    if workspace:
        ws_posix = str(workspace).replace("\\", "/").rstrip("/")
        if ws_posix:
            normalized = re.sub(re.escape(ws_posix) + r"/?", "", normalized, flags=re.IGNORECASE)
    normalized = re.sub(
        r'(?:^|(?<=[&\s|]))"?(?:[a-z]:/[^"\n]+/|/[^"\n]+/)?(python(?:3(?:\.\d+)?)?|node)(?:\.exe)?"?',
        r"\1",
        normalized,
        flags=re.IGNORECASE,
    )
    normalized = normalized.replace('"', "").replace("'", "")
    return re.sub(r"\s+", " ", normalized).strip().casefold()


def _is_broad_test_suite_command(command: str) -> bool:
    cleaned = _normalize_test_command(command)
    return bool(re.search(
        r"(?:^|\s)(?:pytest|unittest(?:\s+discover)?|npm\s+(?:run\s+)?test|cargo\s+test|go\s+test)(?:\s+-[-\w]+|\s*$)+$",
        cleaned,
    ))


def _unresolved_failed_tests(tests: list[dict[str, Any]], workspace: str | Path | None = None) -> list[dict[str, Any]]:
    """Return failing test commands that were not later re-run and passed."""
    unresolved: list[dict[str, Any]] = []
    for idx, item in enumerate(tests):
        if item.get("result") != "failed":
            continue
        failed_norm = _normalize_test_command(str(item.get("command") or ""), workspace)
        output_folded = str(item.get("output") or "").casefold()
        validation_only = (
            item.get("exit_code") is None
            and (
                "directory must be an absolute path" in output_folded
                or "qwen code tool rejected:" in output_folded
            )
        )
        resolved = False
        candidates = tests if validation_only else tests[idx + 1:]
        for later in candidates:
            if later.get("result") != "passed":
                continue
            later_cmd = str(later.get("command") or "")
            if _normalize_test_command(later_cmd, workspace) == failed_norm:
                resolved = True
                break
            if validation_only or _is_broad_test_suite_command(later_cmd):
                resolved = True
                break
        if not resolved:
            unresolved.append(item)
    return unresolved


def _read_verified_changed_files(tool_calls: list[dict[str, Any]], changed_files: list[str],
                                 workspace: str | Path | None = None) -> bool:
    if not changed_files or not tool_calls:
        return False
    ws_posix = str(workspace).replace("\\", "/").rstrip("/") if workspace else ""
    read_paths: set[str] = set()
    for call in tool_calls:
        if str(call.get("name") or "").casefold() != "read_file" or call.get("is_error"):
            continue
        data = call.get("input") if isinstance(call.get("input"), dict) else {}
        raw_path = str(data.get("file_path") or data.get("path") or data.get("absolute_path") or "").replace("\\", "/")
        if ws_posix and raw_path.casefold().startswith(ws_posix.casefold() + "/"):
            raw_path = raw_path[len(ws_posix) + 1:]
        if raw_path:
            read_paths.add(raw_path.lstrip("./").casefold())
    return bool(read_paths) and any(
        path.replace("\\", "/").lstrip("./").casefold() in read_paths for path in changed_files
    )


def _is_syntax_only_check(command: str) -> bool:
    """Return True when a shell command only parses/compiles syntax without running tests."""
    normalized = _normalize_test_command(command)
    if not normalized:
        return False
    segments = [seg.strip() for seg in re.split(r"\s*(?:&&|;)\s*", normalized) if seg.strip()]
    if not segments:
        return False
    for seg in segments:
        if re.match(r"^(?:node\s+--check\b|python(?:3(?:\.\d+)?)?\s+-m\s+py_compile\b)", seg):
            continue
        return False
    return True


_JS_MODULE_EXTENSIONS = {".js", ".mjs", ".cjs"}
_TEST_FILE_NAME_RE = re.compile(r"(?:^|[._-])(?:test|tests|spec|solv(?:e|ability))(?:[._-]|$)", re.IGNORECASE)
_LOCAL_JS_IMPORT_RE = re.compile(
    r"""(?:import\s+(?:[\s\S]{0,200}?\sfrom\s+)?|import\s*\(\s*|require\s*\(\s*|createRequire\s*\([^)]*\)\s*\(\s*)['"]\.{1,2}/[^'"]+['"]"""
)


def _non_behavioral_test_errors(workspace: str | Path | None, changed_files: list[str]) -> list[str]:
    """Flag JS test scripts that inspect source text without importing workspace code modules."""
    if not workspace:
        return []
    ws_path = Path(workspace)
    if not ws_path.is_dir():
        return []
    app_modules = [
        rel for rel in changed_files
        if Path(rel).suffix.casefold() in _JS_MODULE_EXTENSIONS and not _TEST_FILE_NAME_RE.search(Path(rel).stem)
    ]
    if not app_modules:
        return []
    errors: list[str] = []
    for rel in changed_files:
        path_obj = Path(rel)
        if path_obj.suffix.casefold() not in _JS_MODULE_EXTENSIONS:
            continue
        if not _TEST_FILE_NAME_RE.search(path_obj.stem):
            continue
        target = ws_path / path_obj
        try:
            text = target.read_text(encoding="utf-8", errors="replace")
        except OSError:
            continue
        if not text.strip():
            continue
        if not _LOCAL_JS_IMPORT_RE.search(text):
            errors.append(
                f"Test file '{rel}' does not import/require any workspace JS module (found source modules: "
                f"{', '.join(app_modules[:5])}); export real classes/functions with `if (typeof module !== 'undefined' && module.exports)` "
                "or ES `export`, guard `document`/`window` checks so they run in Node, and test live instances instead of scanning source text."
            )
    return errors


def _task_evidence_errors(task: str, changed_files: list[str], tests: list[dict[str, Any]],
                          executions: list[dict[str, Any]], *,
                          tool_calls: list[dict[str, Any]] | None = None,
                          workspace: str | Path | None = None) -> list[str]:
    """Fail closed when a requested change or verification has no execution proof."""
    errors: list[str] = _unresolved_tool_rejection_errors(tool_calls or [])
    if re.search(r"\b(?:create|build|implement|develop|modify|change|edit|fix|repair|add|write)\b", task, re.IGNORECASE) and not changed_files:
        errors.append("The task requested code changes, but no changed files were recorded.")
    requests_shell = bool(re.search(
        r"\b(?:run|execute|launch|compile|pytest|unittest|vitest|jest)\b", task, re.IGNORECASE
    ))
    requests_verify = bool(re.search(r"\b(?:verify|check|test|tests)\b", task, re.IGNORECASE))
    code_changed = any(
        Path(path).suffix.casefold() in {".py", ".js", ".mjs", ".cjs", ".ts", ".tsx", ".jsx", ".rs", ".go", ".html", ".htm"}
        for path in changed_files
    )
    read_inspection_only = (
        not requests_shell
        and not code_changed
        and bool(re.search(r"\b(?:inspect|read_file|contents?)\b", task, re.IGNORECASE))
        and _read_verified_changed_files(tool_calls or [], changed_files, workspace=workspace)
    )
    if (requests_shell or (requests_verify and not read_inspection_only)) and not any(
        item.get("result") == "passed" for item in executions
    ):
        errors.append("The task requested execution or verification, but no shell result with exit code 0 was recorded.")
    if _unresolved_failed_tests(tests, workspace=workspace):
        errors.append("One or more verification test commands failed.")
    elif re.search(r"\b(?:tests?|testing|pytest|unittest|vitest|jest)\b", task, re.IGNORECASE) and not any(
        item.get("result") == "passed" and not _is_syntax_only_check(str(item.get("command") or ""))
        for item in tests
    ):
        errors.append("The task requested tests, but no passing test command (beyond syntax-only checks) was recorded.")
    if re.search(r"\b(?:tests?|testing|pytest|unittest|vitest|jest)\b", task, re.IGNORECASE):
        errors.extend(_non_behavioral_test_errors(workspace, changed_files))
    return errors


def _unresolved_tool_rejection_errors(tool_calls: list[dict[str, Any]]) -> list[str]:
    """Turn repeated guard denials into actionable repair work, not silent success."""
    streak: list[dict[str, Any]] = []
    for call in tool_calls:
        rejected = call.get("is_error") and "qwen code tool rejected:" in str(call.get("result") or "").casefold()
        if rejected:
            streak.append(call)
        else:
            streak = []
    if len(streak) < 2 or len({str(call.get("name") or "").casefold() for call in streak}) != 1:
        return []
    name = str(streak[-1].get("name") or "tool")
    reasons = list(dict.fromkeys(str(call.get("result") or "").strip()[:500] for call in streak[-3:]))
    return ["Qwen Code repeated " + name + " tool rejections without adapting. Use the guard feedback and change the tool input before retrying: "
            + " | ".join(reason for reason in reasons if reason)]


def _stop_child_tree(process: subprocess.Popen) -> None:
    if process.poll() is not None:
        return
    subprocess.run(
        ["taskkill.exe", "/PID", str(process.pid), "/T", "/F"],
        capture_output=True, text=True, timeout=10, check=False,
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
    )
    try:
        process.wait(timeout=8)
    except subprocess.TimeoutExpired:
        process.kill()
        process.wait(timeout=3)


DEFAULT_VERIFICATION_PASSES = max(1, int(os.environ.get("ARIADNE_CODING_MAX_PASSES", "5")))
EXCLUDED_QWEN_TOOLS = (
    "agent,cron_create,cron_delete,cron_list,enter_worktree,exit_worktree,"
    "get_goal,list_agents,loop_wakeup,manage_memory,monitor,notebook_edit,"
    "read_mcp_resource,record_artifact,report_findings,search_memory,"
    "send_message,skill,task_stop,tool_call,tool_search,update_goal,"
    "web_fetch,zoom_image"
)


def _merge_usage_totals(total: dict[str, Any], addition: dict[str, Any]) -> dict[str, Any]:
    """Sum numeric token/usage counters across coding passes."""
    merged = dict(total)
    for key, value in (addition or {}).items():
        if isinstance(value, bool):
            continue
        if isinstance(value, (int, float)):
            prev = merged.get(key, 0)
            merged[key] = (prev if isinstance(prev, (int, float)) and not isinstance(prev, bool) else 0) + value
        elif key not in merged:
            merged[key] = value
    return merged


def _detect_text_repetition(buffer: str) -> bool:
    """Return True when a single assistant text stream enters a long verbatim loop."""
    if len(buffer) < 8_000:
        return False
    tail = buffer[-3_000:]
    probe = tail[-64:].strip()
    if len(probe) >= 24 and tail.count(probe) >= 8:
        return True
    lines = [line.strip() for line in tail.splitlines() if len(line.strip()) >= 20]
    if len(lines) >= 16:
        sample = lines[-1]
        if lines.count(sample) >= 8:
            return True
    return False


def _build_coding_prompt(
    task: str,
    *,
    workspace_path: Path,
    python_path: Path,
    node_path: Path,
    model: str,
    context_tokens: int,
    has_existing_files: bool,
    all_constraints: list[str],
) -> str:
    """Build the primary coding prompt with Windows workspace and verification rules."""
    default_constraints = [
        "Keep all project reads, writes, generated files, and commands inside the assigned workspace.",
        "Plan the file structure and key design invariants concisely, then implement complete files without placeholders or stubs.",
        "For multi-file apps or frontend projects, split logic into small focused modules (for example config, state, core logic, and UI/renderer) instead of large monolithic inline scripts.",
        "Write automated unit/integration/behavioral tests or verification scripts covering all requested functionality, run them, fix any failures, and rerun until passing.",
        "Do not delete unrelated files or access other repositories.",
    ]
    if has_existing_files:
        default_constraints.insert(1, "Inspect existing workspace files before editing.")
    task_intro = (
        "Ariadne coding task. The assigned workspace is empty; plan, create the requested files, write and run tests/verification, fix any issues, and verify completion.\n\n"
        if not has_existing_files else
        "Ariadne coding task. Inspect the assigned workspace, implement the requested change or fix, run tests/verification, fix any failures, and verify completion.\n\n"
    )
    return (
        task_intro
        + f"Task:\n{task}\n\n"
        f"Assigned Windows workspace root: {workspace_path}\n"
        f"Verified Python interpreter: \"{python_path}\"\n"
        f"Verified Node.js runtime: \"{node_path}\"\n"
        "Qwen Code is running directly on Windows in this workspace. For file tools (`read_file`, "
        "`write_file`, `edit`), use an absolute Windows path beginning with this exact root. For "
        "`run_shell_command`, use relative script paths from this workspace and either omit `directory` "
        f"or set `directory` to this exact absolute Windows path (`{workspace_path}`) — NEVER pass `\".\"` or a relative `directory`. "
        "NEVER run `mkdir`, `dir`, `ls`, or `tree` in `run_shell_command` (`write_file` creates subdirectories automatically, and `glob` lists files). "
        "Allowed verification commands include:\n"
        f"- `\"{python_path}\" <script.py>` or `\"{python_path}\" -m unittest` / `-m pytest` / `-m py_compile <file.py>`\n"
        f"- `\"{node_path}\" --check <file.js>` or `\"{node_path}\" <test.js>` or `\"{node_path}\" --test`\n"
        "Never use virtual POSIX paths such as `/workspace/...`.\n"
        "Verify core modules incrementally with `node --check` or `python -m py_compile` and headless tests BEFORE wiring large UI/HTML files; "
        "keep individual files modular and compact (under ~350 lines / ~12 KB each; put CSS in `styles.css` and keep `index.html` concise under ~120 lines); "
        "when modifying existing files, inspect exact lines with `read_file` and use targeted `edit` rather than rewriting entire large files repeatedly. "
        "After writing or editing code, run BOTH syntax checks across your code files AND real automated behavioral tests via `run_shell_command` "
        "using the exact quoted Python/Node paths above (syntax checks like `node --check` or `py_compile` alone are not sufficient when tests are requested; ensure failing assertions exit non-zero). "
        "Do NOT use inline eval (`python -c`, `node -e`), heredocs (`<<`), `cd`, `npm list`, `head`, `type`, `echo`, `dir`, `ls`, shell redirection (`>`), pipes (`|`, `2>&1`), or `||` in `run_shell_command`; "
        "use `glob` to list workspace files, `read_file` to inspect files, and use only direct Python/Node script runs, `-m unittest`, `-m pytest`, `-m py_compile`, or `node --check` / `node <test.js>` / `node --test` (chained with `&&` if needed). "
        "For Node.js automated tests, use Node's built-in `node:test` (`node --test`) and `node:assert/strict` (or ONE unified `node <test.cjs>` / `node <test.mjs>` script that throws / exits non-zero on ANY failure — do NOT scatter multiple ad-hoc test scripts). ZERO external packages (`vitest`, `jest`, `mocha` are NOT installed). Export your actual classes/functions cleanly (`if (typeof module !== 'undefined' && module.exports) { ... }` with a `.cjs` test file calling `require('./app.js')`, OR ES `export` with a `.mjs` test file using `import` — NEVER call `require()` inside a `.mjs` file!). Execute real behavioral assertions against imported/required modules and live instances; NEVER scan source text with `fs.readFileSync` as a substitute for execution. "
        "For browser HTML/JS apps tested under Node.js: make core logic/state modules headless-capable by guarding ALL `document`, `window`, and `canvas` access inside constructors, init, update, and draw/render methods with `if (typeof document !== 'undefined') { ... }` (never remove live UI/DOM/canvas wiring in the browser); export classes/functions cleanly with `if (typeof module !== 'undefined' && module.exports) { ... }`; never reference `require`, `module`, or `process` unguarded in browser `<script>` files (check `typeof require === 'function'` first). "
        "For interactive browser apps, also verify via headless Node behavioral tests against your REAL exported modules that initial state is valid, requested controls/state transitions and CSS visibility rules (like `.hidden { display: none; }`) behave as specified, and edge cases/error states are handled properly. "
        "If your browser JS files use ES modules (`import`/`export`), test them under Node with a `.mjs` test file or dynamic `import()`, or ensure `index.html` and modules agree cleanly and pass both `node --check` and live Node execution tests. "
        "If any check fails, read the relevant code, fix the bug, and re-run tests until everything passes. "
        "Inspect the resulting files with `read_file` or `glob`. When done after your final tool result, "
        "ALWAYS write at least one plain sentence of visible assistant text outside thinking blocks summarizing what passed (thinking-only endings trigger retries).\n\n"
        f"Selected model: {model}\nQwen Code context window: {context_tokens} tokens.\n\n"
        "Constraints:\n- " + "\n- ".join([
            *default_constraints,
            "Perform actions with the registered Qwen Code tools, not prose or textual pseudo-calls such as [tool_call: ...].",
            "Use glob, grep_search, read_file, write_file, edit, and run_shell_command.",
            "Do not report success unless file changes and passing verification command results are present in your tool transcript.",
            *all_constraints,
        ])
    )


def _build_verification_followup_prompt(
    task: str,
    *,
    workspace_path: Path,
    python_path: Path,
    node_path: Path,
    model: str,
    context_tokens: int,
    workspace_files: list[str],
    evidence_errors: list[str],
    failed_tests: list[dict[str, Any]],
    pass_num: int,
    max_passes: int,
) -> str:
    """Build a focused verification and repair prompt for an incomplete coding workspace."""
    file_entries: list[str] = []
    for name in workspace_files[:40]:
        candidate = workspace_path / name
        if candidate.is_file():
            try:
                raw = candidate.read_text(encoding="utf-8", errors="replace")
                file_entries.append(f"- {name} ({len(raw):,} chars, {len(raw.splitlines())} lines)")
                continue
            except OSError:
                pass
        file_entries.append(f"- {name}")
    files_block = "\n".join(file_entries) or "- (inspect with glob)"
    gaps_block = "\n".join(f"- {err}" for err in evidence_errors[:8])
    failed_lines: list[str] = []
    for item in failed_tests[-4:]:
        cmd = str(item.get("command") or item.get("name") or "test").strip()
        raw_out = str(item.get("output") or "").strip().replace("\r\n", "\n")
        out = ("...\n" + raw_out[-1500:]) if len(raw_out) > 1500 else raw_out
        failed_lines.append(f"- `{cmd}`:\n{out or 'failed'}")
    failed_section = ("\nRecent failed checks:\n" + "\n".join(failed_lines) + "\n") if failed_lines else ""
    return (
        f"Ariadne coding verification and repair pass ({pass_num}/{max_passes}). "
        "The previous coding pass wrote files in the workspace below, but automated verification is incomplete or failed.\n\n"
        f"Remaining verification gaps to resolve:\n{gaps_block}\n"
        f"{failed_section}\n"
        f"Current workspace files:\n{files_block}\n\n"
        f"Original Task:\n{task}\n\n"
        f"Assigned Windows workspace root: {workspace_path}\n"
        f"Verified Python interpreter: \"{python_path}\"\n"
        f"Verified Node.js runtime: \"{node_path}\"\n"
        "Instructions for this verification & repair pass:\n"
        "1. Always invoke native tools (`glob`, `grep_search`, `read_file`, `edit`, `write_file`, `run_shell_command`) directly; NEVER narrate plans or pretend to write files in prose.\n"
        "2. CONTEXT BUDGET GUARDRAIL (32,768 tokens): DO NOT read multiple large files in parallel on Turn 1! For any file >8,000 chars (especially `index.html`, large source modules, CSS, or `README.md`), use `grep_search` or `read_file` with `offset` and `limit: 120` (start with exports/tail) so prompt tokens stay low and you have full headroom to write and run tests.\n"
        "3. Copy the exact workspace root below verbatim (`" + str(workspace_path) + "`) when passing `file_path` to file tools.\n"
        "4. Fix any bugs, missing exports, CSS visibility gaps (e.g. `.hidden { display: none; }`), missing controls, or placeholder stubs.\n"
        "5. Run syntax verification (`\"node.exe\" --check <file>` or `\"python.exe\" -m py_compile <file>` — NEVER append `2>&1`) AND execute ONE unified real behavioral test suite via `run_shell_command` (throw / `process.exit(1)` on any failure; `node --check` alone does NOT count).\n"
        "6. Fix every bug or failing assertion you uncover. Export real functions/classes (`if (typeof module !== 'undefined' && module.exports)` tested from a `.cjs` file using `require('./...')`, OR ES `export` tested from `.mjs` using `import` — NEVER use `require()` inside `.mjs` or `new Function(readFileSync(...))`), keep browser DOM access guarded with `typeof document !== 'undefined'`, and use built-in `node:test`/`node:assert/strict` (NO `vitest`/`jest`, NO source-text scanning).\n"
        "7. Do NOT use `cd`, `dir`, `ls`, `mkdir`, `npm list`, `head`, `type`, heredocs (`<<`), `python -c`, `node -e`, `echo`, pipes, or redirection (`2>&1`, `>`) in `run_shell_command`. Never pass `directory: \".\"`.\n"
        "8. End with a concise plain-text summary (outside thinking blocks) citing the exact passing commands only after all verification commands exit 0.\n\n"
        f"Selected model: {model} (context window: {context_tokens} tokens)."
    )


def _execute_qwen_pass(
    *,
    prompt: str,
    workspace_path: Path,
    pass_runtime_dir: Path,
    run_id: str,
    resolved_chat_id: str,
    resolved_turn_id: str,
    node_path: Path,
    model: str,
    context_tokens: int,
    started_monotonic: float,
    progress: Callable[[str, str], None] | None,
    cancel_requested: Callable[[], bool] | None,
) -> dict[str, Any]:
    """Launch one bounded Qwen Code CLI pass inside the active admission context."""
    pass_runtime_dir.mkdir(parents=True, exist_ok=True)
    command = [
        shutil.which("powershell.exe") or "powershell.exe", "-NoLogo", "-NoProfile",
        "-ExecutionPolicy", "Bypass", "-File", str(LAUNCHER),
        "-Workspace", str(workspace_path), "-WorkspaceRoot", str(WORKSPACE_ROOT),
        "-RuntimeDir", str(pass_runtime_dir),
        "-RunId", run_id,
        "-NodeExecutable", str(node_path),
        "-Prompt", prompt, "-Model", model,
        "-SystemPrompt", QWEN_SYSTEM_PROMPT,
        "-ExcludeTools", EXCLUDED_QWEN_TOOLS,
        "-ContextTokens", str(context_tokens), "-OutputFormat", "stream-json",
        "-IncludePartialMessages", "-Autonomous",
    ]
    if os.environ.get("ARIADNE_QWEN_DEBUG") == "1":
        command.append("-DebugMode")
    process: subprocess.Popen | None = None
    stdout = ""
    stderr = ""
    exit_code: int | None = None
    cancelled = False
    stdout_parts: list[str] = []
    stderr_parts: list[str] = []
    output_events: queue.Queue[tuple[str, str | None]] = queue.Queue()
    node_runtime: str | None = None
    child_started_at: str | None = None
    child_pid: int | None = None
    try:
        if cancel_requested and cancel_requested():
            cancelled = True
        else:
            child_environment = _qwen_process_environment()
            child_environment["ARIADNE_CODING_RUN_ID"] = run_id
            child_environment["ARIADNE_CHAT_ID"] = resolved_chat_id
            child_environment["ARIADNE_TURN_ID"] = resolved_turn_id
            child_environment["ARIADNE_CODING_PARENT_PID"] = str(os.getpid())
            node_runtime = str(node_path)
            process = subprocess.Popen(
                command, cwd=str(workspace_path), stdin=subprocess.DEVNULL,
                stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
                encoding="utf-8", errors="replace", bufsize=1,
                env=child_environment,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            )
            child_pid = process.pid
            child_started_at = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())

            def drain(stream: Any, name: str, parts: list[str]) -> None:
                try:
                    for line in iter(stream.readline, ""):
                        parts.append(line)
                        output_events.put((name, line))
                finally:
                    output_events.put((name, None))

            readers = [
                threading.Thread(target=drain, args=(process.stdout, "stdout", stdout_parts), daemon=True),
                threading.Thread(target=drain, args=(process.stderr, "stderr", stderr_parts), daemon=True),
            ]
            for reader in readers:
                reader.start()

            last_agent_progress = time.monotonic()
            last_client_heartbeat = last_agent_progress
            timed_out_reason = ""
            streamed_text_buffer = ""
            while process.poll() is None:
                now = time.monotonic()
                if cancel_requested and cancel_requested():
                    cancelled = True
                    _stop_child_tree(process)
                    break
                if now - last_agent_progress >= DEFAULT_IDLE_WATCHDOG_SECONDS:
                    timed_out_reason = f"IDLE_WATCHDOG: No Qwen Code output for {DEFAULT_IDLE_WATCHDOG_SECONDS}s."
                    _stop_child_tree(process)
                    break
                if now - started_monotonic >= DEFAULT_MAX_RUN_SECONDS:
                    timed_out_reason = f"MAX_RUN_SECONDS: Coding run exceeded {DEFAULT_MAX_RUN_SECONDS}s bound."
                    _stop_child_tree(process)
                    break
                try:
                    stream_name, line = output_events.get(timeout=PROCESS_POLL_INTERVAL_SECONDS)
                    if line is not None:
                        last_agent_progress = time.monotonic()
                        if stream_name == "stdout" and line.lstrip().startswith("{"):
                            try:
                                event_obj = json.loads(line)
                            except json.JSONDecodeError:
                                event_obj = None
                            if isinstance(event_obj, dict) and event_obj.get("type") == "stream_event":
                                inner = event_obj.get("event") if isinstance(event_obj.get("event"), dict) else {}
                                inner_type = inner.get("type")
                                if inner_type in {"message_start", "content_block_start", "content_block_stop"}:
                                    streamed_text_buffer = ""
                                elif inner_type == "content_block_delta":
                                    delta = inner.get("delta") if isinstance(inner.get("delta"), dict) else {}
                                    if delta.get("type") == "text_delta":
                                        streamed_text_buffer = (streamed_text_buffer + str(delta.get("text") or ""))[-12_000:]
                                        if _detect_text_repetition(streamed_text_buffer):
                                            timed_out_reason = "REPETITION_LOOP: Detected stuck repetitive assistant text stream."
                                            _stop_child_tree(process)
                                            break
                        if progress:
                            progress("output", json.dumps({"stream": stream_name, "line": line[-32_000:]}, ensure_ascii=False))
                except queue.Empty:
                    pass
                now = time.monotonic()
                if progress and now - last_client_heartbeat >= CLIENT_HEARTBEAT_INTERVAL_SECONDS:
                    elapsed = int(now - started_monotonic)
                    quiet = int(now - last_agent_progress)
                    progress("running", f"Qwen Code is working in {workspace_path.name}; {elapsed}s elapsed, {quiet}s since last model/tool event.")
                    last_client_heartbeat = now
            exit_code = process.wait()
            for reader in readers:
                reader.join(timeout=5)
            stdout = "".join(stdout_parts)
            stderr = "".join(stderr_parts)
            if timed_out_reason:
                stderr = (stderr + "\n" + timed_out_reason).strip()
                exit_code = None
    except Exception as exc:
        if process is not None and process.poll() is None:
            _stop_child_tree(process)
            process.wait()
        stdout = "".join(stdout_parts)
        stderr = "".join(stderr_parts) + f"\n{type(exc).__name__}: {exc}"
        exit_code = None

    summary, tool_calls, tests, errors, model_calls, usage, model_usage, final_result_error = _parse_transcript(
        stdout or "", stderr or "", exit_code
    )
    provider_diagnostics = _qwen_attempt_diagnostics(pass_runtime_dir, stdout or "", stderr or "")
    _enrich_tool_calls_from_qwen_runtime(tool_calls, pass_runtime_dir)
    tests = _extract_test_receipts(tool_calls, workspace=workspace_path)
    executions = _shell_execution_receipts(tool_calls)
    lifecycle = _worker_lifecycle(pass_runtime_dir)
    node_started = next((item for item in reversed(lifecycle)
                         if item.get("phase") == "qwen-cli-child-started"), None)
    if node_started is None:
        node_started = next((item for item in reversed(lifecycle)
                             if item.get("phase") == "qwen-node-started"), {})
    node_exited = next((item for item in reversed(lifecycle)
                        if item.get("phase") == "qwen-cli-child-exited"), None)
    if node_exited is None:
        node_exited = next((item for item in reversed(lifecycle)
                            if item.get("phase") == "qwen-cli-exited"), {})
    no_progress_error = bool(final_result_error and any("without visible progress" in err for err in errors))
    return {
        "runtime_dir": pass_runtime_dir,
        "summary": summary,
        "tool_calls": tool_calls,
        "tests": tests,
        "executions": executions,
        "errors": errors,
        "model_calls": model_calls,
        "usage": usage,
        "model_usage": model_usage,
        "provider_diagnostics": provider_diagnostics,
        "final_result_error": final_result_error,
        "no_progress_error": no_progress_error,
        "exit_code": exit_code,
        "cancelled": cancelled,
        "repetition_loop": timed_out_reason.startswith("REPETITION_LOOP:") if 'timed_out_reason' in locals() else False,
        "stdout": stdout,
        "stderr": stderr,
        "node_runtime": node_runtime,
        "child_pid": child_pid,
        "child_started_at": child_started_at,
        "relay_pid": next((item.get("relay_pid") for item in reversed(lifecycle)
                           if item.get("phase") == "qwen-relay-started"), None),
        "node_started": node_started or {},
        "node_exited": node_exited or {},
    }


def run_qwen_code_task(
    task: str,
    *,
    workspace: str | Path | None = None,
    model: str = DEFAULT_MODEL,
    context_tokens: int = DEFAULT_CONTEXT_TOKENS,
    constraints: list[str] | tuple[str, ...] | None = None,
    resource_admission: Callable[[], Any] | None = None,
    progress: Callable[[str, str], None] | None = None,
    cancel_requested: Callable[[], bool] | None = None,
    chat_id: str | None = None,
    turn_id: str | None = None,
    max_verification_passes: int = DEFAULT_VERIFICATION_PASSES,
) -> dict[str, Any]:
    """Run Qwen Code until it finishes, is cancelled, or stops making progress."""
    started = time.monotonic()
    run_id = uuid.uuid4().hex
    resolved_chat_id = str(chat_id if chat_id is not None else os.environ.get("ARIADNE_CHAT_ID", ""))
    resolved_turn_id = str(turn_id if turn_id is not None else os.environ.get("ARIADNE_TURN_ID", ""))
    task = str(task or "").strip()
    model = str(model or DEFAULT_MODEL).strip()
    if not task:
        raise ValueError("Coding task must not be empty.")
    if len(task) > 16_000:
        raise ValueError("Keep a coding task below 16,000 characters.")
    if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._:/-]{0,180}", model):
        raise ValueError("Model name contains unsupported characters.")
    context_tokens = int(context_tokens)
    if not 1_024 <= context_tokens <= MAX_CONTEXT_TOKENS:
        raise ValueError(f"context_tokens must be between 1024 and {MAX_CONTEXT_TOKENS}.")
    max_passes = max(1, int(max_verification_passes))
    WORKSPACE_ROOT.mkdir(parents=True, exist_ok=True)
    if workspace is None or not str(workspace).strip():
        workspace_path = WORKSPACE_ROOT / f"chat-{run_id[:8]}"
    else:
        workspace_path = Path(workspace).expanduser()
        if not workspace_path.is_absolute():
            workspace_path = WORKSPACE_ROOT / workspace_path
    workspace_path = workspace_path.resolve()
    if not _within_root(workspace_path, WORKSPACE_ROOT):
        raise ValueError(f"Coding workspace must be under {WORKSPACE_ROOT}.")
    if workspace_path == WORKSPACE_ROOT:
        raise ValueError("Coding tasks require a dedicated child workspace, not the workspace root itself.")
    if _within_root(workspace_path, RESULT_ROOT):
        raise ValueError("The reserved Ariadne result directory cannot be used as a coding project workspace.")
    session_runtime_dir = (QWEN_SESSION_ROOT / run_id).resolve()
    if not _within_root(session_runtime_dir, QWEN_SESSION_ROOT):
        raise ValueError("Qwen session runtime escaped its isolated runtime directory.")
    if not LAUNCHER.is_file():
        raise RuntimeError(f"Installed Qwen Code launcher is missing: {LAUNCHER}")
    workspace_path.mkdir(parents=True, exist_ok=True)
    with _RUN_LOCK:
        _RUN_WORKSPACES[run_id] = workspace_path
    running_record = {
        "run_id": run_id,
        "chat_id": resolved_chat_id,
        "turn_id": resolved_turn_id,
        "status": "RUNNING",
        "workspace": str(workspace_path),
        "model": model,
        "context_tokens": context_tokens,
        "started_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        "changed_files": [],
        "tests": [],
        "executions": [],
        "errors": [],
        "summary": "Coding task is running.",
    }
    _write_json_record(RESULT_ROOT / f"{run_id}.json", running_record)
    _write_json_record(EVIDENCE_ROOT / f"{run_id}.json", running_record)
    with _RUN_LOCK:
        _RUN_RESULTS[run_id] = running_record
    if progress:
        progress("started", json.dumps({"run_id": run_id, "workspace": str(workspace_path), "model": model,
                                         "context_tokens": context_tokens}, ensure_ascii=False))

    baseline = _file_hashes(workspace_path)
    all_constraints = [str(item).strip()[:1_000] for item in (constraints or []) if str(item).strip()]
    node_path = _resolve_qwen_node()
    python_path = Path(sys.executable).resolve()
    prompt = _build_coding_prompt(
        task,
        workspace_path=workspace_path,
        python_path=python_path,
        node_path=node_path,
        model=model,
        context_tokens=context_tokens,
        has_existing_files=bool(baseline),
        all_constraints=all_constraints,
    )
    if progress:
        progress("admission", f"Requesting Rust Host model/GPU admission for {model}.")
    context = (resource_admission() if resource_admission else
               inference_lease(model, DEFAULT_ENDPOINT, context_length=context_tokens))

    cancelled = False
    admission_acquired = False
    pass_results: list[dict[str, Any]] = []
    evidence_errors: list[str] = []
    changed_files: list[str] = []
    tests: list[dict[str, Any]] = []
    executions: list[dict[str, Any]] = []
    tool_calls: list[dict[str, Any]] = []
    errors: list[str] = []
    summary = ""
    model_calls = 0
    usage: dict[str, Any] = {}
    model_usage: dict[str, Any] = {}
    exit_code: int | None = None
    final_result_error = False
    repetition_loop = False
    no_progress_error = False

    def _accumulate_pass(pass_data: dict[str, Any]) -> None:
        nonlocal summary, model_calls, usage, model_usage, exit_code, cancelled, final_result_error, repetition_loop, no_progress_error
        pass_results.append(pass_data)
        tool_calls.extend(pass_data["tool_calls"])
        tests.extend(pass_data["tests"])
        executions.extend(pass_data["executions"])
        errors.extend(pass_data["errors"])
        model_calls += int(pass_data["model_calls"] or 0)
        usage = _merge_usage_totals(usage, pass_data["usage"])
        for mkey, mval in (pass_data["model_usage"] or {}).items():
            if isinstance(mval, dict):
                model_usage[mkey] = _merge_usage_totals(model_usage.get(mkey, {}), mval)
            else:
                model_usage[mkey] = mval
        if pass_data["summary"]:
            summary = pass_data["summary"]
        exit_code = pass_data["exit_code"]
        cancelled = bool(pass_data["cancelled"])
        final_result_error = bool(pass_data["final_result_error"])
        repetition_loop = bool(pass_data.get("repetition_loop"))
        no_progress_error = bool(pass_data.get("no_progress_error"))

    try:
        with context:
            admission_acquired = True
            if cancel_requested and cancel_requested():
                cancelled = True
            else:
                if progress:
                    progress("running", f"Qwen Code is working in {workspace_path}.")
                pass1 = _execute_qwen_pass(
                    prompt=prompt,
                    workspace_path=workspace_path,
                    pass_runtime_dir=session_runtime_dir,
                    run_id=run_id,
                    resolved_chat_id=resolved_chat_id,
                    resolved_turn_id=resolved_turn_id,
                    node_path=node_path,
                    model=model,
                    context_tokens=context_tokens,
                    started_monotonic=started,
                    progress=progress,
                    cancel_requested=cancel_requested,
                )
                _accumulate_pass(pass1)
                after = _file_hashes(workspace_path)
                changed_files = sorted(path for path in set(baseline) | set(after) if baseline.get(path) != after.get(path))
                if not cancelled:
                    evidence_errors = _task_evidence_errors(
                        task, changed_files, tests, executions, tool_calls=tool_calls, workspace=workspace_path
                    )
                pass_num = 1
                while (
                    not cancelled
                    and ((exit_code == 0 and not final_result_error) or repetition_loop or no_progress_error)
                    and evidence_errors
                    and pass_num < max_passes
                    and (changed_files or baseline)
                    and (time.monotonic() - started) < (DEFAULT_MAX_RUN_SECONDS - 120)
                ):
                    if cancel_requested and cancel_requested():
                        cancelled = True
                        break
                    pass_num += 1
                    if progress:
                        progress(
                            "running",
                            f"Verification & repair pass {pass_num}/{max_passes} in {workspace_path.name} "
                            f"({len(evidence_errors)} verification gap(s) remaining).",
                        )
                    current_files = sorted(after)
                    failed_tests = [
                        item for item in tests
                        if str(item.get("result") or "").casefold() in {"fail", "failed"}
                    ]
                    followup_prompt = _build_verification_followup_prompt(
                        task,
                        workspace_path=workspace_path,
                        python_path=python_path,
                        node_path=node_path,
                        model=model,
                        context_tokens=context_tokens,
                        workspace_files=current_files,
                        evidence_errors=evidence_errors,
                        failed_tests=failed_tests,
                        pass_num=pass_num,
                        max_passes=max_passes,
                    )
                    next_pass = _execute_qwen_pass(
                        prompt=followup_prompt,
                        workspace_path=workspace_path,
                        pass_runtime_dir=session_runtime_dir / f"pass-{pass_num}",
                        run_id=run_id,
                        resolved_chat_id=resolved_chat_id,
                        resolved_turn_id=resolved_turn_id,
                        node_path=node_path,
                        model=model,
                        context_tokens=context_tokens,
                        started_monotonic=started,
                        progress=progress,
                        cancel_requested=cancel_requested,
                    )
                    _accumulate_pass(next_pass)
                    after = _file_hashes(workspace_path)
                    changed_files = sorted(path for path in set(baseline) | set(after) if baseline.get(path) != after.get(path))
                    if not cancelled:
                        evidence_errors = _task_evidence_errors(
                            task, changed_files, tests, executions, tool_calls=tool_calls, workspace=workspace_path
                        )
    except Exception as exc:
        errors.append(f"{type(exc).__name__}: {exc}")
        exit_code = None

    last_pass = pass_results[-1] if pass_results else {}
    last_runtime_dir = Path(last_pass.get("runtime_dir") or session_runtime_dir)
    if not pass_results:
        after = _file_hashes(workspace_path)
        changed_files = sorted(path for path in set(baseline) | set(after) if baseline.get(path) != after.get(path))
    if cancelled:
        errors.append("Qwen Code was cancelled by the user or the Chat connection closed.")
    if not cancelled and no_progress_error and not evidence_errors and changed_files and not repetition_loop:
        final_result_error = False
        if exit_code not in (0, None):
            exit_code = 0
        if not summary or "without visible progress" in summary:
            summary = f"Completed changes ({', '.join(changed_files)}) and verified passing checks."
    if not summary:
        summary = "Qwen Code completed without a final summary." if exit_code == 0 else "Qwen Code did not return a successful final response."
    status = "CANCELLED" if cancelled else "FAILED" if exit_code != 0 or final_result_error else "SUCCESS"
    if not cancelled and not pass_results:
        evidence_errors = _task_evidence_errors(
            task, changed_files, tests, executions, tool_calls=tool_calls, workspace=workspace_path
        )
    if not cancelled and evidence_errors:
        errors.extend(evidence_errors)
        status = "FAILED"
    ollama_request_ids: set[str] = set()
    for pr in pass_results or [{"runtime_dir": session_runtime_dir}]:
        for item in _jsonl_records(Path(pr["runtime_dir"]) / "ollama-api-boundary.jsonl"):
            if isinstance(item, dict) and isinstance(item.get("request_id"), str):
                ollama_request_ids.add(item["request_id"])
    node_started = last_pass.get("node_started") or {}
    node_exited = last_pass.get("node_exited") or {}
    stdout = str(last_pass.get("stdout") or "")
    stderr = str(last_pass.get("stderr") or "")
    result = {
        "run_id": run_id,
        "chat_id": resolved_chat_id,
        "turn_id": resolved_turn_id,
        "status": status,
        "workspace": str(workspace_path),
        "model": model,
        "context_tokens": context_tokens,
        "node_runtime": last_pass.get("node_runtime"),
        "qwen_session_dir": str(session_runtime_dir),
        "changed_files": changed_files,
        "tests": tests,
        "executions": executions,
        "elapsed_time_seconds": round(time.monotonic() - started, 3),
        "tool_calls": tool_calls,
        "tool_call_count": len(tool_calls),
        "model_calls": model_calls,
        "usage": usage,
        "model_usage": model_usage,
        "errors": [item for item in errors if item],
        "summary": summary,
        "exit_code": exit_code,
        "cancelled": cancelled,
        "cli_result_error": final_result_error,
        "host_admission": "Rust Host lease held for the complete Qwen Code process lifetime" if admission_acquired else "Rust Host admission failed",
        "child_diagnostics": {
            "run_id": run_id,
            "chat_id": resolved_chat_id,
            "turn_id": resolved_turn_id,
            "python_parent_pid": os.getpid(),
            "powershell_pid": last_pass.get("child_pid"),
            "relay_pid": last_pass.get("relay_pid"),
            "powershell_started_at": last_pass.get("child_started_at"),
            "node_pid": node_started.get("node_pid"),
            "node_started_at": node_started.get("node_started_at"),
            "node_exited_at": node_exited.get("node_exited_at"),
            "node_exit_code": node_exited.get("exit_code"),
            "qwen_run_id": run_id,
            "ollama_request_ids": sorted(ollama_request_ids),
            "process_exit_code": exit_code,
            "stdout_bytes": len(stdout.encode("utf-8", errors="replace")),
            "stderr_bytes": len(stderr.encode("utf-8", errors="replace")),
            "stdout_tail": stdout[-8_000:],
            "stderr_tail": stderr[-8_000:],
            "session_transcript": str(session_runtime_dir),
            "ollama_api_boundary_log": str(last_runtime_dir / "ollama-api-boundary.jsonl"),
            "worker_lifecycle_log": str(last_runtime_dir / "ariadne-worker-lifecycle.jsonl"),
            "provider_request_recorded": bool(model_calls),
            "provider_attempt_diagnostics": last_pass.get("provider_diagnostics", {}),
            "verification_passes": len(pass_results),
        },
    }
    _write_json_record(RESULT_ROOT / f"{run_id}.json", result)
    _write_json_record(EVIDENCE_ROOT / f"{run_id}.json", result)
    with _RUN_LOCK:
        _RUN_RESULTS[run_id] = result
    if progress:
        progress("completed" if status == "SUCCESS" else "cancelled" if status == "CANCELLED" else "failed", summary[:450])
    return result


__all__ = ["DEFAULT_CONTEXT_TOKENS", "DEFAULT_MODEL", "WORKSPACE_ROOT", "coding_preview_entry",
           "coding_preview_file", "coding_run_result", "create_context_model_profile", "delete_context_model_profile", "inspect_coding_workspace", "is_coding_intent",
           "record_coding_verification",
           "run_qwen_code_task"]
