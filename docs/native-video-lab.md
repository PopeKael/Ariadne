# Native Windows video

## Verified configuration

The independent test used Windows 11, an RX 7800 XT (gfx1101, 16 GiB), 32 GiB RAM, Python 3.12, ComfyUI 0.45.0, and PyTorch 2.13.0+rocm10.0.0. The AMD wheel reports HIP 7.15. ComfyUI selected PyTorch attention with split attention in the VAE. The tested workflow uses Wan 2.2 A14B I2V high and low noise Q4_K_M GGUF weights, the matching four-step LightX2V LoRAs, UMT5 scaled FP8, and the Wan 2.1 VAE. The VAE runs on CPU in float32. The sampler uses Euler, simple scheduling, shift 5, CFG 1, and two steps per model.

The original ComfyUI 0.30.2 / ROCm 7.2 runtime failed during native loading. A stock 0.45 / ROCm 10 attempt with default memory settings reached sampling and failed during GGUF unloading with very low Windows commit headroom. The successful run disabled smart memory, pinned memory and caching, and used CPU VAE. These tests establish a working combination. They do not isolate which individual flag caused the earlier crash.

Two independent 576 × 384, 49-frame, 16 fps renders took 791 and 801 seconds. Both decoded and showed coherent lake motion. Sampled minimum free Windows commit was 15.39 GiB and free RAM 8.75 GiB. After stopping, the Host capacity check passed and the lease was released. These measurements apply to the tested input and settings. They do not establish a universal memory bound.

The managed test also produced two coherent 3.06-second H.264 clips. The runs took 798 and 1,393 seconds. The second overlapped comparison-model downloads, so its time is not an isolated benchmark. System-wide WDDM samples peaked at 14.59 GiB dedicated use. Minimum sampled free commit was 15.98 GiB and free RAM 8.37 GiB. After stopping, dedicated use was 1.40 GiB and ownership was NONE. Results are in the ignored `control-plane/runtime/native-video-host-acceptance.json`.

After adding the commit watchdog, a normal restart and a third managed render passed. That render took 734 seconds, with 14.53 GiB peak sampled dedicated use and 15.77 GiB minimum free commit. All frames were inspected. Image also rendered and stopped through the Host. A fresh local chat returned `READY` after the final restart. The Rust suite passed 52 tests with one live test ignored.

The GPU badge reports Ariadne's logical owner and system-wide WDDM memory. Host admission separately checks workload leases, active inference and residency pins. A free-memory reading cannot establish lease availability. The historical denial did not identify its conflicting lease, so its exact owner cannot be reconstructed. The accepted Phase 1 and 2 handoff distinguishes idle session pins from active work and still rejects competing workloads.

The old 22 GiB guard belonged to the custom 5B owned-buffer loader. Its threshold was not a measured requirement for this workflow. The native Video process now runs stock ComfyUI and the pinned GGUF node under the Host job and exclusive GPU lease. Host admission, reserve verification, model unloading and process-tree shutdown remain in place. During rendering, the control plane stops the managed process if free Windows commit falls below 2 GiB. The Host lifecycle then releases the lease. This is an emergency threshold, not a guarantee against sudden allocations. The old loader and 14B FP8 assets are retained for rollback and investigation. Image keeps its existing runtime.

## Sources and comparison

- [ComfyUI installation](https://github.com/Comfy-Org/ComfyUI/blob/master/docs/installation.md) lists gfx1101 for native Windows ROCm 10 and the PyTorch 2.13 wheels.
- [VAE memory PR 17270](https://github.com/Comfy-Org/ComfyUI/pull/17270) describes row-strip optimization. Its reported NVIDIA measurements do not establish gfx1101 performance.
- [VAE attention PR 17271](https://github.com/Comfy-Org/ComfyUI/pull/17271) was merged. The tested runtime still selects split attention for this GPU and VAE.
- The [same-hardware account](https://note.com/somiya621/n/n26b1f786c8f0) describes 0.45, Q4_K_M, LightX2V, 576 × 384, 49 frames, four steps and disabled smart memory. Its public excerpt reports shorter rendering and pagefile pressure. The full article was not accessible. No system pagefile changes were made.
- [GGUF weights](https://huggingface.co/QuantStack/Wan2.2-I2V-A14B-GGUF/tree/6c6717459277b9cd1f72579d78a0fd62a79e57dc) are community quantizations of Wan. The installer pins and checks their SHA-256 hashes.
- [LTX Video](https://huggingface.co/Lightricks/LTX-Video) offers smaller distilled checkpoints and local workflows. [MiniMax H3](https://github.com/Comfy-Org/docs/blob/main/tutorials/video/minimax/minimax-h3.mdx) documents 16 GB W6A8 and 21 GB pruned INT8/FP8 diffusion files plus separate encoder and VAEs. Neither file size nor documented support establishes performance on this GPU.

## Measured alternatives

The same lake image and 576 × 384 output were used for one local comparison per alternative. These are observations from one scene, with different samplers and frame rates.

| Workflow | Duration and time | Sampled peak dedicated GPU | Observation |
| --- | --- | --- | --- |
| Wan A14B Q4_K_M | 3.06 s, 798 s on the first managed run | 14.59 GiB across both managed runs | Coherent ripples and close source composition. Two managed renders succeeded. |
| LTX Video 2B v0.9.5 | 3.04 s, 223 s | 11.05 GiB | Coherent but comparatively static and softer. CPU VAE succeeded. |
| MiniMax H3 pruned W6A8 | 3.04 s, 443 s | 15.47 GiB | Coherent video and AAC audio, with noticeable lighting drift. CPU VAE exhausted commit headroom. GPU FP16 VAE with tiled decode succeeded. |

The alternatives released their Host leases. The H3 CPU VAE attempt was stopped by the lab's 2 GiB commit watchdog. The successful H3 run left at least 16.98 GiB of sampled commit headroom. LTX left at least 17.23 GiB. Results and clips are under `control-plane/runtime/video-lab`. Wan remains the production choice for source fidelity and motion in this test. The alternatives are not enabled in the production workspace.

To reproduce the alternatives, run `python scripts/download-video-comparison.py ltx` and `python scripts/download-video-comparison.py h3`. These download and verify approximately 54 GB of public weights. Then run `scripts/run-native-video-lab.py` with `--model ltx --safe-memory --runs 1 --source <png>` or `--model h3 --safe-memory --gpu-tiled-vae --runs 1 --source <png>`. Both use the Host lease and stop on low commit headroom. Model licenses apply to their use.

## Installation and recovery

On a fresh installation, install Git, Python 3.12 and the AMD driver compatible with ROCm 10. Place the shared encoder, VAE and LoRAs at the paths checked by `scripts/install-native-video.ps1`. The script creates a new environment and downloads approximately 18 GiB of GGUF weights. It refuses to overwrite an existing installation. Run it from PowerShell with `./scripts/install-native-video.ps1`. Use `-SharedModels` and `-InstallRoot` for other locations. The default shared model root is `D:/AI/Models/ComfyUI`.

The default Host paths point to `control-plane/runtime/video-lab`. For a different installation set `ARIADNE_VIDEO_COMFY_ROOT` to its `ComfyUI` directory, `ARIADNE_VIDEO_COMFY_PYTHON` to its `venv-rocm10/Scripts/python.exe`, and `ARIADNE_VIDEO_MODEL_PATHS` to its generated `extra-model-paths.yaml` before starting the Host. The checked-in path configuration uses the default installation and shared model locations. Environment overrides must be present in the Host's launch environment.

The tested lab currently shares some Python dependencies read-only with the previous Image installation through `.pth` files. The installer creates a standalone environment with the recorded direct dependency versions. Its clean-install dependency resolution has not been exercised on this workstation. Keep the validated environment until a replacement passes acceptance.

With Ariadne running and GPU ownership NONE, run `python scripts/run-native-video-lab.py --source <png> --safe-memory` for independent validation. It obtains a Host lease, launches a separate stock ComfyUI on loopback, renders twice, stops the process and verifies capacity. Results and outputs are under `control-plane/runtime/video-lab`. Inspect representative frames with FFmpeg and check the motion visually.

For the managed path, run `python scripts/validate-host-native-video.py --source <png> --runs 2`. It requests normal Video admission, renders through the control plane, decodes the outputs, stops Video and checks ownership. Results are written to `control-plane/runtime/native-video-host-acceptance.json`. Inspect the saved videos visually as well. Outputs remain in the configured Videos folder.

For rollback, stop Ariadne normally and set `ARIADNE_NATIVE_VIDEO=0` before launching the prior renderer path. The legacy WSL renderer requires its original WSL configuration. The previous Host binary is preserved locally under `control-plane/runtime/video-lab/rollback`; the preceding Git commit also preserves the source baseline. No WSL service or pagefile settings were changed for this validation.

## Full-restart review

After a normal restart, check Home, Chat, Vault and the selected chat model against the accepted Phase 1 and 2 baseline. Open Image and Video from Create in the same tab and confirm the shared menu remains visible. Start one media workload and verify the other is denied admission while it owns the GPU. Stop it and confirm ownership returns to NONE. Render a 49-frame clip at 16 fps, inspect the motion, and confirm the configured Videos folder and provenance sidecar. Check Image generation and return to a normal chat afterward.


## Create workspace launch repair

The Create buttons now open the Image or Video workspace in the shared tab and register a workspace session before requesting Host admission. Preparation, stop and return controls remain available while ComfyUI starts. Workspace cleanup ignores superseded timers and late heartbeats, observes the close grace period, and leaves cancellation cleanup to the startup worker.

The default cold-start deadline is 600 seconds. Production browser testing observed native imports taking about six minutes on this installation. The existing GPU admission and post-load reserve checks remain in force.

The production browser test generated an SDXL image and a 49-frame, 16 fps Wan video. The video was decoded and its first, middle and last frames inspected. Both workspaces stopped and returned to Create with GPU ownership NONE. Automated lifecycle, native video and workspace shell tests cover the repair. Roll back this UI and lifecycle change with a Git revert of its commit after stopping Ariadne normally.
