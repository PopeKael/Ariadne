"""On-demand access to the independent, loopback-only Avatar Workbench."""
import json
import os
from pathlib import Path
import subprocess
import threading
from urllib.error import URLError
from urllib.request import ProxyHandler, build_opener

URL = "http://127.0.0.1:8877/"
ROOT = Path(__file__).resolve().parents[2] / "Avatar"
LOCK = threading.Lock()


def ready():
    try:
        with build_opener(ProxyHandler({})).open(URL + "api/studio/health", timeout=2) as response:
            data = json.load(response)
        return data.get("service") == "avatar-workbench" and data.get("studioVersion") == 1
    except (OSError, URLError, ValueError, AttributeError):
        return False


def start():
    if os.name != "nt":
        return {"ok": False, "message": "The workstation launcher requires Windows."}
    with LOCK:
        if ready():
            return {"ok": True, "url": URL, "message": "Avatar Workbench is ready."}
        launcher = ROOT / "toolchain/launch-studio.ps1"
        if not launcher.is_file():
            return {"ok": False, "message": "Independent Avatar launcher was not found beside Ariadne."}
        try:
            result = subprocess.run(
                ["powershell.exe", "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass",
                 "-File", str(launcher), "-App", "Workbench", "-NoBrowser"],
                cwd=ROOT, capture_output=True, text=True, timeout=25,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            )
        except (OSError, subprocess.SubprocessError) as exc:
            return {"ok": False, "message": f"Could not start Workbench: {exc}"}
        if result.returncode:
            detail = (result.stderr or result.stdout or "Launcher failed").strip()[-700:]
            return {"ok": False, "message": detail}
        if not ready():
            return {"ok": False, "message": "Port 8877 did not provide the current Studio API. Close the old Workbench and start it again with the Studio launcher."}
        return {"ok": True, "url": URL, "message": "Avatar Workbench is ready."}
