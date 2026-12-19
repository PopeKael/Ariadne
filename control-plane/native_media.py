"""Client for Rust-owned native ComfyUI process trees."""
import os
import subprocess
import threading
import time
import urllib.request
from pathlib import Path

from ollama_runtime import _request_host_model


def release_comfy_models(endpoint, verify, timeout=45):
    """Unload completed work, then require the Host to verify the safety reserve."""
    request = urllib.request.Request(endpoint + '/free', data=b'{"unload_models":true,"free_memory":true}',
                                     headers={'Content-Type': 'application/json'})
    with urllib.request.urlopen(request, timeout=15) as response:
        response.read()
    deadline = time.monotonic() + timeout
    time.sleep(2)  # ComfyUI processes the unload flag on its worker thread.
    while True:
        try:
            return verify()
        except (OSError, RuntimeError):
            if time.monotonic() >= deadline:
                raise
            time.sleep(2)


class HostMediaProcess:
    def __init__(self, lease_id, endpoint, startup_trace=None):
        self.lease_id = lease_id
        self.endpoint = endpoint
        self.startup_trace = startup_trace
        self._poll_lock = threading.Lock()
        self.stopped = False
        self.started_at = time.monotonic()
        self.log_path = Path(os.environ.get('LOCALAPPDATA', '')) / 'Ariadne/logs/native-comfy.log'
        try:
            self.log_offset = self.log_path.stat().st_size
        except OSError:
            self.log_offset = 0
        self.exit_detail = ''
        self.startup_stage = 'Launching the managed Python process'
        if startup_trace:
            startup_trace.mark('host_spawn_requested', lease_id=lease_id)
        try:
            self.pid = self._request("start_media_process").get("pid")
        except Exception as exc:
            if startup_trace:
                startup_trace.mark('host_spawn_failed', error=type(exc).__name__)
            raise
        if startup_trace:
            startup_trace.mark('host_spawn_owned', child_pid=self.pid)
            startup_trace.observe(self.log_path, self.log_offset, self.pid)

    def startup_progress(self):
        """Summarize this launch's native log without exposing its contents."""
        elapsed = max(0, int(time.monotonic() - self.started_at))
        stage = self.startup_stage
        idle = None
        try:
            stat = self.log_path.stat()
            if stat.st_size > self.log_offset:
                idle = max(0, int(time.time() - stat.st_mtime))
                with self.log_path.open('rb') as log:
                    log.seek(max(self.log_offset, stat.st_size - 65536))
                    lines = log.read(65536).decode('utf-8', errors='replace').lower().splitlines()
                if stage == 'Launching the managed Python process':
                    stage = 'Loading Python and ComfyUI dependencies'
                for line in lines:
                    if 'device: ' in line or 'total vram' in line:
                        stage = 'Initializing the AMD GPU backend'
                    elif 'import times for custom nodes' in line:
                        stage = 'Finishing ComfyUI initialization'
                    elif 'starting server' in line or 'to see the gui' in line:
                        stage = 'Starting the ComfyUI HTTP listener'
        except OSError:
            pass
        self.startup_stage = stage
        return {'stage': stage, 'elapsed_seconds': elapsed, 'log_idle_seconds': idle}

    def startup_timeout_reason(self, maximum_seconds, idle_seconds):
        """Bound startup while allowing slow native imports and GPU initialization."""
        progress = self.startup_progress()
        elapsed = time.monotonic() - self.started_at
        idle = progress['log_idle_seconds']
        if idle is None:
            idle = elapsed
        if elapsed >= maximum_seconds:
            return f'ComfyUI exceeded the {maximum_seconds:g}-second startup limit.'
        if idle >= idle_seconds:
            return f'ComfyUI produced no startup log activity for {idle_seconds:g} seconds.'
        return None

    def _request(self, kind):
        return _request_host_model(kind, endpoint=self.endpoint, lease_id=self.lease_id,
                                   owner_pid=os.getpid(), timeout=30)

    def poll(self):
        with self._poll_lock:
            if self.stopped:
                return 0
            status = self._request("status_media_process")
            if status.get("state") == "running":
                return None
            self.exit_detail = status.get('detail') or 'Native ComfyUI exited.'
            self.stopped = True
            if self.startup_trace:
                self.startup_trace.mark('host_process_exited', child_pid=self.pid, detail=self.exit_detail[:512])
                self.startup_trace.end_observation()
            return 1

    def wait(self, timeout=None):
        deadline = None if timeout is None else time.monotonic() + timeout
        while True:
            try:
                code = self.poll()
            except (OSError, RuntimeError):
                # An unavailable Host cannot confirm exit. Retain ownership and retry.
                code = None
            if code is not None:
                return code
            if deadline is not None and time.monotonic() >= deadline:
                raise subprocess.TimeoutExpired("native ComfyUI", timeout)
            time.sleep(2)

    def terminate(self):
        if not self.stopped:
            self._request("stop_media_process")
            self.stopped = True

    kill = terminate
