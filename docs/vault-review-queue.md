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
while leaving the item outstanding. The history records dispositions and
publication attempts under the private Vault data directory.

Publication requires the existing compatible index and the shared ingestion
lock. Source hashes and duplicate identities are checked. Failures leave the
source available for inspection. Avoid running a full rebuild for a review.

## Verification and recovery

Use the disposable framework tests for review lifecycle, publication failure,
duplicate protection and semantic validation. The Ariadne status tests cover
completion and resource-release reporting. Browser preview uses synthetic data.

If publication fails, inspect the review history and the source before retrying.
The preserved original remains in its managed source folder. The incremental
index is written before the catalogue is published. A failure between those
writes can leave an unreferenced index entry. Repeating the reviewed
publication reconciles the index. Do not manually remove source files.
