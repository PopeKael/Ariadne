"""Wan 2.2 I2V API workflow, based on the installed ComfyUI blueprint."""
import json
import math
import os
import shutil
import subprocess
import tempfile
import time
import urllib.parse
import urllib.request
import uuid
from pathlib import Path

MIN_FREE_COMMIT = 2 * 1024**3
NATIVE_FPS = 16
LTX_FPS = 24


def frames_for_duration(seconds):
    return 4 * math.ceil(max(0, math.ceil(seconds * NATIVE_FPS) - 1) / 4) + 1


def frames_for_playback(seconds, fps):
    """Smallest Wan 4n+1 frame count covering the requested playback time."""
    if not math.isfinite(seconds) or not 1 <= seconds <= 5 or not 1 <= fps <= 30:
        raise ValueError('Choose 1–5 seconds and 1–30 playback fps.')
    frames = 4 * math.ceil(max(0, math.ceil(seconds * fps) - 1) / 4) + 1
    if frames > 81:
        raise ValueError('This duration and FPS require more than 81 frames. Reduce either setting.')
    return frames


def probe(path):
    executable = shutil.which('ffprobe')
    if not executable:
        raise RuntimeError('FFprobe is required to verify video output.')
    result = subprocess.run([executable, '-v', 'error', '-show_streams', '-show_format', '-of', 'json', str(path)],
                            check=True, capture_output=True, text=True)
    data = json.loads(result.stdout)
    video = next(s for s in data['streams'] if s['codec_type'] == 'video')
    from fractions import Fraction
    from math import gcd
    w, h = video['width'], video['height']
    divisor = gcd(w, h)
    return dict(width=w, height=h, aspect_ratio=f'{w//divisor}:{h//divisor}',
                fps=float(Fraction(video['avg_frame_rate'])), frames=int(video['nb_frames']),
                duration=float(video['duration']), audio_present=any(s['codec_type']=='audio' for s in data['streams']))


def windows_free_commit():
    """Return available system commit, or None on non-Windows test hosts."""
    if os.name != 'nt':
        return None
    import ctypes
    from ctypes import wintypes

    class MemoryStatus(ctypes.Structure):
        _fields_ = [('length', wintypes.DWORD), ('load', wintypes.DWORD)] + [
            (name, ctypes.c_ulonglong) for name in ('total_phys', 'avail_phys', 'total_page',
                'avail_page', 'total_virtual', 'avail_virtual', 'avail_extended')]

    status = MemoryStatus()
    status.length = ctypes.sizeof(status)
    if not ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(status)):
        raise OSError('Cannot verify Windows commit headroom.')
    return status.avail_page

ENCODER = "umt5_xxl_fp8_e4m3fn_scaled.safetensors"
TI2V_MODEL = "wan2.2_ti2v_5B_fp16.safetensors"
TI2V_VAE = "wan2.2_vae.safetensors"
I2V_HIGH = "Wan2.2-I2V-A14B-HighNoise-Q4_K_M.gguf"
I2V_LOW = "Wan2.2-I2V-A14B-LowNoise-Q4_K_M.gguf"
I2V_VAE = "wan_2.1_vae.safetensors"
HIGH_LORA = "wan2.2_i2v_lightx2v_4steps_lora_v1_high_noise.safetensors"
LOW_LORA = "wan2.2_i2v_lightx2v_4steps_lora_v1_low_noise.safetensors"


def i2v_workflow(image, prompt, negative, width, height, frames, fps, seed, prefix, end_image=None):
    """Stock ComfyUI Wan 2.2 A14B I2V with GGUF and four-step LightX2V."""
    if width < 16 or height < 16 or width % 16 or height % 16 or frames < 1 or (frames - 1) % 4:
        raise ValueError('Wan dimensions must be multiples of 16 and frames must be 4n+1.')
    if end_image is not None and frames < 5:
        raise ValueError('Start and end conditioning requires at least five frames.')
    def node(kind, **inputs):
        return {'class_type': kind, 'inputs': inputs}
    graph = {
        '1': node('LoadImage', image=image),
        '2': node('CLIPLoader', clip_name=ENCODER, type='wan', device='default'),
        '3': node('VAELoader', vae_name=I2V_VAE),
        '4': node('UnetLoaderGGUF', unet_name=I2V_HIGH),
        '5': node('UnetLoaderGGUF', unet_name=I2V_LOW),
        '6': node('LoraLoaderModelOnly', model=['4', 0], lora_name=HIGH_LORA, strength_model=1.0),
        '7': node('LoraLoaderModelOnly', model=['5', 0], lora_name=LOW_LORA, strength_model=1.0),
        '8': node('ModelSamplingSD3', model=['6', 0], shift=5.0),
        '9': node('ModelSamplingSD3', model=['7', 0], shift=5.0),
        '10': node('CLIPTextEncode', clip=['2', 0], text=prompt),
        '11': node('CLIPTextEncode', clip=['2', 0], text=negative),
        '12': node('WanImageToVideo', positive=['10', 0], negative=['11', 0], vae=['3', 0],
                   start_image=['1', 0], width=width, height=height, length=frames, batch_size=1),
        '13': node('KSamplerAdvanced', model=['8', 0], positive=['12', 0], negative=['12', 1],
                   latent_image=['12', 2], add_noise='enable', noise_seed=seed, steps=4, cfg=1.0,
                   sampler_name='euler', scheduler='simple', start_at_step=0, end_at_step=2,
                   return_with_leftover_noise='enable'),
        '14': node('KSamplerAdvanced', model=['9', 0], positive=['12', 0], negative=['12', 1],
                   latent_image=['13', 0], add_noise='disable', noise_seed=0, steps=4, cfg=1.0,
                   sampler_name='euler', scheduler='simple', start_at_step=2, end_at_step=4,
                   return_with_leftover_noise='disable'),
        '15': node('VAEDecode', samples=['14', 0], vae=['3', 0]),
        '16': node('CreateVideo', images=['15', 0], fps=float(fps)),
        '17': node('SaveVideo', video=['16', 0], filename_prefix=prefix, format='auto', codec='auto'),
    }
    if end_image is not None:
        graph['12']['class_type'] = 'WanFirstLastFrameToVideo'
        if end_image == image:
            graph['12']['inputs']['end_image'] = ['1', 0]
        else:
            graph['18'] = node('LoadImage', image=end_image)
            graph['12']['inputs']['end_image'] = ['18', 0]
    return graph


def ti2v_workflow(image, prompt, negative, width, height, frames, fps, seed, prefix):
    """Single-model Wan 2.2 workflow from Comfy-Org's 5B TI2V template."""
    if width < 32 or height < 32 or width % 32 or height % 32 or frames < 1 or (frames - 1) % 4:
        raise ValueError('Dimensions must be multiples of 32 and frames must be 4n+1.')
    def node(kind, **inputs):
        return {'class_type': kind, 'inputs': inputs}
    return {
        '1': node('LoadImage', image=image),
        '2': node('CLIPLoader', clip_name=ENCODER, type='wan', device='default'),
        '3': node('VAELoader', vae_name=TI2V_VAE),
        '4': node('UNETLoader', unet_name=TI2V_MODEL, weight_dtype='default'),
        '5': node('CLIPTextEncode', clip=['2', 0], text=prompt),
        '6': node('CLIPTextEncode', clip=['2', 0], text=negative),
        '7': node('Wan22ImageToVideoLatent', vae=['3', 0], start_image=['1', 0],
                  width=width, height=height, length=frames, batch_size=1),
        '8': node('ModelSamplingSD3', model=['4', 0], shift=8.0),
        '9': node('KSampler', model=['8', 0], positive=['5', 0], negative=['6', 0],
                  latent_image=['7', 0], seed=seed, steps=20, cfg=5.0,
                  sampler_name='uni_pc', scheduler='simple', denoise=1.0),
        '10': node('VAEDecode', samples=['9', 0], vae=['3', 0]),
        '11': node('CreateVideo', images=['10', 0], fps=float(fps)),
        '12': node('SaveVideo', video=['11', 0], filename_prefix=prefix,
                   format='mp4', codec='auto'),
    }


def ltx_workflow(image, prompt, negative, width, height, frames, seed, prefix):
    """The LTX 2B v0.9.5 graph used in the native comparison lab."""
    if min(width, height) < 64 or width % 32 or height % 32 or frames < 9 or (frames-1) % 8:
        raise ValueError('LTX requires 32-pixel dimensions and 8n+1 frames, at least 9.')
    def node(kind, **inputs):
        return {'class_type': kind, 'inputs': inputs}
    return {
        '1': node('LoadImage', image=image),
        '2': node('CheckpointLoaderSimple', ckpt_name='ltx-video-2b-v0.9.5.safetensors'),
        '3': node('CLIPLoader', clip_name='t5xxl_fp16.safetensors', type='ltxv', device='default'),
        '4': node('CLIPTextEncode', clip=['3', 0], text=prompt),
        '5': node('CLIPTextEncode', clip=['3', 0], text=negative),
        '6': node('LTXVImgToVideo', positive=['4', 0], negative=['5', 0], vae=['2', 2],
                  image=['1', 0], width=width, height=height, length=frames, batch_size=1, strength=0.15),
        '7': node('LTXVConditioning', positive=['6', 0], negative=['6', 1], frame_rate=float(LTX_FPS)),
        '8': node('LTXVScheduler', steps=30, max_shift=2.05, base_shift=0.95, stretch=True, terminal=0.1, latent=['6', 2]),
        '9': node('KSamplerSelect', sampler_name='euler'),
        '10': node('SamplerCustom', model=['2', 0], add_noise=True, noise_seed=seed, cfg=3.0,
                   positive=['7', 0], negative=['7', 1], sampler=['9', 0], sigmas=['8', 0], latent_image=['6', 2]),
        '11': node('VAEDecode', samples=['10', 0], vae=['2', 2]),
        '12': node('CreateVideo', images=['11', 0], fps=float(LTX_FPS)),
        '13': node('SaveVideo', video=['12', 0], filename_prefix=prefix, format='auto', codec='auto'),
    }


def upload_image(base, payload, suffix):
    name = f"ariadne-{uuid.uuid4().hex}{suffix}"
    boundary = uuid.uuid4().hex
    body = (f"--{boundary}\r\nContent-Disposition: form-data; name=\"image\"; filename=\"{name}\"\r\n"
            "Content-Type: application/octet-stream\r\n\r\n").encode() + payload
    body += f"\r\n--{boundary}--\r\n".encode()
    request = urllib.request.Request(base + "/upload/image", data=body,
        headers={"Content-Type": f"multipart/form-data; boundary={boundary}"})
    with urllib.request.urlopen(request, timeout=30) as response:
        result = json.load(response)
    return result["name"]


def render(base, image_bytes, suffix, options, output_dir, progress=lambda **kw: None, audio=None, alive=lambda: True,
           before_save=lambda: None, on_memory_pressure=lambda: None, client_id=None, cancelled=lambda: False,
           upscale=False, identity=None, provenance=None, model='wan', output_size=None, end_image=None):
    def check_commit():
        available = windows_free_commit()
        if available is not None and available < MIN_FREE_COMMIT:
            on_memory_pressure()
            raise RuntimeError('Video stopped because Windows commit headroom fell below 2 GiB.')

    check_commit()
    if cancelled():
        raise RuntimeError('Video cancelled before submission.')
    conditioning = options.get('conditioning', 'start')
    if conditioning not in ('start', 'start_end', 'loop') or (model != 'wan' and conditioning != 'start'):
        raise ValueError('Frame conditioning is available for Wan only.')
    if conditioning == 'start_end' and not end_image:
        raise ValueError('An end frame is required.')
    if conditioning != 'start' and options['frames'] < 5:
        raise ValueError('Start and end conditioning requires at least five frames.')
    image = upload_image(base, image_bytes, suffix)
    end_name = None
    if conditioning == 'loop':
        end_name = image
    elif conditioning == 'start_end':
        end_name = upload_image(base, end_image[0], end_image[1])
    prefix = "ariadne-video/" + uuid.uuid4().hex
    native_fps = LTX_FPS if model == 'ltx' else NATIVE_FPS
    # Direct timing writes every generated frame at the selected playback rate.
    # Legacy requests keep their duration-preserving FPS conversion.
    encode_fps = options['fps'] if options.get('frame_timing') == 'direct' else native_fps
    if model == 'ltx':
        graph = ltx_workflow(image, options['prompt'], options.get('negative', ''), options['width'],
                             options['height'], options['frames'], options['seed'], prefix)
    else:
        graph = i2v_workflow(image, options["prompt"], options.get("negative", ""), options["width"],
                             options["height"], options["frames"], encode_fps, options["seed"], prefix, end_name)
    request = urllib.request.Request(base + "/prompt", data=json.dumps({"prompt": graph, "client_id": client_id,
                                     "prompt_id": client_id or str(uuid.uuid4())}).encode(),
                                     headers={"Content-Type": "application/json"})
    with urllib.request.urlopen(request, timeout=30) as response:
        submitted = json.load(response)
    prompt_id = submitted.get("prompt_id")
    if not prompt_id:
        raise RuntimeError(f"ComfyUI rejected video workflow: {submitted}")
    deadline = time.monotonic() + 3600
    while time.monotonic() < deadline:
        if cancelled():
            # The engine is exclusively owned by this admitted media workload.
            interrupt = urllib.request.Request(base + '/interrupt', data=b'{}', headers={'Content-Type': 'application/json'})
            try:
                urllib.request.urlopen(interrupt, timeout=10).close()
            finally:
                on_memory_pressure()
            raise RuntimeError('Video cancelled; managed engine stopped.')
        check_commit()
        if not alive():
            raise RuntimeError("ComfyUI exited during video generation.")
        try:
            with urllib.request.urlopen(base + "/history/" + urllib.parse.quote(prompt_id), timeout=15) as response:
                history = json.load(response).get(prompt_id, {})
        except (OSError, ValueError):
            time.sleep(2)
            continue
        status = history.get("status") or {}
        if status.get("status_str") == "error":
            messages = status.get('messages') or []
            detail = messages[-1][1] if messages and len(messages[-1]) > 1 else {}
            raise RuntimeError(f"ComfyUI video failed at {detail.get('node_type', 'unknown node')}: "
                               f"{str(detail.get('exception_message') or 'Unknown error')[:500]}")
        for output in (history.get("outputs") or {}).values():
            for items in output.values():
                if not isinstance(items, list):
                    continue
                for item in items:
                    if not isinstance(item, dict) or not str(item.get("filename", "")).lower().endswith(".mp4"):
                        continue
                    progress(stage='Releasing models and saving video', step=None, total_steps=None)
                    before_save()
                    if cancelled():
                        raise RuntimeError('Video cancelled before saving.')
                    query = urllib.parse.urlencode({key: item.get(key, "") for key in ("filename", "subfolder", "type")})
                    output_dir = Path(output_dir)
                    output_dir.mkdir(parents=True, exist_ok=True)
                    target = output_dir / ((identity['filename_stem'] if identity else f'ariadne-video-{prompt_id}') + '.mp4')
                    with urllib.request.urlopen(base + "/view?" + query, timeout=60) as response:
                        with target.open("xb") as stream:
                            shutil.copyfileobj(response, stream)
                    crop = options.get('crop')
                    if model != 'ltx' and (upscale or crop or options['fps'] != encode_fps):
                        stage = ('Cropping and scaling video' if crop and upscale else 'Scaling video' if upscale
                                 else 'Cropping video' if crop else 'Converting playback frame rate')
                        progress(stage=stage, step=None, total_steps=None)
                        ffmpeg = shutil.which('ffmpeg')
                        if not ffmpeg:
                            raise RuntimeError('FFmpeg is required for production upscaling.')
                        scaled = target.with_suffix('.scaled.mp4')
                        try:
                            filters = []
                            if crop:
                                filters.append(f"crop={crop['width']}:{crop['height']}:{crop['x']}:{crop['y']}")
                            if upscale:
                                ow, oh = output_size or (1280, 720)
                                if not crop and (options['width'], options['height'], ow, oh) == (640, 384, 1280, 720):
                                    filters.append('crop=640:360')
                                filters.extend([f'scale={ow}:{oh}:flags=lanczos', 'setsar=1'])
                            if options['fps'] != encode_fps:
                                filters.append(f"fps={options['fps']}")
                            subprocess.run([ffmpeg, '-v', 'error', '-y', '-i', str(target),
                                '-vf', ','.join(filters),
                                '-c:v', 'libx264', '-pix_fmt', 'yuv420p', str(scaled)], check=True, capture_output=True)
                            os.replace(scaled, target)
                        finally:
                            scaled.unlink(missing_ok=True)
                    if audio:
                        audio_name, audio_bytes = audio
                        ffmpeg = shutil.which("ffmpeg")
                        if not ffmpeg:
                            raise RuntimeError("FFmpeg is required to attach audio.")
                        with tempfile.TemporaryDirectory() as temporary:
                            source = Path(temporary) / ("audio" + Path(audio_name).suffix.lower())
                            source.write_bytes(audio_bytes)
                            muxed = target.with_suffix(".mux.mp4")
                            try:
                                subprocess.run([ffmpeg, "-v", "error", "-y", "-i", str(target), "-i", str(source),
                                                "-map", "0:v:0", "-map", "1:a:0", "-c:v", "copy",
                                                "-c:a", "aac", "-af", "apad", "-shortest", str(muxed)], check=True, capture_output=True)
                                os.replace(muxed, target)
                            finally:
                                muxed.unlink(missing_ok=True)
                    record = {**(provenance or {}), "workflow": 'ltx-video-2b-v0.9.5' if model == 'ltx' else 'wan-2.2-i2v-a14b-q4-k-m', "prompt_id": prompt_id, **options}
                    if identity:
                        from media_assets import tag_video
                        ffmpeg = shutil.which('ffmpeg')
                        if not ffmpeg:
                            raise RuntimeError('FFmpeg is required to embed video metadata.')
                        progress(stage='Embedding video metadata', step=None, total_steps=None)
                        tag_video(target, identity, record, ffmpeg)
                    target.with_suffix(".json").write_text(json.dumps(record, ensure_ascii=False, indent=2), encoding="utf-8")
                    return target
        time.sleep(2)
    raise TimeoutError("Video render did not complete within one hour.")
