# Native media review

## Admission and ownership

The Create GPU badge describes control-plane ownership and WDDM free memory.
Rust Host admission also considers active inference, workload leases and idle
session pins. Both Image and Video request exclusive leases. The historical
denial did not record the conflicting lease, so its exact owner cannot be
reconstructed. The Phase 1/2 baseline already suspends idle session pins during
media handoff and still blocks active inference and competing workloads.

The updated Host owns native ComfyUI process trees in Windows job objects.
Only the client holding the matching media lease can start or stop its process.
The lease cannot be released while that process is owned. Client death and Host
shutdown close the job. The control plane monitors exit and releases the lease.

## Native video validation

The RX 7800 XT was detected by ComfyUI using ROCm 7.2. The official Wan 2.2
14B high/low FP8 weights were downloaded and SHA-256 verified. The native
workflow reached the GPU text encoder and VAE. Loading the diffusion model
failed in Windows with error 1455. Disabling mmap did not resolve it. A
separate streamed loading attempt failed with `MemoryError`. The test stopped
ComfyUI and released the Host lease after each attempt.

The proposed 5B TI2V workflow uses the official Comfy-Org template and requires
its matching Wan 2.2 VAE. Its weights have not yet been installed or validated.
The native Video switch defaults off until a successful render is established.
The WSL renderer and its configuration remain available for rollback.
The installer pins model sizes and checksums. It requires explicit invocation.

## Review and rollback

After approval, install the 5B files with
`python scripts/install-wan-video-models.py D:/AI/Models/ComfyUI --ti2v-5b`.
Run `python scripts/validate-native-video.py` with the Rust Host running.
If successful, enable native Video and rebuild and fully restart the Host and
control plane. Verify both workspaces, a render and stop for each, GPU lease
release, competing workload rejection and single-tab navigation. Review Home,
Chat, Vault and model selection against the accepted Phase 1/2 baseline.

Set `ARIADNE_NATIVE_VIDEO=0` and restart to select the retained WSL renderer.
No system-wide WSL or paging-file settings were changed during this work.
