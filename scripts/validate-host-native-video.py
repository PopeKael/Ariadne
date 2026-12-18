"""Validate native video via the live control plane and Rust Host on Windows.

Requires an idle, running Host with native video enabled.
Writes measurements and results to the ignored control-plane runtime directory.
"""
import json
import argparse
import math
import shutil
import struct
import subprocess
import tempfile
import time
import urllib.error
import urllib.parse
import urllib.request
import zlib
from pathlib import Path

BASE = 'http://127.0.0.1:8765'
RECORD = Path(__file__).resolve().parents[1] / 'control-plane/runtime/native-video-host-acceptance.json'


def request(path, data=None, content_type='application/json'):
    req = urllib.request.Request(BASE + path, data=data, headers={'Content-Type': content_type})
    try:
        with urllib.request.urlopen(req, timeout=90) as response:
            return json.load(response)
    except urllib.error.HTTPError as exc:
        raise RuntimeError(f'{path}: HTTP {exc.code}: {exc.read().decode(errors="replace")[:1000]}') from exc


def memory():
    command = ("$os=Get-CimInstance Win32_OperatingSystem; "
               "$gpu=Get-Counter '\\GPU Adapter Memory(*)\\Dedicated Usage'; "
               "@{timestamp=(Get-Date).ToString('o'); free_ram_bytes=[long]$os.FreePhysicalMemory*1024; "
               "free_virtual_bytes=[long]$os.FreeVirtualMemory*1024; "
               "gpu_dedicated_used_bytes=[long](($gpu.CounterSamples | Measure-Object CookedValue -Sum).Sum)} | ConvertTo-Json -Compress")
    return json.loads(subprocess.check_output(['powershell.exe', '-NoProfile', '-Command', command], text=True))


def status():
    return request('/api/status')


def video_state():
    return status()['interactive_ai']['wan2gp']['state']


def form(source=None, frames=49, width=576, height=384, fps=16, seed=42):
    def chunk(kind, data):
        return struct.pack('>I', len(data)) + kind + data + struct.pack('>I', zlib.crc32(kind + data) & 0xffffffff)
    source_width, source_height = 384, 256
    rows = []
    for y in range(source_height):
        row = bytearray([0])
        for x in range(source_width):
            ridge = 119 + 20 * math.sin(x / 42) + 10 * math.sin(x / 19)
            if y > 170:
                color = (36, 91 + (y % 9), 113 + (y % 7))
            elif y >= ridge:
                color = (48, 87, 82)
            elif (x - 285) ** 2 + (y - 55) ** 2 < 20 ** 2:
                color = (255, 214, 133)
            else:
                color = (91 + y // 4, 151 + y // 5, 210 + y // 6)
            row.extend(color)
        rows.append(row)
    png = (b'\x89PNG\r\n\x1a\n' + chunk(b'IHDR', struct.pack('>IIBBBBB', source_width, source_height, 8, 2, 0, 0, 0))
           + chunk(b'IDAT', zlib.compress(b''.join(rows))) + chunk(b'IEND', b''))
    if source:
        png = Path(source).read_bytes()
    boundary = 'ariadne-native-acceptance'
    body = b''
    for key, value in dict(prompt='A gentle camera pan across a mountain lake at sunrise, ripples on the water',
                           negative='blur', width=width, height=height, frames=frames, fps=fps, seed=seed).items():
        body += f'--{boundary}\r\nContent-Disposition: form-data; name="{key}"\r\n\r\n{value}\r\n'.encode()
    body += (f'--{boundary}\r\nContent-Disposition: form-data; name="image"; filename="test.png"\r\n'
             'Content-Type: image/png\r\n\r\n').encode() + png + f'\r\n--{boundary}--\r\n'.encode()
    return body, 'multipart/form-data; boundary=' + boundary


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--source', help='Optional PNG source for visual acceptance')
    parser.add_argument('--frames', type=int, default=49)
    parser.add_argument('--runs', type=int, default=2)
    parser.add_argument('--record', type=Path, default=RECORD)
    args = parser.parse_args()
    record = {'samples': [], 'renders': [], 'result': 'failed'}
    started = False
    try:
        initial = status()
        if initial['interactive_ai']['wan2gp']['state'] != 'offline' or initial['gpu_owner']['current_gpu_owner'] != 'NONE':
            raise RuntimeError('Video must be stopped and the GPU unowned before testing.')
        record['before'] = memory()
        response = request('/api/wan2gp/start', b'{}')
        if not response.get('ok'):
            raise RuntimeError(f'Host admission failed: {response}')
        started = True
        deadline = time.monotonic() + 650
        while time.monotonic() < deadline:
            state = video_state()
            if state == 'online':
                break
            if state == 'error':
                raise RuntimeError('Native video startup failed.')
            time.sleep(5)
        else:
            raise TimeoutError('Native video startup timed out.')
        record['samples'].append(memory())
        for index in range(args.runs):
            body, content_type = form(args.source, args.frames, seed=42 + index)
            job = request('/api/video/generate', body, content_type)['job']
            job_id = job['id']
            start = time.monotonic()
            deadline = start + 3700
            while time.monotonic() < deadline:
                job = request('/api/video/job')['job']
                if job['id'] != job_id:
                    raise RuntimeError('The active video job changed.')
                if job['state'] in ('completed', 'error'):
                    break
                record['samples'].append(memory())
                time.sleep(10)
            else:
                raise TimeoutError('Video generation timed out.')
            if job['state'] != 'completed':
                raise RuntimeError(str(job.get('result')))
            filename = job['result']['filename']
            result = {'filename': filename, 'seconds': time.monotonic() - start, 'seed': 42 + index}
            record['renders'].append(result)
            url = BASE + '/api/video/output?' + urllib.parse.urlencode({'filename': filename})
            with tempfile.TemporaryDirectory() as directory:
                path = Path(directory) / 'test.mp4'
                with urllib.request.urlopen(url, timeout=90) as source, path.open('wb') as target:
                    shutil.copyfileobj(source, target)
                result['video_bytes'] = path.stat().st_size
                with path.open('rb') as stream:
                    if b'ftyp' not in stream.read(32):
                        raise RuntimeError('Output is not an MP4 container.')
                probe = shutil.which('ffprobe')
                if probe:
                    result['ffprobe'] = json.loads(subprocess.check_output([
                        probe, '-v', 'error', '-show_entries',
                        'stream=codec_name,codec_type,width,height,r_frame_rate,duration,nb_frames:format=duration,size',
                        '-of', 'json', str(path)], text=True))
                    if not any(s.get('codec_type') == 'video' for s in result['ffprobe'].get('streams', [])):
                        raise RuntimeError('Output contains no video stream.')
                ffmpeg = shutil.which('ffmpeg')
                if ffmpeg:
                    subprocess.run([ffmpeg, '-v', 'error', '-i', str(path), '-f', 'null', '-'],
                                   check=True, capture_output=True)
                    result['decoded'] = True
            print(f'Rendered {filename} in {result["seconds"]:.1f}s', flush=True)
        record['result'] = 'rendered'
    except Exception as exc:
        record['error'] = str(exc)[:2000]
    finally:
        if started:
            record['stop'] = request('/api/wan2gp/stop', b'{}')
            deadline = time.monotonic() + 90
            while time.monotonic() < deadline:
                current = status()
                if current['interactive_ai']['wan2gp']['state'] == 'offline' and current['gpu_owner']['current_gpu_owner'] == 'NONE':
                    record['released'] = True
                    break
                time.sleep(3)
        record['after'] = memory()
        args.record.parent.mkdir(parents=True, exist_ok=True)
        args.record.write_text(json.dumps(record, indent=2), encoding='utf-8')
        summary = {k: v for k, v in record.items() if k not in ('samples', 'renders')}
        summary['renders'] = [{k: v for k, v in item.items() if k != 'ffprobe'} for item in record['renders']]
        print(json.dumps(summary, indent=2), flush=True)
    if record['result'] != 'rendered' or not record.get('released') or not record.get('stop', {}).get('ok'):
        raise SystemExit(1)


if __name__ == '__main__':
    main()
