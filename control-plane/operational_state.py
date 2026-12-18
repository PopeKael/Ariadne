"""Read-only, versioned projection of Core observations. No I/O or commands."""
from __future__ import annotations

import re
from datetime import datetime, timezone


def _token(value: object) -> str | None:
    # Only identifiers and stage codes belong in global status.
    return value if isinstance(value, str) and re.fullmatch(r"[a-zA-Z0-9_.:-]{1,100}", value) else None


def project_operational_state(status: dict, jobs: list[dict], home: dict,
                              events: list[dict], observed_at: str, *, stale: bool) -> dict:
    """Project supplied observations without consulting any runtime authority."""
    def fields(source, names):
        return {name: source.get(name) for name in names.split()}

    def mapping(value):
        return value if isinstance(value, dict) else {}

    activity = []
    for job in jobs[:100]:
        activity.append({key: _token(job.get(key)) for key in ("job_id", "action", "state", "stage", "workspace")})
    plugin = []
    for event in events[:100]:
        item = {key: _token(event.get(key)) for key in
                ("activity_id", "plugin_id", "capability_id", "state", "stage", "event_id", "timestamp")}
        # ISO timestamps contain punctuation outside identifier syntax.
        item["timestamp"] = event.get("timestamp")
        item["progress"] = event.get("progress") if isinstance(event.get("progress"), (int, float)) else None
        plugin.append(item)
    vault = mapping(status.get("vault"))
    vault_activity = mapping(vault.get("activity"))
    memory = mapping(status.get("model_memory"))
    gpu = mapping(status.get("gpu"))
    owner = mapping(status.get("gpu_owner"))
    services = []
    for service in status.get("local_services") or []:
        if isinstance(service, dict):
            services.append({"source": "local_services", "name": _token(service.get("id") or service.get("name") or service.get("service")),
                             "state": _token(service.get("state")), "available": service.get("available")})
    for name in ("ollama", "lmstudio"):
        service = mapping(mapping(status.get("host_capabilities")).get(name))
        services.append({"source": "host_capabilities", "name": name,
                         "state": _token(service.get("state")) or "unknown", "available": service.get("available")})
    return {
        "version": 1, "observed_at": observed_at,
        "telemetry": {"source": "core_status_cache", "freshness": "stale" if stale else "fresh" if status.get("timestamp") else "unknown",
                      "observed_at": status.get("timestamp")},
        "workspace": {"source": "browser", "route": None},
        "connectivity": {"source": "browser", "state": "unknown"},
        "conversation": {"source": "home_activity", **fields(home, "state sequence changed_at"),
                         "stage": _token(home.get("state"))},
        "jobs": {"source": "core_job_registry", "items": activity, "limit": 100,
                 "vault_last_observation": {key: _token(vault_activity.get(key)) for key in ("state", "action")}},
        "plugin_activity": {"source": "plugin_events", "recent": plugin},
        "services": {"source": "core_status_cache", "items": services,
                     "home_health": {"source": "home_health", "freshness": "unknown", "items": []}},
        "model_residency": {"source": "core_status_cache", "state": memory.get("state", "unknown"),
                            "selected_chat_model": _token(status.get("selected_chat_model")),
                            "available": memory.get("available"),
                            "loaded": [{"name": _token(m.get("name")), "size_vram": m.get("size_vram")}
                                       for m in memory.get("loaded", []) if isinstance(m, dict)]},
        "gpu": {"source": "core_runtime", **fields(owner, "current_gpu_owner transition_state"),
                "memory": fields(gpu, "available total_gb used_gb free_gb")},
        # Reserved semantic input for future companion integration. Existing emitters remain authoritative.
        "companion": {"source": "home_activity", "state": home.get("state", "idle"),
                      "sequence": home.get("sequence", 0), "changed_at": home.get("changed_at")},
    }
