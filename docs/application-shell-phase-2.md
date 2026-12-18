# Phase 2 operational state

The read-only version 1 contract is available at `GET /api/operational-state`
and as `operational_state` in the existing `/api/status` response. Existing
endpoints and job controls remain available. The shell shares its tab-local
projection through `window.ariadneRuntime.operationalState` and the
`ariadne:operational-state` event.

## Authorities and freshness

| Field | Authority |
| --- | --- |
| `workspace`, `connectivity` | Browser pathname and request results. Core leaves these unknown. The browser marks reconnecting and offline locally. |
| `conversation` | Existing Home activity stream, including sequence and change time. This is the application-wide latest activity, with no per-tab chat attribution yet. |
| `jobs` | Core job registry and worker status files, sampled in a background thread. State and stage are separate. The most recent durable Vault observation is available separately. |
| `plugin_activity` | Bounded recent semantic events. These events do not establish durable job status. |
| `services` | Cached runtime observations and the latest Home health report when available. Home health has its own timestamp and freshness. |
| `model_residency` | Cached Ollama observations and configured chat selection. Residency does not imply inference. |
| `gpu` | Core ownership observation and cached memory telemetry. A resident model may coexist with owner `NONE`. |
| `companion` | Semantic input for future integration, currently derived from Home activity. Existing avatar emitters and host timing remain unchanged. |

`observed_at` on the envelope is projection time. Use the telemetry and jobs
timestamps and freshness fields to assess their underlying observations.
Telemetry and job observations become stale after 30 seconds. Polls coalesce
and job refreshes run at most once per five seconds. Up to 100 registry entries
and 100 plugin events are exposed. Missing observations remain unknown. A
failed refresh preserves the previous observation. Browser disconnection
does not change worker state. Global projection excludes messages, prompts,
source paths and session identifiers.

The model catalogue is fetched when the shell selector is opened. Status reads
do not admit models or acquire GPU leases. Existing runtime telemetry collection
continues in the background. Vault recovery and completion reports remain
authoritative in their existing endpoints.

## Production review

After a full Ariadne restart, check Home, Chat, Vault and Tools navigation,
the model selector, and status during an existing Vault job if one is available.
Verify that an idle resident model does not imply GPU ownership. Disconnect
and reconnect the browser monitor and check that the last reading remains
visible. Opening a completed Vault result must not load a model.

Rollback by reverting the Phase 2 commit and restarting Ariadne. No host binary,
network configuration or persistent job format changes are required. Phase 3
progress estimation and companion arbitration remain outside this phase.

## Production regression correction

The Phase 2 cache-copy edit accidentally changed `_home_mcp()` to convert a
cached Python module to a dictionary. Repeated calls raised `TypeError`,
interrupting Home health and new-chat creation for article launches. The
module is now returned unchanged. The status response still returns a shallow
copy of its own cached dictionary.

Regression checks cover repeated module access, new-chat creation followed by
cached article attachment, and the operational projection. After the full
restart, verify Home health, Discovery TLDR and Think with Ariadne, including
the article query in the new chat. The separate timing investigation is in
[Vault embedding timing](vault-embedding-timing-2026-12-18.md).

## Single-tab navigation

Discovery TLDR and Think with Ariadne create the durable chat before navigating
the current tab. Article IDs, action and prompt travel through the existing chat
URL handoff. The shared shell keeps internal links in the current tab, including
links supplied by plugins. External source links retain their existing behaviour.

The isolated browser preview verified Vault-to-Chat and Back with one tab.
After the full restart, check TLDR, Think with Ariadne, Vault-to-Chat and a
plugin workspace. Confirm Back returns to the previous workspace and external
source links still open separately.
