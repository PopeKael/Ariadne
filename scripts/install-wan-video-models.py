"""Install the pinned official Comfy-Org Wan 2.2 I2V weights on explicit invocation."""
import argparse
import hashlib
import os
from pathlib import Path
import urllib.request

REVISION = "5df3a4a3ed0628002308022198249dbbbd045d09"
BASE = f"https://huggingface.co/Comfy-Org/Wan_2.2_ComfyUI_Repackaged/resolve/{REVISION}/split_files/diffusion_models"
MODELS = {
    "wan2.2_i2v_high_noise_14B_fp8_scaled.safetensors": (14294742832, "6122e79d55e0f235698d11d657f3b196c5273c830da00b2b013c5a048d5e6a42"),
    "wan2.2_i2v_low_noise_14B_fp8_scaled.safetensors": (14294742832, "5471a457b6ac404202a5fbe6c11595a3d5641fc766b00f38763f72303fffc21e"),
}


def digest(path):
    result = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(8 * 1024 * 1024), b""):
            result.update(chunk)
    return result.hexdigest()


def install(directory, models=MODELS, base=BASE):
    directory.mkdir(parents=True, exist_ok=True)
    for name, (size, sha) in models.items():
        target = directory / name
        if target.exists():
            if target.stat().st_size != size or digest(target) != sha:
                raise RuntimeError(f"Existing model does not match the pinned checksum: {target}")
            print(f"Verified {name}", flush=True)
            continue
        partial = directory / (name + ".part")
        offset = partial.stat().st_size if partial.exists() else 0
        if offset > size:
            raise RuntimeError(f"Partial file exceeds expected size: {partial}")
        if offset < size:
            headers = {"Range": f"bytes={offset}-"} if offset else {}
            with urllib.request.urlopen(urllib.request.Request(f"{base}/{name}", headers=headers), timeout=120) as response:
                if offset and response.status != 206:
                    raise RuntimeError("Server did not honor the resume request.")
                with partial.open("ab" if offset else "wb") as stream:
                    for chunk in iter(lambda: response.read(8 * 1024 * 1024), b""):
                        stream.write(chunk)
                        offset += len(chunk)
                        if offset // (1024**3) != (offset - len(chunk)) // (1024**3):
                            print(f"{name}: {offset / 1024**3:.1f} GiB", flush=True)
        if partial.stat().st_size != size or digest(partial) != sha:
            raise RuntimeError(f"Checksum or size mismatch: {partial}")
        os.replace(partial, target)
        print(f"Verified {name}", flush=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("directory", type=Path)
    parser.add_argument("--ti2v-5b", action="store_true", help="Install the official 5B model and VAE")
    args = parser.parse_args()
    if args.ti2v_5b:
        base = f"https://huggingface.co/Comfy-Org/Wan_2.2_ComfyUI_Repackaged/resolve/{REVISION}/split_files"
        install(args.directory / 'diffusion_models', {'wan2.2_ti2v_5B_fp16.safetensors':
            (9999658848, '456f901338bd9eadbded3828b819109a9b68e8a525ca5cf8d0049a69fcfeca1e')}, base + '/diffusion_models')
        install(args.directory / 'vae', {'wan2.2_vae.safetensors':
            (1409400960, 'e40321bd36b9709991dae2530eb4ac303dd168276980d3e9bc4b6e2b75fed156')}, base + '/vae')
    else:
        install(args.directory)
