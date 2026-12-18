"""Run stock ComfyUI independently of the Ariadne control plane on Windows.

The Rust Host still arbitrates the GPU. See docs/native-video-lab.md.
"""
import argparse
import ctypes
import json
import os
import shutil
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
LAB = ROOT / "control-plane/runtime/video-lab"
sys.path.insert(0, str(ROOT / "control-plane"))
from ollama_runtime import host_acquire_gpu_lease, host_release_gpu_lease, host_verify_gpu_lease_capacity

BASE = "http://127.0.0.1:8199"
SHARED = "D:/AI/Models/ComfyUI"
HIGH = "Wan2.2-I2V-A14B-HighNoise-Q4_K_M.gguf"
LOW = "Wan2.2-I2V-A14B-LowNoise-Q4_K_M.gguf"
ENCODER = "umt5_xxl_fp8_e4m3fn_scaled.safetensors"
VAE = "wan_2.1_vae.safetensors"
HIGH_LORA = "wan2.2_i2v_lightx2v_4steps_lora_v1_high_noise.safetensors"
LOW_LORA = "wan2.2_i2v_lightx2v_4steps_lora_v1_low_noise.safetensors"


def request(path, data=None, timeout=30):
    req = urllib.request.Request(BASE + path, data=None if data is None else json.dumps(data).encode(),
                                 headers={"Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=timeout) as response:
        return json.load(response)


def system_memory():
    from ctypes import wintypes

    class Status(ctypes.Structure):
        _fields_ = [("length", wintypes.DWORD), ("load", wintypes.DWORD)] + [
            (name, ctypes.c_ulonglong) for name in ("total_phys", "avail_phys", "total_page",
                "avail_page", "total_virtual", "avail_virtual", "avail_extended")]

    status = Status()
    status.length = ctypes.sizeof(status)
    if not ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(status)):
        raise OSError("GlobalMemoryStatusEx failed")
    return {"time": time.time(), "free_ram": status.avail_phys, "free_commit": status.avail_page}


def memory():
    sample = system_memory()
    try:
        command = "(Get-Counter '\\GPU Adapter Memory(*)\\Dedicated Usage').CounterSamples | Measure-Object CookedValue -Sum | Select-Object -ExpandProperty Sum"
        value = subprocess.check_output(['powershell.exe', '-NoProfile', '-Command', command],
                                        timeout=15, text=True, creationflags=subprocess.CREATE_NO_WINDOW)
        sample['gpu_dedicated_used'] = int(float(value.strip()))
    except (OSError, ValueError, subprocess.SubprocessError):
        sample['gpu_dedicated_used'] = None
    return sample


def graph(model, seed, prefix, gpu_tiled_vae=False):
    def node(kind, **inputs):
        return {"class_type": kind, "inputs": inputs}

    prompt = "A slow cinematic camera move across a mountain lake at sunrise, gentle ripples on the water"
    negative = "blurry, low quality, distorted, artifacts, flicker"
    if model == "ltx":
        return {
            '1': node('LoadImage', image='lab-source.png'),
            '2': node('CheckpointLoaderSimple', ckpt_name='ltx-video-2b-v0.9.5.safetensors'),
            '3': node('CLIPLoader', clip_name='t5xxl_fp16.safetensors', type='ltxv', device='default'),
            '4': node('CLIPTextEncode', clip=['3', 0], text=prompt),
            '5': node('CLIPTextEncode', clip=['3', 0], text=negative),
            '6': node('LTXVImgToVideo', positive=['4', 0], negative=['5', 0], vae=['2', 2],
                      image=['1', 0], width=576, height=384, length=73, batch_size=1, strength=0.15),
            '7': node('LTXVConditioning', positive=['6', 0], negative=['6', 1], frame_rate=24.0),
            '8': node('LTXVScheduler', steps=30, max_shift=2.05, base_shift=0.95, stretch=True,
                      terminal=0.1, latent=['6', 2]),
            '9': node('KSamplerSelect', sampler_name='euler'),
            '10': node('SamplerCustom', model=['2', 0], add_noise=True, noise_seed=seed, cfg=3.0,
                       positive=['7', 0], negative=['7', 1], sampler=['9', 0], sigmas=['8', 0], latent_image=['6', 2]),
            '11': node('VAEDecode', samples=['10', 0], vae=['2', 2]),
            '12': node('CreateVideo', images=['11', 0], fps=24.0),
            '13': node('SaveVideo', video=['12', 0], filename_prefix=prefix, format='auto', codec='auto'),
        }
    if model == "h3":
        return {
            '1': node('LoadImage', image='lab-source.png'),
            '2': node('UNETLoader', unet_name='minimax_h3_fl2va_pruned_w6a8.safetensors', weight_dtype='default'),
            '3': node('CLIPLoader', clip_name='qwen3vl_32b_minimax_h3_nvfp4_awq.safetensors', type='minimax', device='default'),
            '4': node('VAELoader', vae_name='minimax_h3_video_vae_fp16.safetensors'),
            '5': node('VAELoader', vae_name='minimax_h3_audio_vae_fp32.safetensors'),
            '6': node('MiniMaxH3ImageToVideo', clip=['3', 0], vae=['4', 0], first_frame=['1', 0],
                      prompt=prompt + '\nAudio: quiet water and a light breeze.', width=576, height=384, length=73),
            '7': node('BasicGuider', model=['2', 0], conditioning=['6', 0]),
            '8': node('BasicScheduler', model=['2', 0], scheduler='simple', steps=20, denoise=1.0),
            '9': node('KSamplerSelect', sampler_name='res_multistep'),
            '10': node('RandomNoise', noise_seed=seed),
            '11': node('SamplerCustomAdvanced', noise=['10', 0], guider=['7', 0], sampler=['9', 0],
                       sigmas=['8', 0], latent_image=['6', 1]),
            '12': (node('VAEDecodeTiled', samples=['11', 0], vae=['4', 0], tile_size=256,
                        overlap=64, temporal_size=16, temporal_overlap=4) if gpu_tiled_vae else
                   node('VAEDecode', samples=['11', 0], vae=['4', 0])),
            '13': node('VAEDecodeAudio', samples=['11', 0], vae=['5', 0]),
            '14': node('CreateVideo', images=['12', 0], audio=['13', 0], fps=24.0),
            '15': node('SaveVideo', video=['14', 0], filename_prefix=prefix, format='auto', codec='auto'),
        }
    if model == "14b-gguf":
        from native_video import i2v_workflow
        return i2v_workflow("lab-source.png", prompt, negative, 576, 384, 49, 16, seed, prefix)
    if model == "5b":
        from native_video import ti2v_workflow
        result = ti2v_workflow("lab-source.png", prompt, negative, 576, 384, 49, 16, seed, prefix)
        return result
    high, low = (HIGH, LOW) if model == "14b-gguf" else (
        "wan2.2_i2v_high_noise_14B_fp8_scaled.safetensors",
        "wan2.2_i2v_low_noise_14B_fp8_scaled.safetensors")
    loader = "UnetLoaderGGUF" if model == "14b-gguf" else "UNETLoader"
    def load(name):
        return node(loader, **({"unet_name": name} if model == "14b-gguf" else
                               {"unet_name": name, "weight_dtype": "default"}))
    return {
        "1": node("LoadImage", image="lab-source.png"),
        "2": node("CLIPLoader", clip_name=ENCODER, type="wan", device="default"),
        "3": node("VAELoader", vae_name=VAE),
        "4": load(high), "5": load(low),
        "6": node("LoraLoaderModelOnly", model=["4", 0], lora_name=HIGH_LORA, strength_model=1.0),
        "7": node("LoraLoaderModelOnly", model=["5", 0], lora_name=LOW_LORA, strength_model=1.0),
        "8": node("ModelSamplingSD3", model=["6", 0], shift=5.0),
        "9": node("ModelSamplingSD3", model=["7", 0], shift=5.0),
        "10": node("CLIPTextEncode", clip=["2", 0], text=prompt),
        "11": node("CLIPTextEncode", clip=["2", 0], text=negative),
        "12": node("WanImageToVideo", positive=["10", 0], negative=["11", 0], vae=["3", 0],
                   start_image=["1", 0], width=576, height=384, length=49, batch_size=1),
        "13": node("KSamplerAdvanced", model=["8", 0], positive=["12", 0], negative=["12", 1],
                   latent_image=["12", 2], add_noise="enable", noise_seed=seed, steps=4, cfg=1.0,
                   sampler_name="euler", scheduler="simple", start_at_step=0, end_at_step=2,
                   return_with_leftover_noise="enable"),
        "14": node("KSamplerAdvanced", model=["9", 0], positive=["12", 0], negative=["12", 1],
                   latent_image=["13", 0], add_noise="disable", noise_seed=0, steps=4, cfg=1.0,
                   sampler_name="euler", scheduler="simple", start_at_step=2, end_at_step=4,
                   return_with_leftover_noise="disable"),
        "15": node("VAEDecode", samples=["14", 0], vae=["3", 0]),
        "16": node("CreateVideo", images=["15", 0], fps=16.0),
        "17": node("SaveVideo", video=["16", 0], filename_prefix=prefix, format="auto", codec="auto"),
    }


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--model", choices=("14b-gguf", "14b-fp8", "5b", "ltx", "h3"), default="14b-gguf")
    parser.add_argument("--source", type=Path, required=True, help="PNG input image")
    parser.add_argument("--runs", type=int, default=2)
    parser.add_argument("--runtime", choices=("rocm7", "rocm10"), default="rocm10")
    parser.add_argument("--safe-memory", action="store_true",
                        help="Disable pinned memory and cache, and decode the VAE on CPU")
    parser.add_argument("--gpu-tiled-vae", action="store_true",
                        help="Use the GPU VAE and tiled decode for the MiniMax comparison")
    args = parser.parse_args()
    if os.name != "nt" or args.runs < 1:
        raise SystemExit("Windows and at least one run are required.")
    if args.gpu_tiled_vae and args.model != 'h3':
        raise SystemExit('--gpu-tiled-vae is only supported for MiniMax H3.')
    for name in ("input", "output", "user", "models"):
        (LAB / name).mkdir(parents=True, exist_ok=True)
    shutil.copyfile(args.source, LAB / "input/lab-source.png")
    config = {
        "lab": {"base_path": str(LAB / "models"), "diffusion_models": "diffusion_models"},
        "comparison": {"base_path": str(LAB / "comparison-models"), "diffusion_models": "diffusion_models",
                       "checkpoints": "checkpoints", "text_encoders": "text_encoders", "vae": "vae"},
        "shared": {"base_path": SHARED, "diffusion_models": "diffusion_models",
                   "text_encoders": "text_encoders", "vae": "vae", "loras": "loras"},
    }
    # JSON is valid YAML and avoids machine-specific quoting issues.
    paths = LAB / "extra-model-paths.yaml"
    paths.write_text(json.dumps(config, indent=2), encoding="utf-8")
    record = {"model": args.model, "samples": [], "renders": []}
    process = lease = None
    watchdog_stop = threading.Event()
    pressure = threading.Event()
    try:
        record["before"] = memory()
        lease = host_acquire_gpu_lease("renderer")
        runtime = "venv-rocm10" if args.runtime == "rocm10" else "venv"
        command = [str(LAB / runtime / "Scripts/python.exe"), "-s", str(LAB / "ComfyUI/main.py"),
                   "--listen", "127.0.0.1", "--port", "8199", "--disable-smart-memory",
                   "--disable-all-custom-nodes", "--whitelist-custom-nodes", "ComfyUI-GGUF",
                   "--extra-model-paths-config", str(paths), "--input-directory", str(LAB / "input"),
                   "--output-directory", str(LAB / "output"), "--user-directory", str(LAB / "user")]
        if args.safe_memory:
            command.extend(["--disable-pinned-memory", "--cache-none"])
            if not args.gpu_tiled_vae:
                command.append('--cpu-vae')
        if args.gpu_tiled_vae:
            command.append('--fp16-vae')
        run_name = args.model + ('-gpu-tiled' if args.gpu_tiled_vae else '')
        with (LAB / f"comfy-{run_name}.log").open("w", encoding="utf-8") as log:
            process = subprocess.Popen(command, cwd=LAB / "ComfyUI", stdout=log, stderr=subprocess.STDOUT,
                                       creationflags=subprocess.CREATE_NO_WINDOW)
            def watch_commit():
                while not watchdog_stop.wait(0.5) and process.poll() is None:
                    if system_memory()['free_commit'] < 2 * 1024**3:
                        pressure.set()
                        process.terminate()
                        return
            threading.Thread(target=watch_commit, daemon=True).start()
            deadline = time.monotonic() + 300
            while True:
                if process.poll() is not None:
                    raise RuntimeError(f"ComfyUI exited at startup with {process.returncode}")
                try:
                    request("/system_stats", timeout=3)
                    break
                except (OSError, ValueError):
                    if time.monotonic() >= deadline:
                        raise TimeoutError("ComfyUI startup timed out")
                    time.sleep(2)
            for index in range(args.runs):
                prefix = f"lab-{args.model}-{int(time.time())}-{index}"
                submitted = request("/prompt", {"prompt": graph(args.model, 42 + index, prefix, args.gpu_tiled_vae)})
                if not submitted.get("prompt_id"):
                    raise RuntimeError(f"Workflow rejected: {submitted}")
                prompt_id = submitted["prompt_id"]
                start = time.monotonic()
                deadline = start + 3600
                while time.monotonic() < deadline:
                    if process.poll() is not None:
                        raise RuntimeError(f"ComfyUI exited during render with {process.returncode}")
                    sample = memory()
                    record["samples"].append(sample)
                    if sample["free_commit"] < 2 * 1024**3:
                        raise RuntimeError("Windows commit headroom fell below 2 GiB; stopping the lab.")
                    try:
                        history = request("/history/" + prompt_id).get(prompt_id, {})
                    except (ConnectionError, TimeoutError):
                        if process.poll() is not None:
                            raise RuntimeError(f"ComfyUI exited during render with {process.returncode}")
                        time.sleep(2)
                        continue
                    if history.get("status", {}).get("status_str") == "error":
                        raise RuntimeError(str(history["status"].get("messages"))[-1500:])
                    outputs = history.get("outputs", {})
                    videos = [item for output in outputs.values() for items in output.values()
                              if isinstance(items, list) for item in items
                              if isinstance(item, dict) and str(item.get("filename", "")).endswith(".mp4")]
                    if videos:
                        item = videos[0]
                        path = LAB / "output" / item.get("subfolder", "") / item["filename"]
                        record["renders"].append({"path": str(path), "seconds": time.monotonic() - start,
                                                  "seed": 42 + index})
                        print(f"Rendered {path}", flush=True)
                        break
                    time.sleep(10)
                else:
                    raise TimeoutError("Render timed out")
    finally:
        watchdog_stop.set()
        record['commit_watchdog_triggered'] = pressure.is_set()
        if process is not None and process.poll() is None:
            process.terminate()
            try:
                process.wait(timeout=30)
            except subprocess.TimeoutExpired:
                process.kill()
                process.wait(timeout=15)
        if lease is not None:
            try:
                host_verify_gpu_lease_capacity(lease, 0)
                record["host_capacity_verified"] = True
            finally:
                host_release_gpu_lease(lease)
                record["lease_released"] = True
        record["after"] = memory()
        run_name = args.model + ('-gpu-tiled' if args.gpu_tiled_vae else '')
        (LAB / f"results-{run_name}.json").write_text(json.dumps(record, indent=2), encoding="utf-8")


if __name__ == "__main__":
    main()
