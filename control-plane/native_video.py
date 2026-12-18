"""Wan 2.2 I2V API workflow, based on the installed ComfyUI blueprint."""
import json
import os
import shutil
import subprocess
import tempfile
import time
import urllib.parse
import urllib.request
import uuid
from pathlib import Path

ENCODER = "umt5_xxl_fp8_e4m3fn_scaled.safetensors"
TI2V_MODEL = "wan2.2_ti2v_5B_fp16.safetensors"
TI2V_VAE = "wan2.2_vae.safetensors"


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
           before_save=lambda: None):
    image = upload_image(base, image_bytes, suffix)
    prefix = "ariadne-video/" + uuid.uuid4().hex
    graph = ti2v_workflow(image, options["prompt"], options.get("negative", ""), options["width"],
                     options["height"], options["frames"], options["fps"], options["seed"], prefix)
    request = urllib.request.Request(base + "/prompt", data=json.dumps({"prompt": graph}).encode(),
                                     headers={"Content-Type": "application/json"})
    with urllib.request.urlopen(request, timeout=30) as response:
        submitted = json.load(response)
    prompt_id = submitted.get("prompt_id")
    if not prompt_id:
        raise RuntimeError(f"ComfyUI rejected video workflow: {submitted}")
    progress(stage="Rendering video")
    deadline = time.monotonic() + 3600
    while time.monotonic() < deadline:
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
                    before_save()
                    query = urllib.parse.urlencode({key: item.get(key, "") for key in ("filename", "subfolder", "type")})
                    output_dir = Path(output_dir)
                    output_dir.mkdir(parents=True, exist_ok=True)
                    target = output_dir / f"ariadne-video-{prompt_id}.mp4"
                    with urllib.request.urlopen(base + "/view?" + query, timeout=60) as response:
                        with target.open("xb") as stream:
                            shutil.copyfileobj(response, stream)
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
                                                "-c:a", "aac", "-shortest", str(muxed)], check=True, capture_output=True)
                                os.replace(muxed, target)
                            finally:
                                muxed.unlink(missing_ok=True)
                    target.with_suffix(".json").write_text(json.dumps(
                        {"workflow": "wan-2.2-ti2v-5b", "prompt_id": prompt_id, **options}, indent=2), encoding="utf-8")
                    return target
        time.sleep(2)
    raise TimeoutError("Video render did not complete within one hour.")
