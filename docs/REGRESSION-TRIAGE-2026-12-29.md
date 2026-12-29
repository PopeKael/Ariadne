# Ariadne regression triage

## Method

The earlier isolated run passed 109 of 130 modules. The 21 failures were
rerun against disposable archives of both `origin/main` (d144b78) and the
local revision (dc1c11f), using the same configuration. The comparison
provided the checkout's 00_System on the import path, a valid read-only
fixture root, isolated configuration and trace paths, and a 45-second
per-module limit. No production database or credentials were used.

Eight modules passed on both revisions. The other 13 failed on both.
No failure was attributable to the local IRL/VRL changes in this comparison.
This comparison covers the originally failing modules, not a fresh complete
suite. The isolated archives predate the shutdown fix below.

## Results

| Modules (test name without prefix) | Finding |
| --- | --- |
| conversational_routing_regression, evidence_first, home_documents, home_source_routing, identity_health, retrieval_home, news_publication_sync, startup_telemetry | Passed on both revisions with the corrected fixture paths and isolated environment. The original timeouts were not reproduced. |
| application_shell | Existing shell contract mismatch. The Vault page uses a versioned script URL and the local navigation CSS lacks the sticky rule asserted by the test. |
| coding_agent | Existing lease lifecycle mismatch. The HTTP test expects the session lease to remain set after the coding turn, while the implementation releases the admission lease. |
| configuration_persistence | Existing configuration contract mismatches. Normalization adds the default Inbox and runtime validation differs from the test's fixed model and token expectations. |
| home_attachment_retention | Existing test references the removed `start_home_chat_model_preload` symbol. |
| hermes_pilot | The 250 ms worker test does not find its child PID file in the sandbox. Reproduces on both revisions and in three solo runs. A diagnostic worker started and received its input at 250 ms, but had not spawned its child before termination. At 2 seconds it spawned the child and job cleanup completed. This is a startup timing limitation in this environment. |
| music_generation, turn_assembly | The sandbox cannot access the Rust Host named pipe. Some music tests also expect an older admission error. Live host admission was not exercised. |
| news_admin_password_real | Windows Credential Manager denies access in the sandbox. The test requires a real credential store. |
| news_service_routes | The isolated handler's test namespace lacks `LOCAL_HTTP_ONLY`; the HTTP connection closes before a response. |
| quick_capture | The source record lacks the `chronology` field asserted by the test. |
| shutdown_lifecycle | The handler routed VRL mutations before checking shutdown, and the test handler lacked the new routing method. Fixed by checking shutdown before forwarding POST/PATCH. Added a test that forwarding is never reached. |
| vault_completion | The test patches `verify_model_available`, which is absent from the current ingestion module. |
| vault_v2_controls | Existing wrapper assertions expect direct script names while the wrappers delegate through `Invoke-VaultV2.ps1`. Host admission also requires the unavailable Rust Host pipe. |

## Verification and limits

After the shutdown fix, the shutdown, HTTPS gateway and IRL operator correction
tests passed together in the disposable checkout, 18 tests and 4 subtests.

A fresh isolated full run passed 114 of 130 modules. Four additional modules
(`github_budget`, `lab_verification`, `model_lab`, `irl_pending`) passed on
both revisions when rerun with reduced concurrency and byte-exact benchmark
fixtures. The initial run encountered timing, temporary-directory and fixture
line-ending differences. `turn_assembly` also passed collection on rerun but
still failed its coding case because the Rust Host pipe was inaccessible.
This leaves 118 distinct modules passing and 12 unresolved across the runs.
This is a combined result, not a single all-green suite.

The remaining 12 modules are unresolved baseline or environment issues.
No tests were weakened or skipped to obtain these results. Host-only failures
require the normal Windows test environment; baseline contract mismatches
require separate review of intended behavior before changing implementation
or assertions.
