"""Measure sequential CPU/GPU embedding and isolated index processing.

Requires an idle Ariadne and ARIADNE_VAULT_ROOT or --vault. Uses synthetic
text and temporary indexes only. Rust Host owns GPU admission and release.
"""
import argparse
import json
import os
from pathlib import Path
import sys
import tempfile
import time
import urllib.request

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "control-plane"))
from ollama_runtime import (host_acquire_gpu_lease, host_release_gpu_lease,
                            host_acquire_model_lease, host_release_model_lease,
                            host_unload_model)

ENDPOINT = "http://127.0.0.1:11434"
MODEL = "nomic-embed-text"


def request(path, payload=None):
    data = json.dumps(payload).encode() if payload is not None else None
    req = urllib.request.Request(ENDPOINT + path, data=data,
                                 headers={"Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=120) as response:
        return json.load(response)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--vault", type=Path, default=os.environ.get("ARIADNE_VAULT_ROOT"))
    args = parser.parse_args()
    if not args.vault:
        parser.error("--vault is required")
    sys.path.insert(0, str(args.vault / "00_System"))
    import ariadne_embeddings as embeddings
    texts = [f"Ariadne benchmark passage {i}: local indexing and resource management."
             for i in range(32)]
    chunks = [{"path": f"test-{i}.md", "document_id": str(i), "heading": "Benchmark",
               "chunk_id": str(i), "content": text, "content_hash": str(i)}
              for i, text in enumerate(texts)]
    results = {}
    for mode in ("cpu", "gpu"):
        workload = host_acquire_gpu_lease("vault", ENDPOINT, model=MODEL)
        lease = None
        try:
            admission_start = time.monotonic()
            if mode == "gpu":
                lease = host_acquire_model_lease(MODEL, ENDPOINT, context_length=2048,
                                                allow_calibration=True, inference_kind="embed",
                                                restore_previous_models_on_failure=False)
            options = {"num_ctx": 2048}
            if mode == "cpu":
                options["num_gpu"] = 0
                request("/api/embed", {"model": MODEL, "input": ["Warmup"], "options": options})
            admission_seconds = time.monotonic() - admission_start
            start = time.monotonic()
            response = request("/api/embed", {"model": MODEL, "input": texts, "options": options})
            elapsed = time.monotonic() - start
            rows = request("/api/ps").get("models", [])
            row = next((r for r in rows if r["name"].split(":")[0] == MODEL), {})
            if not row or (mode == "gpu" and not row.get("size_vram")) or (mode == "cpu" and row.get("size_vram")):
                raise RuntimeError(f"{mode} residency was not verified: {row}")
            vectors = iter(response["embeddings"])
            with tempfile.TemporaryDirectory() as directory:
                index_start = time.monotonic()
                report = embeddings.build_index(Path(directory), chunks,
                    embed=lambda *_: next(vectors), model=MODEL)
                index_seconds = time.monotonic() - index_start
            results[mode] = {"wall_seconds": round(elapsed, 3),
                             "admission_or_warmup_seconds": round(admission_seconds, 3),
                             "ollama_total_seconds": response.get("total_duration", 0) / 1e9,
                             "ollama_load_seconds": response.get("load_duration", 0) / 1e9,
                             "size_vram": row.get("size_vram"),
                             "index_seconds": round(index_seconds, 3),
                             "index_timings": report["timings_seconds"]}
        except Exception as exc:
            results[mode] = {"error": str(exc)}
        finally:
            if lease:
                host_release_model_lease(lease, ENDPOINT)
            host_release_gpu_lease(workload, ENDPOINT)
            host_unload_model(MODEL, ENDPOINT)
    print(json.dumps(results, indent=2))
    return 1 if any("error" in result for result in results.values()) else 0


if __name__ == "__main__":
    raise SystemExit(main())
