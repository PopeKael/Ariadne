# Media startup investigation

## Baseline

Both engines use Host-managed ComfyUI processes and share exclusive GPU
admission. Their production runtimes remain on the existing storage. No media
generation is required to measure startup readiness.

| Engine | Recorded startup measurements |
| --- | --- |
| Image | Production HDD health 16.735 s in the instrumented run. Earlier unprofiled HDD comparisons reached HTTP health in 15.880 s and 18.170 s. Temporary NVMe runs reached health in 13.969 s, 12.672 s and 12.625 s. |
| Video | First run after Host restart reached workspace READY in 59.671 s. Warm repeat reached READY in 14.172 s. A separate profiled run reached READY in 12.594 s. |

The Image comparison measured HTTP health, while the Video workspace also
records the GPU reserve check and workspace READY. These measurements have
slightly different endpoints. The profiled runs carry profiling overhead and
are excluded from normal startup baselines.

## Shared open investigation

The original Image startup exceeded 150 seconds before it was abandoned.
The Video first run also showed a substantial delay before the PyTorch
version message. Neither observation establishes the underlying cause.
The measured warm runs were much faster. Storage access, OS caching,
imports and backend initialization remain candidates. The OS cache was not
controlled in these tests, so a Host restart is not a verified cold-cache test.
The earlier premature Image exits also remain unexplained.

For the next cold-start session, preserve the production configuration and
record the boot or restart conditions, physical dependency locations, and
whether each run is the first or a repeat. Capture the JSONL trace, matching
Host and native logs, and CPU, RAM, disk and GPU telemetry. Compare Host
admission, process ownership, first output, GPU detection, custom nodes,
HTTP health and workspace readiness. Use a separate import-profiled run if
the delay recurs. Retain any stop reason and process exit code.

The existing Image and Video instrumentation remains in place. Preserve the
temporary Image NVMe installation and comparison evidence. Keep timeouts,
GPU safeguards, model paths and Vault behaviour unchanged during diagnosis.
Confirm GPU ownership returns to NONE after each stop. Do not submit a
generation job for a startup-only test.

## Detailed records

- [Image startup diagnostics](image-startup-diagnostics.md)
- [Video startup diagnostics](video-startup-diagnostics.md)
