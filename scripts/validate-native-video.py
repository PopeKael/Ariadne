"""Live native video acceptance. Uses the running Host's exclusive GPU lease."""
import os
from pathlib import Path
import struct
import subprocess
import sys
import time
import urllib.request
import zlib

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "control-plane"))
from native_video import render
from ollama_runtime import host_acquire_gpu_lease, host_release_gpu_lease, host_verify_gpu_lease_capacity


def test_png():
    def chunk(kind, data):
        return struct.pack(">I", len(data)) + kind + data + struct.pack(">I", zlib.crc32(kind + data) & 0xffffffff)
    pixels = b"".join(b"\0" + bytes(v for x in range(256) for v in (x, y, 100)) for y in range(256))
    return b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", 256, 256, 8, 2, 0, 0, 0)) + chunk(b"IDAT", zlib.compress(pixels)) + chunk(b"IEND", b"")


def main():
    root = Path(os.environ.get("ARIADNE_IMAGE_ENGINE_ROOT", r"C:\Users\Warren\ComfyUI-Installs\ComfyUI\ComfyUI"))
    python = Path(os.environ.get("ARIADNE_IMAGE_ENGINE_PYTHON", root / ".venv/Scripts/python.exe"))
    base = "http://127.0.0.1:8188"
    lease = host_acquire_gpu_lease("renderer")
    child = None
    try:
        log_path = Path(__file__).resolve().parents[1] / "control-plane/runtime/native-video-acceptance.log"
        log_path.parent.mkdir(parents=True, exist_ok=True)
        with log_path.open("ab") as log:
            child = subprocess.Popen([str(python), "main.py", "--listen", "127.0.0.1", "--port", "8188"],
                                     cwd=root, stdout=log, stderr=subprocess.STDOUT,
                                     creationflags=subprocess.CREATE_NO_WINDOW)
        deadline = time.monotonic() + 600
        while True:
            if child.poll() is not None:
                raise RuntimeError(f"ComfyUI exited with {child.returncode}")
            try:
                with urllib.request.urlopen(base + "/system_stats", timeout=5) as response:
                    response.read()
                break
            except OSError:
                if time.monotonic() >= deadline:
                    raise TimeoutError("ComfyUI startup timed out")
                time.sleep(3)
        result = render(base, test_png(), ".png", {
            "prompt": "A gentle camera pan across a colorful abstract landscape",
            "negative": "blur, artifacts", "width": 256, "height": 256,
            "frames": 9, "fps": 16, "seed": 42,
        }, Path(os.environ.get("ARIADNE_VIDEO_OUTPUT", r"D:\Downloads\Videos")),
            alive=lambda: child.poll() is None)
        host_verify_gpu_lease_capacity(lease, 0)
        print(f"Native video rendered: {result}", flush=True)
    finally:
        if child is not None and child.poll() is None:
            child.terminate()
            child.wait(timeout=30)
        host_release_gpu_lease(lease)
        print("Native process stopped and GPU lease released.", flush=True)


if __name__ == "__main__":
    main()
