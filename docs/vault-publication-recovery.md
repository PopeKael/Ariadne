# Vault publication recovery

When an intake fails after extraction, the outcome checkpoint can survive even
though the search index and staged publication have not been committed.
The operation banner links to the outcome panel. It shows checkpointed counts
and offers **Resume saved work** when a valid daily checkpoint exists.

Resume passes the exact run directory to the ingestion worker. The worker
checks source hashes, retains completed outcomes and retries the remaining
publication stages. The previous index stays in place until a complete
incremental index can be written. Manual-review records remain in the Review
Queue for a separate decision.

The diagnostic log remains available under the outcome panel. Future embedding
failures include the first underlying error. Older failures may lack that
detail. If Resume is unavailable, inspect the log and checkpoint before
starting another intake. Avoid deleting the checkpoint or rebuilding the
index as a first response.

Regression coverage uses disposable vaults and simulated workers. A successful
production retry and resource release still require live verification.
