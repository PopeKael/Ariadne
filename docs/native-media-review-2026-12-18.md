# Native media review

This checkpoint is superseded for Video by [Native Windows video](native-video-lab.md).
The earlier findings below remain useful for rollback and investigation.

## Admission and ownership

The Create GPU badge reports control-plane ownership and WDDM free memory.
Rust Host admission also checks active inference, workload leases and idle
session pins. Both Image and Video request exclusive leases. The historical
denial did not identify the conflicting lease, so its exact owner remains
unknown. The accepted Phase 1/2 baseline suspends idle session pins during media
handoff while still rejecting active inference and competing workloads.

The Host owns native ComfyUI process trees in Windows job objects. Only the
matching lease owner may start or stop its process. The control plane monitors
exit and releases the lease. Both workspaces now request a ComfyUI model unload
after rendering and require the Host to verify the 1 GiB reserve. This avoids
rejecting a finished render solely because its models remain resident. A failed
capacity check still rejects the job.

## Validation on the RX 7800 XT

The official Wan 2.2 5B TI2V and matching VAE were downloaded and checksum
verified. The 14B high/low FP8 assets remain intact. The installer pins sizes
and SHA-256 hashes. No paging-file changes were made. WSL remains available in
the source for rollback and its Windows service was restored to Disabled.

Image started under the Host, rendered a 768 × 768 SDXL PNG and provenance
sidecar, then stopped and released ownership. The output is in the configured
Images folder. Native Video also produced decodable H.264 MP4s and released its
lease. A 9-frame 384 × 256 test produced a 1.125-second clip at 8 fps.
The last completed test sampled up to 15.33 GiB of dedicated GPU usage, with
5.30 GiB minimum free physical RAM and 1.17 GiB minimum free virtual memory.
GPU usage returned to roughly 1.52 GiB after stopping. Measurements are system
wide samples and can miss short peaks.

**Native Video is not ready for production.** Frame inspection showed severe
colored artifacts after the source frame. CPU VAE decoding, split attention and
bfloat16 inference did not eliminate them. A full-precision GPU VAE attempt
exhausted memory and interrupted the Host. Tiled decoding also exhausted
memory. The Host was restored after the interruption. The underlying cause of
the artifacts remains unconfirmed.

The staged loader now uses Torch-owned storage and stock ComfyUI model
construction. Its Windows commit guard requires 22 GiB of available commit
capacity before loading. The live attempt had 20.6 GiB available and stopped at
that guard. This construction path has not rendered successfully. Earlier
experimental model construction produced the artifact-bearing clips above.
Do not enable native Video for production until a visually usable render and
resource-release test pass on this machine.

## Review and rollback

Run `python scripts/validate-host-native-image.py` with Ariadne idle. For native
Video, use an explicitly test-only `ARIADNE_NATIVE_VIDEO=1` session and run
`python scripts/validate-host-native-video.py --frames 9 --source <source.png>`.
The test records memory samples and results under the ignored runtime folder.
Inspect decoded frames as well as playback and release. The default remains
`ARIADNE_NATIVE_VIDEO=0`, which selects the retained WSL renderer.

For the normal full-restart review, verify Home, Chat, Vault and model selection
against the accepted Phase 1/2 baseline. Check shared navigation, competing
workload rejection, both media lifecycles and GPU release. Retire WSL only after
native Video passes visual and resource checks.
