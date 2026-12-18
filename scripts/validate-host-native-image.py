"""Exercise Image start, render and stop through the live Windows Rust Host."""
import json
import time
import urllib.request
from pathlib import Path

BASE = 'http://127.0.0.1:8765'


def request(path, data=None):
    req = urllib.request.Request(BASE + path, data=None if data is None else json.dumps(data).encode(),
                                 headers={'Content-Type': 'application/json'})
    with urllib.request.urlopen(req, timeout=90) as response:
        return json.load(response)


def main():
    initial = request('/api/status')
    if initial['gpu_owner']['current_gpu_owner'] != 'NONE' or request('/api/image/status')['state'] != 'offline':
        raise RuntimeError('Image must be stopped and GPU unowned.')
    started = False
    try:
        response = request('/api/image/start', {})
        if not response.get('ok'):
            raise RuntimeError(response)
        started = True
        deadline = time.monotonic() + 600
        while time.monotonic() < deadline:
            state = request('/api/image/status')['state']
            if state == 'online':
                break
            if state == 'error':
                raise RuntimeError('Image startup failed')
            time.sleep(3)
        else:
            raise TimeoutError('Image startup timed out')
        job = request('/api/image/generate', dict(prompt='A quiet mountain lake at sunrise, detailed landscape photograph',
                      model='sdxl-base-1.0', width=768, height=768, seed=42))['job']
        deadline = time.monotonic() + 1900
        while time.monotonic() < deadline:
            job = request('/api/image/generation/' + job['id'])['job']
            if job['state'] in ('completed', 'error'):
                break
            time.sleep(5)
        else:
            raise TimeoutError('Image render timed out')
        if job['state'] != 'completed':
            raise RuntimeError(job['result'])
        result = job['result']
        print(json.dumps(result, indent=2), flush=True)
    finally:
        if started:
            request('/api/image/stop', {})
            deadline = time.monotonic() + 90
            while time.monotonic() < deadline:
                status = request('/api/status')
                if status['interactive_ai']['image']['state'] == 'offline' and status['gpu_owner']['current_gpu_owner'] == 'NONE':
                    print('Image stopped and GPU ownership released.', flush=True)
                    break
                time.sleep(3)
            else:
                raise RuntimeError('Image resource release was not confirmed')


if __name__ == '__main__':
    main()
