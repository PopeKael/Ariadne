"""Short HTTP requests around a background render; ComfyUI supplies real progress."""
from __future__ import annotations

from contextlib import contextmanager
import copy
import json
import threading
import time
import uuid
import re
from pathlib import Path
from comfy_socket import ComfySocket


class ImageJobs:
    def __init__(self, media="image", archive=None):
        self.media = media
        self.lock = threading.RLock()
        self.jobs = {}
        self.latest = None
        self.archive = Path(archive) if archive else None
        self.cancel_events = {}
        if self.archive and self.archive.exists():
            for path in sorted(self.archive.glob('*.json'), key=lambda p: p.stat().st_mtime):
                try:
                    job = json.loads(path.read_text(encoding='utf-8'))
                    self.jobs[job['id']] = job
                    self.latest = job['id']
                except (OSError, ValueError, KeyError):
                    continue

    def cancel(self, job_id):
        with self.lock:
            event = self.cancel_events.get(job_id)
            if not event:
                return False
            event.set()
            return True

    def history(self):
        with self.lock:
            records = dict(self.jobs)
            if self.archive and self.archive.exists():
                for path in self.archive.glob('*.json'):
                    if path.stem in records:
                        continue
                    try:
                        record = json.loads(path.read_text(encoding='utf-8'))
                        records[record['id']] = record
                    except (OSError, ValueError, KeyError):
                        continue
            return [{'id': j['id'], 'state': j['state'], 'started_at': j['started_at']}
                    for j in sorted(records.values(), key=lambda j: j['started_at'], reverse=True)
                    if j.get('finished_at')]

    def snapshot(self, job_id=None):
        with self.lock:
            job = self.jobs.get(job_id or self.latest)
            if job is None and self.archive and job_id and re.fullmatch(r'[a-f0-9]{32}', job_id):
                try:
                    job = json.loads((self.archive / (job_id + '.json')).read_text(encoding='utf-8'))
                except (OSError, ValueError):
                    pass
            if job is None:
                return None
            result = copy.deepcopy(job)
            result['elapsed_seconds'] = round((job.get('finished_at') or time.time()) - job['started_at'], 1)
            changes = [e for e in job.get('events', []) if 'step' not in e]
            result['stage_timings'] = []
            for index, event in enumerate(changes):
                end = changes[index + 1]['at'] if index + 1 < len(changes) else job.get('finished_at') or time.time()
                result['stage_timings'].append({'stage': event['stage'], 'seconds': round(max(0, end-event['at']), 2)})
            start = next((e['at'] for e in changes if e['stage'].startswith('Submitting ')), None)
            end = next((e['at'] for e in changes if 'saving' in e['stage'].lower()), None)
            if start is not None and end is not None:
                result['generation_seconds'] = round(max(0, end-start), 2)
            return result

    def start(self, body, generate, *, on_queued=None):
        with self.lock:
            request_id = str(body.get('request_id') or uuid.uuid4().hex)
            if not re.fullmatch(r'[a-f0-9]{32}', request_id):
                return {'ok': False, 'message': 'Invalid request ID.'}, 400
            if request_id in self.jobs:
                return {'ok': True, 'job': self.snapshot(request_id)}, 202
            current = self.snapshot()
            if current and current['state'] in {'queued', 'running'}:
                return {'ok': False, 'message': f'A {self.media} is already rendering.', 'job': current}, 409
            job = {'id': request_id, 'state': 'queued', 'stage': 'Waiting for GPU',
                   'started_at': time.time(), 'step': None, 'total_steps': None,
                   'events': [{'stage': 'Waiting for GPU', 'at': time.time()}]}
            event = threading.Event()
            self.cancel_events[request_id] = event
            body = dict(body, _cancel_event=event)
            self.jobs[request_id] = job
            self.latest = request_id
            # Bound retained results without discarding the current job.
            while len(self.jobs) > 32:
                del self.jobs[next(iter(self.jobs))]
            if on_queued:
                on_queued()

        def update(**values):
            with self.lock:
                if values.get('stage') and values['stage'] != job.get('stage'):
                    job['events'].append({'stage': values['stage'], 'at': time.time()})
                if values.get('step') is not None:
                    values['step_at'] = time.time()
                    if values['step'] != job.get('step'):
                        job['events'].append({'stage': values.get('stage', job.get('stage')), 'at': time.time(),
                                              'step': values['step'], 'total_steps': values.get('total_steps')})
                job.update(values)

        def run():
            update(state='running', stage=f'Checking {self.media} engine')
            try:
                result, status = generate(body, on_progress=update)
            except Exception as exc:
                result, status = {'ok': False, 'message': f'{self.media.title()} generation failed: {exc}'}, 500
            update(state='completed' if result.get('ok') else 'cancelled' if event.is_set() else 'error',
                   stage='Complete' if result.get('ok') else 'Cancelled' if event.is_set() else 'Failed',
                   result=result, http_status=status, finished_at=time.time())
            with self.lock:
                self.cancel_events.pop(request_id, None)
                if self.archive:
                    try:
                        self.archive.mkdir(parents=True, exist_ok=True)
                        (self.archive / (request_id + '.json')).write_text(json.dumps(job), encoding='utf-8')
                    except OSError as exc:
                        job['archive_error'] = str(exc)

        threading.Thread(target=run, name='image-generation', daemon=True).start()
        return {'ok': True, 'job': self.snapshot(request_id)}, 202


def event_progress(message, prompt_id, media='image', current_node=None):
    data = message.get('data') or {}
    if data.get('prompt_id') != prompt_id:
        return {}
    event = message.get('type')
    if event == 'progress':
        node = str(data.get('node') or current_node or '')
        stage = ({'13': 'Sampling high noise', '14': 'Sampling low noise'}.get(node)
                 if media == 'video' else None) or f'Sampling {media}'
        return {'stage': stage, 'step': data.get('value'), 'total_steps': data.get('max')}
    if event == 'executing':
        if media == 'ltx':
            stages = {'1':'Preparing source', '2':'Loading LTX checkpoint', '3':'Loading text encoder',
                      '4':'Encoding prompt', '5':'Encoding negative prompt', '6':'Preparing video latent',
                      '7':'Conditioning video', '8':'Preparing scheduler', '9':'Preparing sampler',
                      '10':'Sampling video', '11':'Decoding video', '12':'Encoding video', '13':'Saving engine output'}
            return {'stage': stages.get(str(data.get('node')), 'Preparing workflow'), 'step': None, 'total_steps': None}
        if media == 'video':
            stages = {'1': 'Preparing source', '2': 'Loading text encoder', '3': 'Loading VAE',
                      '4': 'Loading high noise model', '5': 'Loading low noise model',
                      '6': 'Preparing high noise model', '7': 'Preparing low noise model',
                      '10': 'Encoding prompt', '11': 'Encoding negative prompt',
                      '12': 'Preparing video latent', '13': 'Sampling high noise',
                      '14': 'Sampling low noise', '15': 'Decoding video',
                      '16': 'Encoding video', '17': 'Saving video'}
            return {'stage': stages.get(str(data.get('node')), 'Preparing workflow'),
                    'step': None, 'total_steps': None}
        stages = {'4': 'Loading SDXL checkpoint', '5': 'Preparing image canvas',
                  '6': 'Encoding prompt', '7': 'Encoding negative prompt',
                  '3': 'Loading diffusion model / sampling', '8': 'Decoding image', '9': 'Saving engine output'}
        return {'stage': stages.get(str(data.get('node')), 'Collecting rendered image'),
                'step': None, 'total_steps': None}
    return {}


@contextmanager
def comfy_progress(engine_url, client_id, on_progress, media='image'):
    try:
        ws = ComfySocket(engine_url, client_id).__enter__()
    except (OSError, ValueError) as exc:
        on_progress(stage=f'Live progress unavailable: {exc}', step=None, total_steps=None)
        yield
        return
    stop = threading.Event()
    try:
        def listen():
            current = None
            current_node = None
            while not stop.is_set():
                try:
                    raw = ws.recv(timeout=1)
                    if isinstance(raw, str):
                        message = json.loads(raw)
                        data = message.get('data') or {}
                        if message.get('type') == 'executing':
                            current = data.get('prompt_id') if data.get('node') is not None else None
                            current_node = data.get('node') if current == client_id else None
                        if message.get('type') == 'progress' and not data.get('prompt_id') and current == client_id:
                            message['data'] = dict(data, prompt_id=client_id)
                        progress = event_progress(message, client_id, media, current_node)
                        if progress:
                            on_progress(**progress)
                except TimeoutError:
                    continue
                except Exception as exc:
                    if not stop.is_set():
                        on_progress(stage=f'Live progress disconnected: {exc}', step=None, total_steps=None)
                    break
        thread = threading.Thread(target=listen, name='image-progress', daemon=True)
        thread.start()
        yield
    finally:
        stop.set()
        thread.join(timeout=2)
        ws.__exit__(None, None, None)
