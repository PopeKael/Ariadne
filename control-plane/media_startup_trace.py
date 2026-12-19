"""Best-effort media startup evidence. No extra health or GPU requests."""
import json
import os
from pathlib import Path
import threading
import time
import uuid


class MediaStartupTrace:
    def __init__(self, workload):
        if workload not in ('image', 'video'):
            raise ValueError('Unsupported media workload')
        self.workload = workload
        self.origin = time.monotonic()
        self.run_id = uuid.uuid4().hex
        self.path = Path(os.environ.get('LOCALAPPDATA', '')) / ('Ariadne/logs/' + workload + '-startup') / (self.run_id + '.jsonl')
        self.lock = threading.RLock()
        self.seen = set()
        self.done = threading.Event()
        self.probes = 0
        self.max_probe_ms = 0.0
        self.last_probe_error = None
        self.log_path = None
        self.offset = 0
        self.pending = b''
        self.last_output_at = None
        self.root_pid = None
        self.next_sample_at = None
        self.stage = 'Preparing the workspace'
        self.mark('start_requested')

    def mark(self, phase, **detail):
        # Diagnostics must never prevent startup or resource release.
        with self.lock:
            stages = {
                'host_admission_requested': 'Requesting Rust Host GPU admission',
                'host_admission_granted': 'Launching the managed ComfyUI process',
                'host_spawn_owned': 'Loading Python and ComfyUI dependencies',
                'pytorch_version_reported': 'Initializing ComfyUI and the GPU backend',
                'gpu_device_reported': 'GPU detected, loading ComfyUI components',
                'comfyui_version_reported': 'Loading ComfyUI components',
                'custom_nodes_reported': 'Finishing custom-node initialization',
                'http_server_starting': 'Starting the ComfyUI HTTP listener',
                'http_listener_announced': 'Checking backend readiness',
                'health_ready': 'Verifying the GPU reserve',
                'workspace_ready': 'Ready',
            }
            if self.workload == 'video' and phase in stages:
                self.stage = stages[phase]
            row = {'run_id': self.run_id, 'pid': os.getpid(), 'wall_time_unix_ms': int(time.time() * 1000),
                   'elapsed_ms': round((time.monotonic() - self.origin) * 1000, 3),
                   'phase': phase, 'detail': detail}
            try:
                self.path.parent.mkdir(parents=True, exist_ok=True)
                with self.path.open('a', encoding='utf-8') as output:
                    output.write(json.dumps(row, separators=(',', ':')) + '\n')
            except OSError:
                pass

    def once(self, phase, **detail):
        with self.lock:
            if phase not in self.seen:
                self.seen.add(phase)
                self.mark(phase, **detail)

    def observe(self, path, offset, root_pid=None):
        self.log_path, self.offset = path, offset
        self.root_pid = root_pid
        self.next_sample_at = time.monotonic() + 5
        threading.Thread(target=self._observe_loop, daemon=True, name=f'ariadne-{self.workload}-startup-log').start()

    def progress(self):
        with self.lock:
            return {'stage': self.stage, 'elapsed_seconds': max(0, time.monotonic() - self.origin),
                    'log_idle_seconds': None if self.last_output_at is None else max(0, int(time.monotonic() - self.last_output_at))}

    def _observe_loop(self):
        while not self.done.is_set():
            self.observe_log()
            if self.workload == 'video' and self.next_sample_at is not None and time.monotonic() >= self.next_sample_at:
                self.next_sample_at = time.monotonic() + 15
                try:
                    from media_startup_metrics import process_tree_sample
                    counters = process_tree_sample(self.root_pid)
                except Exception:
                    counters = {}
                self.mark('startup_sample', log_idle_seconds=round(time.monotonic() - (self.last_output_at or self.origin), 1),
                          **counters)
            self.done.wait(0.5)

    def observe_log(self):
        # These timestamps are first observations of log lines, not internal execution times.
        with self.lock:
            if self.log_path is None:
                return
            try:
                with self.log_path.open('rb') as log:
                    if os.fstat(log.fileno()).st_size < self.offset:
                        self.offset, self.pending = 0, b''
                        self.once('native_log_truncated')
                    log.seek(self.offset)
                    data = log.read(262144)
                    self.offset = log.tell()
            except OSError:
                return
            if not data:
                return
            self.last_output_at = time.monotonic()
            self.once('native_log_first_output', observed=True)
            lines = (self.pending + data).split(b'\n')
            self.pending = lines.pop()[-4096:]
            markers = ((b'pytorch version:', 'pytorch_version_reported'),
                       (b'device: ', 'gpu_device_reported'),
                       (b'comfyui version:', 'comfyui_version_reported'),
                       (b'import times for custom nodes', 'custom_nodes_reported'),
                       (b'starting server', 'http_server_starting'),
                       (b'to see the gui go to:', 'http_listener_announced'),
                       (b'requested to load ', 'model_load_reported'))
            for line in lines:
                lowered = line.lower()
                for marker, phase in markers:
                    if marker in lowered:
                        self.once(phase, observed=True)

    def health_probe(self, duration_ms, error=None):
        with self.lock:
            if 'health_ready' in self.seen:
                return
            self.probes += 1
            self.max_probe_ms = max(self.max_probe_ms, duration_ms)
            if error is not None:
                self.last_probe_error = type(error).__name__
            self.once('health_first_probe', duration_ms=round(duration_ms, 3), error=self.last_probe_error)
            if error is None:
                self.observe_log()
                self.mark('health_ready', probes=self.probes, max_probe_ms=round(self.max_probe_ms, 3),
                          last_error=self.last_probe_error, duration_ms=round(duration_ms, 3))
                self.seen.add('health_ready')
                self.done.set()

    def end_observation(self):
        self.observe_log()
        self.done.set()


class ImageStartupTrace(MediaStartupTrace):
    def __init__(self):
        super().__init__('image')


class VideoStartupTrace(MediaStartupTrace):
    def __init__(self):
        super().__init__('video')
