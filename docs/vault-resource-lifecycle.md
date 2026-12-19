# Knowledge Vault resource lifecycle

## Policy

Rust Host owns GPU admission, verified residency, workload exclusion and
release. An Inbox ingestion owns an exclusive Vault workload lease. GPT-OSS
20B is admitted for semantic extraction and released at the extraction
boundary. Integration runs without an inference model. Nomic is admitted
through the Host before embedding. The worker never requests an extraction
model handback. The completion watcher releases the embedding lease and asks
the Host to unload the model. Active leases prevent unloading a model used
by another job. No chat model is restored.

The worker receives `ARIADNE_VAULT_HOST_STAGED_EMBED=1` from the updated core
for an owned ingestion. Without that flag, older cores retain the existing CPU
embedding behavior. The flag allows the Vault scripts to remain compatible
with the currently running Host during a staged deployment. GPU admission
still requires the updated Rust executable.

The incremental index retains existing vectors and publishes atomically.
Checkpoint recovery, cooperative pause and stop, and GPU reserve checks
remain in effect. Index timing fields separate reading, matching, embedding
and publication. The completion panel reports release only when the Host
confirms it. Recovered historical reports may have no release evidence.

## Validation

The synthetic benchmark uses 32 fixed passages, a temporary index and
sequential Host workload leases. Run it with

```powershell
$env:ARIADNE_CONTROL_PLANE = 'D:\Downloads\Ariadne\control-plane'
python scripts/benchmark-vault-embedding.py --vault D:\Downloads\KnowledgeVault
```

It exits unsuccessfully if either placement cannot be verified. The CPU
measurement uses the existing CPU profile. The GPU measurement requires the
updated Host. Admission or warmup time is reported separately from the
measured request. Temporary index timings are not representative of a
full Vault publication.

The previous Host rejected Nomic GPU admission. Its baseline CPU benchmark
measured 0.578 s for the warm request and 0.032 s for the temporary index.
The controlled Host replacement on 2026-12-19 was approved and completed.
The previous executable was preserved at
`.host-build-msvc/vault-lifecycle/ariadne-host.pre-replacement.exe`.
Its SHA256 is `774F9E4D9E4D0D2D223F628B16A67E123058F3B86F159060DCA0D45B1DDA361A`.
The installed executable SHA256 is
`BD980A320F5A42DA0AA0691AF31E67D6C44B960029731D9E0E8E708AB830C472`.
Host health was online after replacement.

The production browser completed one incremental intake with 1 accepted,
0 failed and 0 unresolved. It indexed 1 chunk, reused 66,944 and removed
none. No full rebuild was requested. The completion panel confirmed release
of GPT-OSS and Nomic. The live model inventory was empty afterward.

Two-second hardware sampling observed GPT-OSS on GPU with
12,749,719,469 bytes of model VRAM, then an empty inventory, then Nomic
on GPU with 336,257,351 bytes, then an empty inventory. Sampled machine
usage ranged from 13.68 to 27.51 GiB RAM and 2.82 to 15.30 GiB VRAM.
Sampling can miss brief transitions. The worker reported 5.031 s extraction,
9.188 s integration, 68.109 s chunk enumeration and 60.750 s index build.
Index timings were 13.625 s reading, 0.719 s matching, 1.563 s embedding
and 44.140 s publication.

The subsequent sequential 32-passage benchmark measured 0.500 s CPU and
0.234 s GPU request wall time. Temporary index publication took 0.032 s
CPU and 0.016 s GPU. GPU admission took 3.344 s. This single synthetic
sample does not establish a general index speedup.

## Deployment and recovery

The Host release executable must be built and activated together with the
updated core and KnowledgeVault commit `fbbf8ba`. Preserve the previous
executable and both repository commits for rollback. Confirm all jobs are
idle before an authorized controlled Host replacement. Repeat the synthetic
benchmark and a production incremental intake with model, RAM and VRAM
telemetry. Inspect the completion report and verify that the Host released
unused models. Do not run a full-index rebuild for this check.
