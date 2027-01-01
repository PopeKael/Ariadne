# Ariadne restart diagnostics

The resident Host's existing startup trace records core spawn and readiness.
The Host log records the restart request. Python now records timed shutdown
stages and startup checks in the per-core JSONL trace. All durations inside
Python use its monotonic clock. Cross-process intervals use wall timestamps.

After **Restart Ariadne core** from the tray, open Home or Chat normally, then
run from PowerShell

```powershell
python D:/Downloads/Ariadne/control-plane/report_restart_timing.py
```

The report reads local logs only. It shows the latest Host restart request to
spawn, core readiness and browser render where available, plus the previous
core's shutdown stages and the new core's startup checks. A missing trace is
reported as unavailable. The first restart after installing this change may
lack detailed shutdown stages because the old core did not have them. The
following restart can capture them.

Trace files live under `%LOCALAPPDATA%/Ariadne/startup/<run-id>/`. The Host log
is `%LOCALAPPDATA%/Ariadne/host.log`. The existing Host log is bounded and may
rotate. The report cannot reconstruct a request after its log has rotated.
Browser render is recorded only after Home or Chat acknowledges rendering.

Following configuration publication runs in a background thread so a slow
Synology share cannot delay the web listener. Failures remain visible in the
trace and the existing settings workflow retries the sync.

Shutdown and startup still have ownership and GPU safety boundaries. A
simultaneous restart is not guaranteed. The Host permits graceful cleanup for
up to 180 seconds before its existing fallback. Use the stage report to
identify the actual bottleneck before changing those boundaries.
