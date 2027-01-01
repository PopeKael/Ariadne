# Changelog

All notable repository-level changes are recorded here. Entries describe changes to the version-controlled Ariadne framework; they do not record private knowledge-store content.

## [Unreleased]

- Added timed core shutdown and startup stages and a restart timing report.
  Following configuration sync no longer blocks the web listener.

- Individual historical recovery preserves filenames in dated subfolders
  when the intended destination is occupied. Existing files are protected.

- Historical Assisted Review highlights missing filing requirements, accepts saved
  recommendations after empty legacy reviews, and links to the next outstanding
  image after verified filing. The catalogue records destination timestamps.

- Added **Recover and file** to Assisted Review for approved historical failures
  and exceptions. Renamed the bulk action **Recover selected images**. The
  confirmed action uses verified filing and leaves the full job paused.

- Added return navigation from hosted VRL and made successful transfer dismissals immediately visible.

- Added persistent dismissal and refresh of completed IRL-to-VRL transfer notifications.

### 29 December 2026 — Regression investigation

- Guarded VRL POST and PATCH mutations during shutdown and added regression
  coverage. Image-first character identities now link to the same profile
  workflow in VRL, with Chanya reconciled in place.
- The isolated full run passed 114 of 130 modules. Four more passed on controlled
  reruns. Twelve remain outstanding, including environment-dependent checks.
  See the [triage report](docs/REGRESSION-TRIAGE-2026-12-29.md).

### 29 December 2026 — Character references and operator corrections

- Added VRL character profile proxy routes and forwarded PATCH through the HTTPS
  gateway. Metadata and reference saves now reach VRL with correlated diagnostics.
- Integrated IRL pagination, lifecycle labels, source evidence, metadata-only
  enrichment, transfer receipts and pending-batch recovery feedback.
- Character approval and master selection remain explicit operator actions.
  Unattended IRL processing remains disabled.

### 29 December 2026 — IRL assisted operational acceptance

- Integrated the independent Image Reference Library alongside the Visual Reference Library in Create; added searchable local catalogue, shared full-resolution reference viewing and optional selective IRL-to-VRL import.
- Connected saved AI suggestions, GPU admission, multi-page selection, collective review and guarded filing with destination/hash verification, recovery retention and source cleanup.
- Corrected selection and filing handoffs, lifecycle status, bulk resolution of verified held copies, short-description acknowledgement and generated-identifier validation for meaningful approved titles.
- Operator accepted the assisted workflow after a 160-image batch completed analysis, validation and filing without destination failure or exclusion. The reported final regression suites passed.
- Unattended processing remains disabled. Existing-archive enrichment and intermittent cold-start investigation are separate work.
- See the [integration acceptance checkpoint](docs/irl-acceptance-2026-12-29.md) and [development retrospective](https://github.com/PopeKael/VRL/blob/main/docs/DEVELOPMENT-RETROSPECTIVE-2026-12-29.md) for evidence, limitations and follow-up.

### 18 December 2026 — accepted navigation checkpoint

- Accepted the Phase 1 shell navigation and Phase 2 read-only operational state,
  including Home health and article-chat corrections and single-tab navigation.
- Recorded the stable baseline and deferred Vault progress, companion
  synchronization and embedding optimisation in the [checkpoint](docs/checkpoint-2026-12-18-navigation.md).

### Changed

- Fixed managed Oracle readings after idle unload. Cold readings now use the same model context policy as Ariadne preload, and **Use this model** reloads an unloaded selection without rewriting its routes.
- Reuse the Host-reported context for already-resident models in Oracle readings, passing the same context to lease admission and Ollama. Keep cold-model admission calibration-disabled and classify its resource, busy and calibration failures while preserving detailed diagnostics for the Oracle's Behind the Veil panel.
- Corrected Oracle re-entry, explicit managed lifecycle states and same-origin Start/Stop/Restart controls; shutdown drains active managed readings and releases their inference leases before authenticated exit. Added in-app Workshop navigation and fixed the Oracle `app.js` proxy corruption caused by nested template literals.
- Added The Oracle of Eris as a separately maintained Workshop app with identity-checked lifecycle management, loopback workspace proxying, and a protected Ariadne-managed local inference route. See [the integration guide](docs/oracle-of-eris-workshop-integration.md).
- Fixed Home chat generation admission by explicitly requesting a Rust Host `generate` lease from the shared Ollama client; embedding calls retain their separate embedding lease behavior. This restores article TLDR and ordinary chat/research generation after the CPU-only `nomic-embed-text` change.
- Moved `nomic-embed-text` to CPU-only Ollama inference (`num_gpu=0`) across Ariadne embeddings and the private HTTPS gateway while keeping the existing `embedding-index.json` format and semantic matching intact, and simplified Rust Host (`ariadne-host`) to enforce single-GPU-model residency with verified `/api/ps` unloads and non-interfering CPU embeddings.
- Lowered the Rust Host's post-load GPU safety reserve for Ollama model admissions from 1024 MiB to 512 MiB (`MODEL_POSTLOAD_RESERVE_BYTES`), while preserving the 1024 MiB pre-load calibration floor, exclusive GPU workload reserve, full-GPU residency enforcement (`size_vram == size`), and automatic rollback/unload protections.
- Moved the dedicated Knowledge Vault question box above management, routed it through the protected resident 20B model with a verified 16K context, and corrected the worker to load the authoritative KnowledgeVault librarian. Verified the browser query returned a cited September 2026 video result.
- Simplified Watchlist project creation to a single GitHub link and Watch project action, with automatic naming, weekly checks, optional name/frequency settings and separate access to topics/reminders. Verified the live form and added browser-logic regression coverage.
- Fixed Image Studio with background render jobs, real ComfyUI stages and sampling progress, persistent prompt/settings drafts, and a completed preview protected from stale status updates. Default output is 1280 × 720 Landscape. Recorded the public-address render and regression checks in [checkpoint notes](docs/checkpoint-2026-10-10-image-studio.md).
- Followed up The Lab's live compact-context test with useful source-body search snippets and factual bounded edit diffs in history, so compaction retains what changed. The live Dungeon attempt avoided context overflow but stopped at the existing repair limit; no completed-game claim is made.
- Updated About, the control-plane guide and Watchlist documentation for the accepted persistent-library milestone; linked the implementation and verification record from the documentation index.
- Rabbit Hole now keeps a persistent undecided-project library with nine-card desktop pages in three columns, local Previous/Next looping, Dismiss/Undo, saved-watch exclusion and a direct GitHub link check. Supplied projects survive quota pauses with visibly pending analysis. Earlier seen projects are recovered from surviving cached evidence where possible, with incomplete metadata labelled. Next-page progress and failures remain visible beside the controls.
- Synchronized System RAM/VRAM gauges and the shared GPU header using one in-flight status request, five-second polling and immediate refresh on tab return. Stale/failed memory readings clear visibly, and System now separates total VRAM from Ollama-reported model allocation. Recorded checks in [memory-display checkpoint notes](docs/checkpoint-2026-10-10-system-memory.md).
- Updated About with the 10 October Rabbit Hole and universal Watchlist milestone, manual discovery, GitHub safeguards and Garage Alchemy testing focus. Recorded the reviewed checkpoint and validation boundaries in [checkpoint notes](docs/checkpoint-2026-10-10-rabbit-hole-watchlist.md).
- Added one persistent GitHub quota/cache guard shared by Rabbit Hole and Watchlist: manual-only discovery, one fresh search batch per Bangkok day, local hourly/daily safety caps, paced requests, server-quota reserves, durable backoff and visible warnings. Cached evidence retains its original fetch age and is rescored against the current workstation and practical Garage Alchemy episode potential.
- Added persistent Rabbit Hole browsing with Next ten, unseen candidate queues, saved-project exclusion and automatic slot refill. Added Watchlist Check all now for active source watches, compact Watchlist styling with the shared background, and Tools ordering: Cleanup, Rabbit Hole, Watchlist, then Services.
- Changed Rabbit Hole selection to search README contents for workstation and integration matches using GitHub relevance, with no recent-push admission cutoff. Up to sixteen candidates are inspected before ten are selected; Ignore and incomplete source checks cannot occupy recommendation slots. User-nominated Strata enters the same inspection, and repository statistics are expandable.
- Added Rabbit Hole repository age, push dates, release stage, community counts and repository-size metrics. Discovery now reads bounded README/release/issue evidence, compares stated requirements with the configured Windows/RX 7800 XT/16 GB workstation, and shows source-linked explanations with explicit unknowns and incomplete-check failures.
- Redesigned Rabbit Hole with clearer project summaries, expandable discovery notes and direct Watchlist actions. The shared Ariadne background remains, the desktop introduction fits within 200 pixels, and discovery returns up to ten projects in two columns. Rabbit Hole and Watchlist remain inside Tools on the canonical Ariadne domain.
- Added a persistent local Watchlist for projects, web topics and recurring reminders, with scheduled evidence checks, history, visible failures, reversible pause/archive controls and Rabbit Hole hand-off. Existing Signal news matching remains unchanged.
- Separated The Lab's compact model context from its full saved trajectory. Reads now support source ranges, literal search and long-line continuation; failed patches report nearby committed source. Successful edits retire old source/browser observations while retaining the original task, current revision, concise history and current diagnostics. No agent-loop or execution-limit changes.
- Removed normal local Ollama run/call wall-clock cutoffs. Valid output refreshes a generous idle-only emergency watchdog; removed the separate legacy prompt-byte cap while retaining context-token, output, step, repair and no-progress protections. Timing continues to be recorded.
- Prevented unavailable Lab patch actions before a current file read; increased the bounded total run allowance to 20 minutes for measured local-model latency and corrected total-deadline reporting. Per-call, repair and step limits remain enforced.
- Fixed premature Lab context stops by reusing measured provider input counts for unchanged conversation prefixes; exact-patch failures now report bounded actual source lines to support correction. Added regressions for both failures.
- Refactored The Lab into a bounded model/action/observation coding-agent loop, using mini-SWE-agent and Aider as design references. Removed mandatory semantic planner/reviewer stages; added read, create, exact patch, run, sequential browser test and finish actions with full trajectory and provider timing/token receipts.
- Added a separate Windows-host-owned full-screen Lab Runner with confirmed foreground focus and explicit launch/close/error reporting; Workbench remains the development preview.
- Persisted Lab results in normal Chat with Save to Inbox and saved-build reopening. Added visible elapsed/output/heartbeat activity, candidate diagnostics and interrupted-run recovery.
- Verified a live four-call counter build and real-browser interactions; recorded bounded-failure and two-patch repair fixtures separately from live-model evidence. Updated About and the checkpoint/validation logs on 2026-10-09.
- Added The Lab inside Chat with a dedicated local coding model, minimum 32K context, immediate GPU model loading, and Workbench Preview / Code / Metrics for saved single-file browser builds.
- Added build-stream heartbeats and saved-result recovery after interrupted connections; documented runtime verification and remaining preview isolation and model-output quality limits.

- Made daily Inbox ingestion resilient to repeated conversation exports: the newest readable snapshot wins, older conflicting snapshots are archived in `Archive/Duplicates/`, and each resolution is recorded in the run manifest and `deduplication-report.json`.
- Documented the policy for generated local runtime data and the embedding-index rebuild workflow.
- Added a local HTML control menu for routine and maintenance KnowledgeVault workflows.
- Added stable line-anchored, structured citations and display-ready citation text to knowledge retrieval results.
- Added Ariadne Tools v1 foundation with registry-driven temporary Document Analysis for Markdown and text attachments, bounded chunk retrieval, front-matter metadata, and chat-scoped cleanup.
- Fixed temporary Markdown attachments with block-style YAML lists such as author and tags; malformed list handling no longer terminates the upload request.
- Added Ariadne Planner v1: configurable local semantic routing with strict Ollama JSON Schema output, authoritative runtime context, planner telemetry/residency checks, validated execution constraints, and deterministic fallback.
- Hardened planner applicability so attachment tools are not offered without attachments, and residency telemetry now distinguishes cold model loads from warm resident requests using before/after `/api/ps` checks.
- Promoted `qwen3.5:9b-q4_K_M` as the default resident Semantic Interpreter after the v2 frozen 60-case bakeoff; smaller tested models did not reach 54/60 final routes.

## 2026-07-14

### Changed

- Excluded `00_System/Data/embedding-index.json` from Git. The local semantic-search index is generated from the vault and can be rebuilt with `00_System/Build-Embeddings.ps1 -Rebuild`.

### Removed

- Purged historical copies of the generated embedding index from repository history.
