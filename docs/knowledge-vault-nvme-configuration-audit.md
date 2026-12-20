# Knowledge Vault NVMe configuration audit

## Outcome

Production uses the configured NVMe Vault root. Original-directory isolation remains pending because Windows denied the atomic rename from the active workspace session.

## Findings

The saved Markdown filing destination was observed at the old location during the initial inspection. The configuration API subsequently showed the NVMe destination. The setting was explicitly saved through the API and verified after restarting Ariadne. Other filing classes and source folders retained their intended locations.

Standalone filing scripts now resolve the Vault destination from the environment or saved configuration. Legacy module defaults were corrected. The copied legacy Vault checkpoint is retired in favour of the framework checkout.

The configuration page displayed the same Vault and Markdown paths as the running service. Obsidian's registration and the MCP launcher pointed to the new root. Scheduled task and service command lines showed no old Vault dependency. Historical records and source text retain old paths where they describe past work.

## Acceptance

A controlled Markdown file passed through the actual filing script, was ingested as the only selected source, and was returned by external MCP retrieval. The incremental index update added one chunk, skipped the existing 67,526 chunks and removed none. No bulk ingestion or index rebuild was run.

The catalogue and index use relative document paths. The Identity Kernel loaded. Health indicators returned to healthy after the asynchronous count refresh.

## Isolation and recovery

The original directory remains intact. The atomic rename failed with access denied. Close the workspace session using the original directory, quiesce Vault writers, and retry the rename from a workspace outside it. Repeat health and retrieval checks after restarting. Confirm no process accesses or recreates the original path.

Keep the original directory and private configuration backups for rollback. Reconcile any new Vault writes before restoring an older copy.
