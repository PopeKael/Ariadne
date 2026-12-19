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

The existing production Host rejected GPU admission for Nomic. A synthetic
CPU run measured 0.578 s for the warm request, 0.572 s reported by Ollama,
0 bytes of model VRAM, and 0.032 s for the temporary index. GPU performance
remains unverified until the updated Host is deployed.

The production browser completed one incremental intake with one accepted
record, no failures and five new chunks. The existing 66,939 chunks were
reused. The index report measured 22.625 s reading, 0.812 s matching,
0.922 s embedding and 47.797 s publication. The worker reported 72.484 s
for the index build, excluding chunk enumeration. The sampled machine totals
were 10.99–31.84 GiB RAM and 2.69–15.63 GiB VRAM.

This was a baseline run on the existing Host. GPT-OSS remained GPU resident
through CPU embedding. After completion the Host was asked to unload the
remaining Nomic runner and reported zero resident models. Automatic approval
review blocked the controlled Host replacement because it would interrupt
production and the user reserved full-restart acceptance. The new GPU handoff
and automatic release still require production validation after an authorized
deployment.

## Deployment and recovery

The Host release executable must be built and activated together with the
updated core and KnowledgeVault commit `fbbf8ba`. The running Host cannot load
the new admission policy through a core-only restart. Preserve the previous executable and both repository
commits for rollback. Confirm all jobs are idle before an authorized
controlled Host replacement. Then repeat the synthetic benchmark and a
production incremental intake with model, RAM and VRAM telemetry. Inspect
the completion report and verify that the Host released unused models.
Do not run a full-index rebuild for this check.
