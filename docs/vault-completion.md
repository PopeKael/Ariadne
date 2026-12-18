# Vault ingestion completion

The daily worker integrates checkpointed records, verifies Inbox routing, publishes
embeddings and writes its completion report before marking the checkpoint complete.
Resuming an already published run checks source hashes and the saved reports before
returning its result. Retryable failures remain eligible for the existing retry path.

The control plane restores the read-only result from the checkpoint and report.
Manual review items come from recorded outcomes. The completion screen lists the
current Inbox queue, which can change after the run. New reports also retain the
names queued at publication time.

Browser connectivity, worker state and model residency have separate lifecycles.
Opening the workspace does not acquire a GPU lease. Batch admission acquires
the required leases, and worker finalisation releases them to the Rust Host.
Closing a monitor does not stop the worker.

Focused checks include `test_vault_completion.py`, `test_vault_reattach.py`,
`test_vault_completion.cjs` and `test_vault_heartbeat.cjs` in `control-plane`.
The workflow tests use temporary vaults and substitute model, integration and
embedding calls. Live GPU admission still requires the installed Rust Host.
