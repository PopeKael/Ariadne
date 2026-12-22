"""Headless Windows benchmark. Requires Cargo, FFmpeg with libvpx-vp9 and psutil.

Compares the former PNG decode/resize path with direct WebM preparation.
The former path is approximated without Windows layered-window presentation.
Each process performs two transitions with no persistent decoded cache.
"""
import argparse
import json
import os
from pathlib import Path
import subprocess
import time

import psutil

ROOT = Path(__file__).resolve().parents[1]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path)
    parser.add_argument("--target-dir", default=".host-build-msvc/presence-readiness")
    args = parser.parse_args()
    build = subprocess.run([
        "cargo", "test", "--release", "--locked", "--offline", "--no-run",
        "--manifest-path", "control-plane/host/Cargo.toml", "--target-dir", args.target_dir,
        "--message-format=json",
    ], cwd=ROOT, stdout=subprocess.PIPE, text=True, check=True)
    artifacts = [json.loads(line) for line in build.stdout.splitlines() if line.startswith("{")]
    executable = next(a["executable"] for a in artifacts if a.get("reason") == "compiler-artifact"
                      and a.get("executable") and a.get("profile", {}).get("test"))
    manifest = json.loads((ROOT / "control-plane/host/assets/avatar/avatar_states.json").read_text(encoding="utf-8-sig"))
    results = []
    for state in manifest["states"]:
        for mode in ("baseline", "direct"):
            env = {**os.environ, "ARIADNE_BENCH_STATE": state, "ARIADNE_BENCH_MODE": mode}
            flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
            process = psutil.Popen([executable, "--exact", "idle_webm::tests::avatar_transition_benchmark",
                                    "--ignored", "--nocapture"], cwd=ROOT, env=env,
                                   stdout=subprocess.PIPE, stderr=subprocess.PIPE, creationflags=flags)
            start = time.perf_counter()
            cpu = {}
            peak = 0
            while process.poll() is None:
                total = 0
                try:
                    children = [process, *process.children(recursive=True)]
                except psutil.Error:
                    children = [process]
                for child in children:
                    try:
                        times = child.cpu_times()
                        cpu[child.pid] = max(cpu.get(child.pid, 0), times.user + times.system)
                        total += child.memory_info().rss
                    except psutil.Error:
                        pass
                peak = max(peak, total)
                time.sleep(0.005)
            stdout, stderr = process.communicate()
            if process.returncode:
                raise RuntimeError(stderr.decode(errors="replace") + stdout.decode(errors="replace"))
            passes = [json.loads(line.split("AVATAR_BENCH ", 1)[1])
                      for line in stdout.decode(errors="replace").splitlines() if "AVATAR_BENCH " in line]
            if len(passes) != 2:
                raise RuntimeError("Benchmark did not report both passes")
            wall = time.perf_counter() - start
            results.append({"state": state, "mode": mode, "passes": passes,
                            "sampled_cpu_seconds": round(sum(cpu.values()), 3),
                            "sampled_peak_tree_mib": round(peak / 1048576, 1),
                            "wall_seconds": round(wall, 3),
                            "average_cpu_percent_one_core": round(100 * sum(cpu.values()) / wall, 1)})
            print(state, mode, flush=True)
    output = json.dumps(results, indent=2)
    if args.output:
        args.output.write_text(output + "\n", encoding="utf-8")
    else:
        print(output)


if __name__ == "__main__":
    main()
