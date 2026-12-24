# Knowledge Vault review queue

The Vault operation banner describes the latest operation. The navigation count
and Review Queue describe outstanding exceptions across runs. A completed
ingestion remains complete even when reviews remain.

## Investigation

Two captured summaries described an unavailable earlier conversation while
the source files contained substantial text. The previous validator searched
for refusal phrases anywhere in the summary and labelled those descriptions
as model refusals. The captures contain structured final responses, and the
source text includes an export loading placeholder. The summaries overlooked
substantive source material. The exact contribution of the placeholder to
model behaviour is unproven.

The validator now distinguishes direct refusals from descriptions of missing
chat context. Ambiguous descriptions remain held for review. Export loading
placeholders are excluded from the model excerpt while the original remains
unchanged. Existing exceptions are not automatically accepted.

## Review

Open Vault: Review to inspect the source, reason and captured final response.
Retry runs extraction for one source. A valid result is published through
incremental indexing. Retain indexes the source without AI enrichment.
Archive preserves a copy outside active retrieval. Defer records a decision
while leaving the item outstanding. Discard moves the selected source to
`Failed/Discarded/` after confirmation. The history records dispositions and
publication attempts under the private Vault data directory.

Publication requires the existing compatible index and the shared ingestion
lock. Source hashes and duplicate identities are checked. Failures leave the
source available for inspection. Avoid running a full rebuild for a review.

Discard records a durable revision block before moving the source and removing
its matching active catalogue entry. Retrieval filters blocked revisions,
including during an interrupted move. Ingestion and checkpoint publication
also reject the revision. The original remains available in Failed/Discarded.
Existing embedding files, historical snapshots and Git history are untouched.
Physical purging is a separate maintenance task.

An interrupted operation stays in the queue as **Discard cleanup pending**.
Select it and confirm Discard again to finish the move and verification.
Vault writers wait until pending cleanup is complete. A dead, tagged review
worker's lock can be reclaimed after checking its owner has exited. Active
locks are never removed by the review workflow.

## Verification and recovery

Use the disposable framework tests for review lifecycle, publication failure,
duplicate protection and semantic validation. The Ariadne status tests cover
completion and resource-release reporting. Browser preview uses synthetic data.

If publication fails, inspect the review history and the source before retrying.
The preserved original remains in its managed source folder. The incremental
index is written before the catalogue is published. A failure between those
writes can leave an unreferenced index entry. Repeating the reviewed
publication reconciles the index. Do not manually remove source files.
