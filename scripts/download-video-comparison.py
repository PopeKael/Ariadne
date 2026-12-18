"""Download pinned public comparison assets into the ignored video lab only."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import urllib.request

ROOT = Path(__file__).resolve().parents[1] / 'control-plane/runtime/video-lab/comparison-models'
ASSETS = {
    'ltx': [
        ('Lightricks/LTX-Video', '8984fa25007f376c1a299016d0957a37a2f797bb',
         'ltx-video-2b-v0.9.5.safetensors', 'checkpoints'),
        ('comfyanonymous/flux_text_encoders', '6af2a98e3f615bdfa612fbd85da93d1ed5f69ef5',
         't5xxl_fp16.safetensors', 'text_encoders'),
    ],
    'h3': [
        ('Comfy-Org/MiniMax-H3', '4b53a35191437de05370da548e59aeabe2a5a09a', name, folder)
        for name, folder in [
            ('minimax_h3_fl2va_pruned_w6a8.safetensors', 'diffusion_models'),
            ('qwen3vl_32b_minimax_h3_nvfp4_awq.safetensors', 'text_encoders'),
            ('minimax_h3_video_vae_fp16.safetensors', 'vae'),
            ('minimax_h3_audio_vae_fp32.safetensors', 'vae'),
        ]
    ],
}


def get_json(url):
    with urllib.request.urlopen(url, timeout=60) as response:
        return json.load(response)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('model', choices=ASSETS)
    args = parser.parse_args()
    for repo, revision, name, folder in ASSETS[args.model]:
        entries = get_json(f'https://huggingface.co/api/models/{repo}/tree/{revision}?recursive=true')
        relative = name if repo == 'Lightricks/LTX-Video' or repo.startswith('comfyanonymous/') else f'{folder}/{name}'
        entry = next(item for item in entries if item['path'] == relative)
        expected = entry['lfs']['oid']
        target = ROOT / folder / name
        target.parent.mkdir(parents=True, exist_ok=True)
        if target.exists():
            with target.open('rb') as existing:
                if hashlib.file_digest(existing, 'sha256').hexdigest() == expected:
                    print(f'Verified existing {name}', flush=True)
                    continue
            raise RuntimeError(f'Existing file failed checksum: {target}')
        partial = target.with_suffix(target.suffix + '.partial')
        digest = hashlib.sha256()
        url = f'https://huggingface.co/{repo}/resolve/{revision}/{relative}?download=true'
        with urllib.request.urlopen(url, timeout=120) as response, partial.open('wb') as output:
            while block := response.read(8 * 1024 * 1024):
                output.write(block)
                digest.update(block)
        if digest.hexdigest() != expected or partial.stat().st_size != entry['size']:
            raise RuntimeError(f'Checksum or size mismatch: {partial}')
        os.replace(partial, target)
        print(f'Verified {name} ({entry["size"]} bytes)', flush=True)


if __name__ == '__main__':
    main()
