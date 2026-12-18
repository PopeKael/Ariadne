# Vault completion production review

On 18 December 2026 the resident host restarted the control plane with the
committed completion changes. The HTTPS endpoint restored job
`59a34e876aef44508b454b4c39355858` as complete. The read-only job endpoint
returned the same result. No ingestion was started during verification.

The internal browser displayed Ingestion Complete, 32 processed, 31 accepted,
one manual review, zero processing failures, the Nomic verification and the
currently queued document. The original Opera tab was left untouched.

## Legacy test review

- Six action subtests look for Vault controls in the Home page. The controls
  now live in `knowledge-vault.html`. The dispatch assertions remain useful.
- The GPU admission test expects 16,384 tokens. The configured ingestion
  context is 8,192. The test should explicitly set its intended configuration
  and assert that the same value reaches the host.
- The batch-release test expects the old residency message. The current
  message names the Rust Host governor without promising that closing a tab
  unloads the model. Test the ownership behaviour separately from wording.
- The compatibility-wrapper dry-run timed out at 30 seconds on
  `Build-Embeddings.ps1`. That dry-run enumerates accepted chunks in the
  external vault. Its duration needs measurement before changing the timeout.
  The wrapper test also invokes the historical project tree and depends on
  the external vault configuration.

The focused completion and reattachment tests passed. The legacy GPU suite
was rerun with network access blocked and host release calls mocked. It
reported the two assertion mismatches above. The legacy UI suite was rerun
with model admission mocked and the wrapper execution test excluded.
No test expectations were relaxed during this review.
