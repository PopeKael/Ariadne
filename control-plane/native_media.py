"""Client for Rust-owned native ComfyUI process trees."""
import os
import subprocess
import time
import urllib.request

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
    def __init__(self, lease_id, endpoint):
        self.lease_id = lease_id
        self.endpoint = endpoint
        self.pid = self._request("start_media_process").get("pid")
        self.stopped = False

    def _request(self, kind):
        return _request_host_model(kind, endpoint=self.endpoint, lease_id=self.lease_id,
                                   owner_pid=os.getpid(), timeout=30)

    def poll(self):
        if self.stopped:
            return 0
        if self._request("status_media_process").get("state") == "running":
            return None
        self.stopped = True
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
