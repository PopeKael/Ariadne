# Create media admission review

## Findings

The shell's GPU owner is the control plane's workload state. WDDM free
memory is a separate observation. Neither reports the Rust Host's model
leases. Exclusive admission checks leases before sampling capacity. An
idle Home residency pin can therefore block Image or Video even with
owner NONE and ample free memory. The original denial did not identify
the conflicting lease, so the specific lease at the time of the reported
failure cannot be established retrospectively.

Image and Video both request exclusive Host leases before launching their
subprocesses. The Host now suspends idle session pins for these two
workloads after successful residency release and capacity verification.
Active inference and other GPU leases still block admission. Home clears a
suspended warm pin on heartbeat and acquires separate leases for actual
inference. Admission errors now identify the conflicting lease counts.
The control plane also preserves an existing media owner when a competing
start is requested and avoids stopping a backend when admission was denied.

## Live observations

The running baseline admitted ComfyUI, completed a 768 × 768 SDXL test
image with a JSON sidecar in the configured Images folder, and released
the Image lease on stop. Startup took several minutes.

The running baseline subsequently admitted the renderer. WSL exited with
0x80070422. An administrative configuration query confirmed WslService
was Disabled. The renderer lease was released after the failed start.
Changing the service to Manual was approved, but the configuration
command returned Access Denied. No service setting was changed.

An administrator can run `sc.exe config WslService start= demand` and
`sc.exe start WslService` in an elevated terminal. This changes WSL
startup system-wide. Restore Disabled with `sc.exe config WslService
start= disabled` if required after stopping WSL workloads.

## Validation and production review

Rust tests and focused Image and renderer Python tests cover admission
and lifecycle behavior. The live tests above used the running baseline.
The updated Host and core require the normal full restart before their
live behavior can be confirmed.

After WSL is available and the updated Host is built and restarted,
start Image, render a test, stop it and verify lease release. Then start
Video, verify GPU readiness, run a small test clip, stop it and confirm
lease release and GPU memory recovery. Confirm that concurrent exclusive
starts and active inference still block admission. Review Home, Chat,
Vault, navigation and the model selector against the accepted Phase 1 and
Phase 2 baseline.

Rollback by reverting the media admission change and rebuilding the Host
for the normal restart. No Phase 1 or Phase 2 shell contract changes are
required.
