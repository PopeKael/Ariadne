# Video startup diagnostics

See [the shared media startup investigation](media-startup-investigation.md) for
both engines' measurements and the pending cold-start test.

## Results, 19 December 2026

The production Video workspace was started and stopped without submitting a
generation job. Rust Host retained ownership of the process tree and GPU lease.
The Image runtime, Vault, model paths, timeouts and admission safeguards were
unchanged.

| Milestone from accepted start request | First run | Warm repeat | Separate profiled run |
| --- | ---: | ---: | ---: |
| Host GPU admission | 0.015 s | under 0.02 s | under 0.02 s |
| Host process ownership confirmed | 0.687 s | 0.453 s | 0.453 s |
| PyTorch version observed | 43.453 s | 6.625 s | 5.578 s |
| GPU device observed | 44.984 s | 7.141 s | 6.078 s |
| ComfyUI version observed | 55.203 s | 11.750 s | 10.656 s |
| Custom-node summary observed | 59.265 s | 13.813 s | 12.594 s |
| HTTP health and workspace READY | 59.671 s | 14.172 s | 12.594 s |

The first run followed a Host restart. The OS file cache was not flushed, so
these measurements do not establish a controlled cold-cache result. The
instrumentation verification repeat reached READY in 13.797 seconds. The
browser displayed WAITING_FOR_HEALTH at 55 seconds and subsequently READY.
The clock now includes Host admission from the server's accepted request.
Browser polling can lag backend readiness and click-to-server latency is outside
the trace.

The first run's largest observed gap preceded the PyTorch version message.
The warm run was substantially faster. This is consistent with import or
storage/cache effects, but the first run alone cannot identify the cause.
Native log milestones are observed every 0.5 seconds and can be buffered.
The separate Python import profile recorded 5,195 imports. The largest
inclusive chain was `execution` at 5.175 seconds, with `torch` at 2.326 seconds
and `transformers` at 1.763 seconds. Inclusive times overlap and must not be
added. Profiling changes startup cost, so the unprofiled runs are the timing
baseline.

The backend reported ComfyUI 0.45.0, PyTorch 2.13.0+rocm10.0.0 and the AMD
RX 7800 XT through the CUDA-compatible device interface. Its reported total
and free device memory were 17,163,091,968 and 16,994,140,160 bytes in the
first run. Host ownership changed to RENDERER only after the reserve check.
After stopping, the workspace reached STOPPED and the Host GPU owner returned
to NONE. No checkpoint-load message was observed. Device detection does not
prove video inference performance.

## Storage

The production runtime and `venv-rocm10` are on D, physical disk 0, a
WDC WD10EZEX SATA hard drive. The Python 3.12 base installation is on C,
Samsung 970 EVO Plus NVMe. F is a WD_BLACK SN770 NVMe. Model search paths
include `D:/AI/Models/ComfyUI`. No runtime was moved.

The Video environment's `lab-dependencies.pth` also references the Video
`venv` on D and a separate ComfyUI environment on C. Import resolution placed
torch in `venv-rocm10`, the frontend package in the D-based `venv`, and
transformers and safetensors in the C-based environment. This makes the
runtime dependent on those external paths. A future storage comparison must
account for all three locations.

## Evidence and recurrence

Per-run JSONL files live in
`%LOCALAPPDATA%/Ariadne/logs/video-startup/`. Correlate their wall timestamps
with `logs/native-comfy.log` and the Host log. The trace distinguishes
admission, owned spawn, observed import and initialization milestones, HTTP
health, reserve verification, workspace readiness, stop and lease release.
The existing health probes are reused. Video samples process-tree CPU time and
I/O bytes after five seconds and every fifteen seconds thereafter until health
is ready. I/O counters include cached I/O and do not measure physical disk
utilization. Counters are best effort.

The separate profile and warm-run evidence are retained under
`.host-build-msvc/video-startup/`. The previous Host executable is preserved
there as `ariadne-host.previous.exe`. Normal Host configuration was restored
after profiling. Any rollback requires an idle workload check and an orderly
Host exit.

For a recurrence, compare sample deltas and the last observed milestone with
the native log. Use a separate import-profiled run only when needed. Avoid
changing timeouts or moving production files until the cause is established.
