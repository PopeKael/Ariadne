# Conversational routing remediation

This change scopes a completed article summary to its original turn, requires a request signal before incidental current-language tokens trigger automatic research, and suppresses stale free-text objectives for acknowledgement and exploration acts. Explicit article references, user-selected document analysis, current research, source-sensitive grounding and explicit Vault recall continue through their existing paths.

The Home controller records the original semantic interpretation alongside the reconciled interpretation when it overrides an automatic attachment or summary decision. The model's response quality is independent of these routing decisions. In particular, stopping irrelevant retrieval does not establish that the model will recognise humour or avoid unsupported claims.

The self-contained update override is intentionally limited to a grounded update already accepted by the existing policy, without explicit source language, an implicit article reference or selected tools. Changes do not add model calls, change the Identity Kernel, or enable a new memory mechanism.

Run the regression suite from the control-plane directory:

```powershell
python -m unittest test_conversational_routing_regression test_evidence_first test_home_source_routing test_turn_assembly test_conversation_orchestration test_librarian_harness
```

The test harness uses temporary Home stores and stubbed services. On the development machine the sandbox denied atomic replacement in temporary stores, so the suite required an unrestricted test process. The private seven-turn replay evidence is stored locally under `Reports/Ariadne/steering-audit-2026-12-10/`. Its temporary chat used the live local model and Host admission, with an empty adaptive profile and no historical approved memory or feedback imported to the temporary store. It therefore differs from the historical environment.

For rollback before commit, restore the four modified production files from their reviewed base and remove only the new regression file and this record after preserving any unrelated edits. After a commit, revert that commit using normal Git review. Restart the control plane after applying or reverting the files so the running process loads the intended version. The original chat and its attachments are not migrated by this change.

## Verification on 10 December 2026

The six listed unittest modules passed 118 tests. The focused suite exercises the complete Home payload path with temporary stores and mocked services, including incidental article references, an incorrectly renewed summary, current-information requests with and without punctuation, explicit document and Vault selection, an article correction, and preservation of stored history. Existing suites cover additional article, search and conversational correction cases.

The seven-turn isolated replay used the original user messages and attachment, with the same local 9B model. The summary used six attachment chunks. Turns 2–7 used no attachment chunks, Vault search or web search in this run. Generator input counts for turns 1–7 were 2,729, 1,748, 2,062, 2,368, 2,343, 2,413 and 2,448 respectively. Full recipes and responses are in the local report bundle.

The replay shows substantial remaining generator errors. In one reply the model invented a relationship between the user's channel and Nvidia and attributed $20 million in revenue to it. Other replies introduced unsupported financial claims and unsolicited options. These errors remain a review concern and do not demonstrate that the routing changes improved conversational quality. The source-faithful summary control also requires further evaluation because the live output introduced an unsupported statement about allied nations.
