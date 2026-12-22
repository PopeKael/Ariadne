# Knowledge Vault operation status

The management page keeps a large status banner below the application bar.
The initiating control, navigation link, results panel and desktop avatar
consume the backend's operation presentation. The banner remains visible
while scrolling. Green indicates verified completion, amber indicates review
or a stopped checkpoint, and red indicates failure. A completed batch can
contain documents requiring manual review.

## Lifecycle

The control plane observes worker checkpoints and the process lifecycle.
Extraction, integration and embedding use worker stage evidence. On successful
ingestion exit the control plane verifies the published completion report
and index before releasing resources. A missing verified publication fails
the operation. An unconfirmed release is shown for review, and never described
as released. The existing GPU admission, checkpoint and release mechanisms
remain responsible for the work.

The latest operation is stored atomically in
`control-plane/runtime/vault_jobs/latest-operation.json`, an ignored runtime
file. A new operation replaces it. After a restart an unfinished record is
reconciled with its matching checkpoint where available, otherwise shown as
interrupted. Older monitors cannot replace a newer operation's record.
The host plays terminal animation clips once to their native end and returns
to idle while retaining the speech text. Static assets use a bounded cue.

## Validation

Run `python -m unittest discover -s control-plane -p "test_vault*.py"`,
`node control-plane/test_vault_completion.cjs` and
`cargo test --manifest-path control-plane/host/Cargo.toml`.
The Python tests simulate lifecycle events and cover saved results,
checkpoint controls, release ordering and superseded monitors. The banner
was also inspected with simulated states in the internal browser. No live
GPU workload was started for this change.

## Recovery

Revert the code commit and rebuild the Rust host using the normal project
build procedure. The runtime status file is presentation evidence and may be
archived while the control plane is stopped. Keep worker checkpoints and
Vault data intact. Live desktop animation and GPU release still require
confirmation during the next normal ingestion run.
