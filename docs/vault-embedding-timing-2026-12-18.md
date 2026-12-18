# Vault embedding timing investigation

The two-document run completed successfully. Its durable report records 27 new
chunks, 66,658 reused chunks, 66,685 total chunks across 2,710 documents, and
66.25 seconds inside `build_index`. The index is 796,048,666 bytes. Integration
completed at 18:01:25 Thailand time and the completion report was published
at 18:04:15, approximately 170 seconds later.

Read-only measurements on the resulting Vault, taken after the run:

| Operation | Seconds | Method |
| --- | ---: | --- |
| Enumerate and construct all chunks | 40.547 | Call the maintained `chunk_records(strict=True)` without embedding. This runs before the `build_index` timer. |
| Read and parse the existing index | 13.578 | `json.load` on the published index. |
| Serialize the index | 39.031 | `json.dump` with the production separators to a counting sink. This excludes disk writes and synchronization. |

The index builder loads the old index, compares all chunk keys, requests
embeddings for pending chunks in batches of 32, and atomically serializes and
publishes the complete index. The configured Nomic model runs on CPU with
`num_gpu=0`. The 27 pending chunks fit in one batch for this run.

The separate read-only measurements suggest full-Vault enumeration and index
serialization account for much of the delay. They do not establish exact
substage times for the original run. The 66.25 seconds also includes comparison,
the Ollama request, and disk publication. No per-request Ollama timing was
recorded. The remaining wall time includes stage handoff, enumeration and
completion work, with possible differences in cache and load conditions.

No embedding pipeline changes or inference requests were made during profiling.
For a future approved investigation, measure enumeration, index read, matching,
Ollama request, serialization, flush and replacement separately at existing
safe boundaries. Preserve the atomic publication and recovery rules.
