# Knowledge Vault ingestion reliability

## Source acceptance

Readable source text is retained independently of enrichment. Failed enrichment uses minimal metadata and remains eligible for retrieval. Empty and clearly corrupt captures are quarantined with their originals preserved. Partial encoding damage and identity conflicts remain available for inspection.

The 24 December 2026 Knowledge Vault Management regression exposed a false positive in `source_context_mismatch`. A legitimate summary described a request to preserve accessible chat messages and mark unavailable content. The validator combined conversation-related words with an unavailability phrase and held the entire document after one segment matched. Source text and historical diagnostics now remain data. Segment counts and transport retry counts are tracked separately.

## Incremental recovery

The review reassessment examines outstanding revisions only. It checks source hashes, preserves originals, retains readable sources with minimal metadata, and quarantines clearly empty or corrupt captures. Catalogue identity or content conflicts remain for inspection. Publication uses the existing index in additive mode and requires a Rust Host GPU lease. Existing embeddings are reused. A failed index update leaves the previous index in place.

Use Knowledge Vault Management → Review Queue → Reassess outstanding to repeat the assessment. The task launcher opens a dedicated status view for each operation. Review actions verify publication and advance to the next outstanding document after acknowledgement.

## Verification and recovery

Framework tests live in the public KnowledgeVault checkout under `00_System`. Ariadne UI and bridge tests live in `control-plane/test_vault*`. The framework code checkout and private Vault storage must remain separate. Restart the Ariadne control plane to load changed Python code when deploying an existing running instance.

The December 2026 recovery verified 38 retained revisions and left one identity conflict for inspection. The incremental index update reused 1,170 matching chunks and generated 4,482 missing chunks. No full Vault rebuild or embedding rebuild was run. Desktop browser validation used the actual interface with a simulated backend at 1024 × 768.

If publication is interrupted, inspect the durable review job and source copies before retrying. Reassessment reuses matching copies and embeddings. Preserve the private Vault and its backups. No full rebuild is needed for this recovery path.
