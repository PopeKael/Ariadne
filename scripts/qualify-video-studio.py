"""Qualify DEV Video Studio through the shared Rust Host GPU safety gate.

No RUN control-plane mutations are made. Outputs and samples stay under the
ignored runtime directory. Requires Windows GPU performance-counter access.
"""
import argparse
import ctypes
import json
import os
import shutil
import socket
import subprocess
import sys
import threading
import time
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "control-plane"))
import media_formats
import native_video
from native_media import HostMediaProcess, release_comfy_models
from ollama_runtime import (DEFAULT_ENDPOINT, host_acquire_gpu_lease, host_gpu_snapshot,
                            host_release_gpu_lease, host_verify_gpu_lease_capacity)

GIB = 1024 ** 3
ENGINE = "http://127.0.0.1:8188"
CREATE_NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)
COUNTERS = r"""
$ErrorActionPreference='Stop'
$s=(Get-Counter '\GPU Adapter Memory(*)\Dedicated Usage','\GPU Adapter Memory(*)\Shared Usage').CounterSamples
@{dedicated=[long](($s | Where-Object {$_.Path -like '*\dedicated usage'} | Measure-Object CookedValue -Sum).Sum);
  shared=[long](($s | Where-Object {$_.Path -like '*\shared usage'} | Measure-Object CookedValue -Sum).Sum)} | ConvertTo-Json -Compress
"""


def memory_sample():
    class MemoryStatus(ctypes.Structure):
        _fields_ = [("length", ctypes.c_ulong), ("load", ctypes.c_ulong)] + [
            (name, ctypes.c_ulonglong) for name in ("total_phys", "avail_phys", "total_page", "avail_page",
                                                    "total_virtual", "avail_virtual", "avail_extended")]
    status = MemoryStatus()
    status.length = ctypes.sizeof(status)
    if not ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(status)):
        raise OSError("Windows memory sampling failed.")
    raw = subprocess.check_output(["powershell.exe", "-NoProfile", "-NonInteractive", "-Command", COUNTERS],
                                  timeout=20, text=True, creationflags=CREATE_NO_WINDOW)
    values = json.loads(raw)
    if values["dedicated"] <= 0 or values["shared"] < 0:
        raise RuntimeError("GPU counters are unavailable.")
    return dict(time=time.time(), dedicated=values["dedicated"], shared=values["shared"],
                free_ram=status.avail_phys, free_commit=status.avail_page)


class Monitor:
    def __init__(self, path, total, deadline):
        self.path, self.total, self.deadline = path, total, deadline
        self.samples = [memory_sample()]
        self.stop = threading.Event()
        self.reason = None
        self.thread = threading.Thread(target=self.run, daemon=True)

    def run(self):
        pressure = errors = 0
        with self.path.open("a", encoding="utf-8") as stream:
            stream.write(json.dumps(self.samples[0]) + "\n")
            stream.flush()
            while not self.stop.wait(8):
                try:
                    sample = memory_sample()
                    self.samples.append(sample)
                    stream.write(json.dumps(sample) + "\n")
                    stream.flush()
                    errors = 0
                    tight = (sample["free_commit"] < 4 * GIB or sample["free_ram"] < 2 * GIB
                             or sample["dedicated"] > self.total - GIB // 2
                             or sample["shared"] > self.samples[0]["shared"] + 4 * GIB)
                    pressure = pressure + 1 if tight else 0
                    if pressure >= 2:
                        self.reason = "Sustained GPU, RAM or commit pressure; stopped escalation."
                except Exception as exc:
                    errors += 1
                    if errors >= 3:
                        self.reason = f"Telemetry unavailable: {exc}"
                if time.time() >= self.deadline:
                    self.reason = self.reason or "Qualification deadline reached."

    def close(self):
        self.stop.set()
        self.thread.join(timeout=25)


def cases():
    # Prioritize the requested representative clip before larger experiments.
    result = []
    def add(name, ratio, tier, frames=5, fps=8, output="native", conditioning="start"):
        result.append(dict(name=name, ratio=ratio, tier=tier, frames=frames, fps=fps,
                           output=output, conditioning=conditioning))
    add("portrait-rough", "9:16", "rough")
    add("portrait-balanced", "9:16", "balanced")
    add("portrait-endpoints", "9:16", "balanced", 9, 8, "crop", "start_end")
    add("portrait-loop-short", "9:16", "balanced", 9, 8, "standard", "loop")
    add("portrait-loop-41", "9:16", "balanced", 41, 8, "standard", "loop")
    add("cancel-recovery", "9:16", "balanced", 41, 8, "native")
    add("recovery-render", "9:16", "balanced")
    add("portrait-quality", "9:16", "quality")
    for ratio in ("16:9", "3:2", "4:3", "3:4", "2:3", "1:1"):
        for tier in ("rough", "balanced", "quality"):
            add(ratio.replace(":", "x") + "-" + tier, ratio, tier)
    for ratio, index in (("16:9", 3), ("9:16", 2), ("9:16", 4), ("1:1", 3)):
        add(ratio.replace(":", "x") + f"-extra-{index}", ratio, f"size:{index}")
    return result[:7] + sorted(result[7:], key=lambda c: (
        plan_for(c)["width"] * plan_for(c)["height"], c["name"]))


def plan_for(case):
    if case["tier"].startswith("size:"):
        return media_formats.wan_native_plan(case["ratio"], int(case["tier"][5:]), case["output"])
    return media_formats.wan_tier_plan(case["ratio"], case["tier"], case["output"])


def write_record(path, record):
    temporary = path.with_suffix(".tmp")
    temporary.write_text(json.dumps(record, indent=2), encoding="utf-8")
    os.replace(temporary, path)


def wait_ready(process, monitor, deadline):
    start = time.monotonic()
    while time.monotonic() - start < 650 and time.time() < deadline - 120:
        if monitor.reason:
            raise RuntimeError(monitor.reason)
        if process.poll() is not None:
            raise RuntimeError(process.exit_detail)
        try:
            import urllib.request
            with urllib.request.urlopen(ENGINE + "/system_stats", timeout=3):
                return
        except OSError:
            time.sleep(3)
    raise TimeoutError("Managed ComfyUI startup timed out.")


def verify_capacity(lease):
    deadline = time.monotonic() + 45
    while True:
        try:
            return host_verify_gpu_lease_capacity(lease, 0)
        except (OSError, RuntimeError):
            if time.monotonic() >= deadline:
                raise
            time.sleep(2)


def wait_port_closed():
    """Wait for our stopped Host job to release its listener; never kill a listener."""
    deadline = time.monotonic() + 60
    while time.monotonic() < deadline:
        with socket.socket() as sock:
            sock.settimeout(1)
            if sock.connect_ex(("127.0.0.1", 8188)) != 0:
                return
        time.sleep(2)
    raise TimeoutError("Managed ComfyUI listener did not close after stop.")


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--source", type=Path, required=True)
    parser.add_argument("--deadline-utc", required=True, help="ISO UTC deadline, including cleanup reserve")
    parser.add_argument("--execute", action="store_true", help="Authorize actual GPU work")
    parser.add_argument("--resume", type=Path, help="Resume an interrupted qualification record")
    parser.add_argument("--retain-between-cases", action="store_true",
                        help="Retain models under the exclusive lease; unload at batch end")
    args = parser.parse_args()
    deadline = datetime.fromisoformat(args.deadline_utc.replace("Z", "+00:00")).timestamp()
    if not args.execute:
        print(json.dumps([dict(**c, plan=plan_for(c)) for c in cases()], indent=2))
        return
    if not args.source.is_file() or time.time() >= deadline - 120:
        raise SystemExit("Source missing or insufficient time remains.")
    if not shutil.which("ffmpeg") or not shutil.which("ffprobe"):
        raise SystemExit("FFmpeg and FFprobe are required.")
    from PIL import Image
    base = ROOT / "control-plane/runtime/video-qualification"
    if args.resume:
        record_path = args.resume.resolve()
        if base.resolve() not in record_path.parents or record_path.name != "qualification.json":
            raise SystemExit("Resume record must be inside the qualification directory.")
        directory = record_path.parent
        record = json.loads(record_path.read_text(encoding="utf-8"))
        if Path(record["source"]).resolve() != args.source.resolve() or record.get("cleanup_error"):
            raise SystemExit("Source mismatch or prior cleanup needs investigation.")
        record.setdefault("previous_runs", []).append({key: record.pop(key) for key in
            ("finished_utc", "stop_reason", "process_stopped", "lease_released", "release_verification",
             "after_gpu", "telemetry_stop_reason") if key in record})
    else:
        directory = base / datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
        directory.mkdir(parents=True, exist_ok=False)
    # A distinct end reference derived on CPU; the original remains untouched.
    end_path = directory / "end-reference.png"
    if not args.resume:
        with Image.open(args.source) as image:
            image.transpose(Image.Transpose.FLIP_LEFT_RIGHT).save(end_path)
    source = args.source.read_bytes()
    end = end_path.read_bytes()
    if not args.resume:
        record_path = directory / "qualification.json"
        record = dict(started_utc=datetime.now(timezone.utc).isoformat(), deadline_utc=args.deadline_utc,
                      source=str(args.source), telemetry="System-wide WDDM adapter counters, sampled",
                      cases=[dict(**c, plan=plan_for(c), status="Not tested") for c in cases()])
    record["retain_between_cases"] = args.retain_between_cases
    write_record(record_path, record)
    process = lease = monitor = None
    try:
        snapshot = host_gpu_snapshot()
        record["before_gpu"] = snapshot
        monitor = Monitor(directory / "memory.jsonl", snapshot["total_bytes"], deadline - 60)
        monitor.thread.start()
        lease = host_acquire_gpu_lease("renderer")
        record["lease_acquired"] = True
        process = HostMediaProcess(lease, DEFAULT_ENDPOINT)
        wait_ready(process, monitor, deadline)
        if args.resume:
            for case in record["cases"]:
                if case["name"] == "cancel-recovery" and case.get("cancelled") and not case.get("restart_verified"):
                    case["restart_verified"] = True
                    case["restart_initial_error"] = "Initial restart raced with listener teardown."
                    case["status"] = "Hardware verified"
        for case in record["cases"]:
            if case["status"] != "Not tested":
                continue
            if monitor.reason or time.time() >= deadline - 120:
                record["stop_reason"] = monitor.reason or "Time budget exhausted."
                break
            plan = case["plan"]
            case["status"] = "Failed"  # Replaced only after probing and decoding.
            first_sample = len(monitor.samples) - 1
            began = time.monotonic()
            cancel_at = time.time() + 30 if case["name"] == "cancel-recovery" else None
            print("Starting", case["name"], plan["width"], plan["height"], case["frames"], flush=True)
            try:
                options = dict(prompt="Ariadne holds a glowing cyan hologram, subtle breathing and gentle hair motion, "
                                      "fixed camera, uniform green background, preserve character and costume",
                               negative="halo, background gradient, distortion, camera movement",
                               width=plan["width"], height=plan["height"], frames=case["frames"], fps=case["fps"],
                               seed=42, frame_timing="direct", crop=plan["crop"], conditioning=case["conditioning"])
                def cancelled():
                    return bool(monitor.reason or time.time() >= deadline - 60
                                or (cancel_at and time.time() >= cancel_at))
                def verify():
                    return host_verify_gpu_lease_capacity(lease, 0)
                target = native_video.render(ENGINE, source, args.source.suffix.lower(), options, directory,
                    upscale=plan["scale"], output_size=(plan["output_width"], plan["output_height"]),
                    end_image=(end, ".png") if case["conditioning"] == "start_end" else None,
                    cancelled=cancelled, alive=lambda: process.poll() is None,
                    on_memory_pressure=process.terminate,
                    before_save=verify if args.retain_between_cases else lambda: release_comfy_models(ENGINE, verify))
                metadata = native_video.probe(target)
                case["file"] = str(target)
                case["actual"] = metadata
                if (metadata["width"], metadata["height"], metadata["frames"]) != (
                        plan["output_width"], plan["output_height"], case["frames"]) or abs(metadata["fps"] - case["fps"]) > .01:
                    raise RuntimeError("Encoded dimensions, frame count or FPS did not match.")
                subprocess.run(["ffmpeg", "-v", "error", "-i", str(target), "-f", "null", "-"],
                               check=True, capture_output=True, timeout=120, creationflags=CREATE_NO_WINDOW)
                case["status"] = "Hardware verified"
                case["decode_verified"] = True
                print("Verified", case["name"], str(target), flush=True)
            except Exception as exc:
                expected_cancel = (cancel_at and time.time() >= cancel_at and not monitor.reason
                                   and process.stopped and "cancelled" in str(exc).lower())
                if expected_cancel:
                    case["cancelled"] = True
                    case["release_verification"] = verify_capacity(lease)
                    wait_port_closed()
                    process = HostMediaProcess(lease, DEFAULT_ENDPOINT)
                    wait_ready(process, monitor, deadline)
                    case["restart_verified"] = True
                    case["status"] = "Hardware verified"
                    print("Cancellation and restart verified", flush=True)
                else:
                    case["failure"] = str(exc)
                    record["stop_reason"] = monitor.reason or f"{case['name']}: {exc}"
                    print("Stopped", record["stop_reason"], flush=True)
            finally:
                case["seconds"] = round(time.monotonic() - began, 2)
                samples = monitor.samples[first_sample:]
                case["peak_dedicated_bytes"] = max(s["dedicated"] for s in samples)
                case["peak_shared_bytes"] = max(s["shared"] for s in samples)
                case["minimum_free_commit_bytes"] = min(s["free_commit"] for s in samples)
                write_record(record_path, record)
            if record.get("stop_reason"):
                break
    except Exception as exc:
        record["stop_reason"] = str(exc)
        print("Qualification blocked:", exc, flush=True)
    finally:
        if process and not process.stopped and lease and args.retain_between_cases:
            try:
                record["unload_verification"] = release_comfy_models(ENGINE, lambda: verify_capacity(lease))
            except Exception as exc:
                record["unload_error"] = str(exc)
        if process:
            try:
                process.terminate()
                record["process_stopped"] = True
            except Exception as exc:
                record["cleanup_error"] = str(exc)
        if lease and record.get("process_stopped", not process):
            try:
                record["release_verification"] = verify_capacity(lease)
                host_release_gpu_lease(lease)
                record["lease_released"] = True
            except Exception as exc:
                record["cleanup_error"] = str(exc)
        if monitor:
            monitor.close()
            record["telemetry_stop_reason"] = monitor.reason
        try:
            record["after_gpu"] = host_gpu_snapshot()
        except Exception as exc:
            record["after_gpu_error"] = str(exc)
        record["finished_utc"] = datetime.now(timezone.utc).isoformat()
        write_record(record_path, record)
        print("Record:", record_path, flush=True)
    if record.get("cleanup_error") or record.get("stop_reason"):
        raise SystemExit(1)


if __name__ == "__main__":
    main()
