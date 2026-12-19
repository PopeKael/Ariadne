# Image startup diagnostics

See [the shared media startup investigation](media-startup-investigation.md) for
both engines' measurements and the pending cold-start test.

The Image runtime remains at its existing configured location. Rust Host owns
the GPU lease and native process tree. Startup deadlines, log-idle limits and
GPU reserves are unchanged. No checkpoint is loaded by this diagnostic.

## Reading a run

Each Image start request creates a small JSONL trace under
`%LOCALAPPDATA%/Ariadne/logs/image-startup/`. The run ID, wall clock and
monotonic elapsed time correlate events with `%LOCALAPPDATA%/Ariadne/host.log`
and `logs/native-comfy.log`. The trace includes preflight, Host admission,
process ownership, first native output, reported GPU/device, ComfyUI version,
custom-node summary, HTTP listener announcement and successful health probe.
It also records the stop initiator, unexpected process exit detail and GPU
lease release. The Host retains the first Image exit detail for subsequent
status polls for that lease.

Native log milestones are timestamps of first observation, sampled every
0.5 seconds during startup. ComfyUI output may be buffered, so gaps do not
measure individual imports. The health summary records probe count, maximum
probe duration and the last error type. It uses the existing health requests.
No raw prompts, environment values or model contents are written to the trace.
Trace write failures do not block startup. The native log remains the source
for full ComfyUI output.

## Earlier NVMe comparison

The preserved comparison is in
`F:/Ariadne-Image-Startup-Diagnostic-20261219`. A profiled run ended with
launcher exit code `0x00000000` after 4,831 imports, before the listener was
announced. The retry completed all 4,987 imports. Two earlier unprofiled
attempts also stopped before readiness. The logs do not establish the cause
of those exits. Concurrent status polling could lose the first exit detail,
and the old trace did not identify the stop initiator. The new records
separate an explicit stop from a Host-observed process exit. A zero exit code
alone does not establish a successful startup.

For a recurrence, retain the JSONL trace and matching Host/native log interval.
Check for `stop_requested` and its reason, then `host_process_exited` and the
exit code. Compare the last observed milestone with the health summary. Keep
the temporary NVMe installation and evidence until review is complete.

## Activation and verification

The instrumented production-path startup reached health in 16.735 seconds.
The trace observed the GPU device at 9.750 seconds, the ComfyUI version at
14.313 seconds and the listener at 16.735 seconds. The longest health probe
took 2.047 seconds. Stop completed with the GPU lease released.

Three additional Host-managed startups on the preserved temporary NVMe copy
reached health in 13.969, 12.672 and 12.625 seconds. The earlier premature
exit did not recur. The normal Host configuration was restored afterward.
These runs do not establish the cause of the earlier exit.

The previous Host executable is preserved at
`.host-build-msvc/image-startup/ariadne-host.previous.exe`. Restore it only
after confirming workloads are idle and the Host has exited cleanly.
