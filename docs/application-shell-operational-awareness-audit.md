# Ariadne application shell and operational awareness

**Architecture audit and proposal · 18 December 2026**

**Status** Navigation and Phase 2 were accepted in production on 18 December.
See the [accepted checkpoint](checkpoint-2026-12-18-navigation.md). Phases 3
and 4 remain deferred pending approval. The proposal below is the original audit.

Decision requested from Warren. Approve the staged work below, beginning with
navigation and read-only state presentation. No application code, deployment,
infrastructure identifiers or runtime configuration were changed for this audit.

## Baseline and evidence

The existing browser application and native Rust Host remain the foundation.
Chat is the primary interaction surface, Vault and Tools are supporting
workspaces, and the desktop companion presents activity. The immediate opportunity
is to reuse the shared shell and existing state streams.

Source review found the following.

| Component | Current behaviour | Gap |
| --- | --- | --- |
| [Shared shell](../control-plane/page-shell.js) and [styles](../control-plane/page-shell.css) | Builds a header, navigation, model selector and runtime indicators on each document. Polls `/api/status` every five seconds, coalesces requests and emits `ariadne:runtime`. Model control has its own refresh. | Links perform full document navigation. Header is relatively positioned, and breakpoints change its height from 66 to 100 pixels or wrap it. Narrow layouts hide runtime chips. Navigation coverage differs from the set of routes. |
| [Workspace pages](../control-plane/knowledge-vault.html) | Most HTML pages include the shared shell. Vault has its own header and gate. Camera Console and News Service include shell CSS but lack its script. | Vault and Camera lack the global shell. News Service and the legacy Open WebUI loader need an explicit coverage decision. The root and System routes both serve `index.html`, so Home naming needs care. |
| [Home and Chat](../control-plane/home.js) | Share session, chat and activity code. Chat has durable chat IDs and streaming requests. Home fetches cached news, activity and adaptive data separately. | Navigation can close a session and use full reloads. Home refresh has a 15-second interval and can overlap user-visible states. Loading, stale data and refresh are not consistently distinguished. |
| [Vault UI](../control-plane/app.js) and [control plane](../control-plane/server.py) | Durable worker control files, run checkpoints, completion reports and session reattachment support read-only result restoration. The shell sees only a compact Vault activity projection. | Previous completion, current readiness and current Inbox queue are mixed. Worker status carries source and segment information, but stage and timing information is incomplete and may be stale after completion. |
| [Filing Assistant](../control-plane/configuration.js) | The cleanup plugin opens a focused configuration route. Its Back link currently points to full configuration. Preview and apply have separate controls. | Focused workflow needs an explicit Return to Tools link. Keep unsaved configuration and apply confirmation intact. |
| [Home activity](../control-plane/activity_state.py) | Core publishes state, sequence, timestamp and message; Home reads the current snapshot. The core asynchronously maps states to avatar events. | The current snapshot is global despite the per-chat interface. Concurrent chats can overwrite the visible state. It does not describe browser connectivity or all background jobs. |
| [Plugin activity](../control-plane/plugin_activity.py) and [presentation](../control-plane/core_activity_presentation.py) | Semantic events include activity ID, plugin, capability, state, stage and optional progress. A bounded recent window and asynchronous JSONL sink support diagnostics. Core maps events to existing avatar states. | The event stream is not a durable job registry. Mapping is best effort and stage-name dependent. Events from different producers can compete for companion presentation. |
| [Avatar IPC](../control-plane/avatar_events.py) and [Rust Host](../control-plane/host/src/main.rs) | Versioned named-pipe events deliver canonical states and status text. The host owns presentation timing and existing assets. | Pipe availability establishes delivery readiness, not that a particular animation played. The host receives presentation hints and does not independently know the browser route or durable job result. |

The production `/api/status` read on 18 December returned host
`WAZZA-MSI`, deployment `RUN · HERA` / `prod`, Rust Host online and GPU
ownership `NONE` with transition `IDLE`. The sample reported zero active
Vault jobs, one Vault session and a completed ingest. A session count is not a
job count. This is a point-in-time observation. It does not establish that the
displayed segment is current or that the browser is connected. No production
workload was started for this audit.

## Infrastructure topology

| Identity or layer | Evidence and responsibility |
| --- | --- |
| WAZZA-MSI | Host reported by the production status API. Windows workstation runs the resident host, Python control plane, local Vault and local inference. This is the host identity to display. |
| Ariadne public origin | `https://ariadne.dia.net.au` is the configured browser origin. The [HTTPS gateway](../control-plane/https_gateway.py) forwards to the loopback control plane, default `127.0.0.1:8765`. The gateway is owned by the application process. DNS and certificate configuration remain unchanged. |
| Rust Host | Resident Windows process and desktop companion. Named pipes `ariadne-control` and `ariadne-runtime` serve presentation and runtime coordination respectively. It governs model admission, GPU workload leases and residency. It is a process on the workstation. |
| HERA / KStore | Existing Synology at `192.168.1.200`. RUN selects Signal at `:8788`, Discovery at `:8789` and article cache at `:8790` by default. These are configured service endpoints with environment overrides. See [deployment configuration](../control-plane/server.py) and [Compose](../compose.hera.yaml). |
| Deployment mode | RUN means HERA production services. DEV is a process-local, currently unavailable manual local mode. It does not imply a separate physical workstation. Docker is build/deploy infrastructure and is outside normal runtime control. |
| Inference | Local Ollama at `127.0.0.1:11434` by default in the control plane. Provider registry also supports other configured inference providers. Selected chat model, loaded models and active inference leases are separate facts. The sample showed Qwen resident and Nomic on CPU. |
| GPU | Rust Host arbitrates leases and samples WDDM. GPU owner `NONE` means no current workload owner in the reported projection, even when models or other applications occupy VRAM. Show total/free memory, workload owner and model residency independently. |
| Other local services | Oracle defaults to `:8755`, optional God's Eye View to `:4173`, image engine to `:8188` and video renderer to `:8766`. These are configured local endpoints, not proof that every service is running. The sample reported God's Eye View stopped. |
| Vault | Production status resolved `D:/Downloads/KnowledgeVault` from saved configuration. Project files and durable run reports own ingestion evidence. The browser monitors it. |

Do not rename HERA, WAZZA-MSI, RUN, service instances or endpoints. Prefer
display labels derived from configured identities. Show actual values and
provenance in System, with compact labels in the shell. A health check should
report each service's own response and timestamp. This audit did not inspect
NAS containers or independently verify DNS, service versions or TLS renewal.
See [Networking and HTTPS](NETWORKING-AND-HTTPS.md) and
[HERA access](hera-ssh-access.md) for ownership boundaries.

## State ownership and communication

| State | Authority | Suggested presentation |
| --- | --- | --- |
| Job execution | Worker checkpoint and control status, validated against published reports; control-plane process registry while running. | Running, pausing, paused, stopped, interrupted, releasing, complete or failed. A persisted completion outranks a stale running control file. |
| Monitor connection | Browser request/heartbeat results and last successful response. | Connecting, connected, reconnecting, offline with last update time. A disconnected monitor does not stop a job. |
| Workspace context | Browser URL and navigation lifecycle. | Current workspace and optional focus. Do not infer execution from an open page. Browser context is local to the tab. |
| Model and GPU | Rust Host leases, residency inventory and WDDM sample. | Loading, resident, released, owner and sample time. Resident does not mean working. |
| Service health | Individual service health responses and cache timestamps, projected by the control plane. | Online, degraded, unavailable, stale or unknown. A failed poll cannot establish that a service stopped. |
| Conversation | Core activity stream and chat identity. | Reading, searching, thinking and answering with a sequence and timestamp. Scope the displayed state to the intended chat. |
| Companion | Core presentation mapping and Rust Host canonical state protocol. | Existing visual states and short status messages. Core owns priority and expiry. The host handles rendering and dwell. |

The shell currently uses a single runtime snapshot for its chips, but the
Home activity stream, plugin stream, Vault status and avatar events use
different contracts. The avatar pipe is best effort. It has no durable replay
or acknowledgement of rendered state. Some callers also emit directly to it.
The shared state should be a read-only projection of those owners.

Propose a versioned operational snapshot with source, activity ID, state,
stage, observed time and sequence where available. Keep connectivity,
workspace, residency and job state in separate fields. Preserve the existing
APIs during migration. Exclude private prompts, source contents, credentials
and session tokens from global status. The Core should select companion
presentation using explicit priority and expiry. For example, foreground
answering can take priority over background ingestion, with the background
job still visible in the shell. Resolve competing events deterministically,
ignore stale events and return to idle when activity expires. No LLM is needed.
The Rust Host remains responsible for animation timing and existing assets.

## Incremental proposal

### 1. Consistent shell and navigation

Reuse the existing header, CSS and runtime request coalescing. Inventory the
actual route-to-page mapping and add the shared shell to missing internal
workspaces. Keep navigation in the current tab. Use a stable header height
per breakpoint, reserve indicator space and keep essential status accessible
on small screens. Add Return to Tools in the focused Filing Assistant view.
Expose Chat directly from Vault with the existing knowledge mode parameter.
Keep explicit browser links for deep links and fallback navigation.

Start with full document navigation and consistent sizing. Then evaluate
progressive same-origin navigation for a small set of compatible pages.
Keep the shell mounted while replacing the workspace content. Each opted-in
workspace needs explicit mount and unmount hooks for timers, listeners,
requests, chat streams and session ownership. Use the History API, preserve
query parameters and support back, forward, refresh and direct URLs. Fall
back to normal navigation on unsupported routes or failed loads. Keep
external services and specialized pages outside this first pilot. No iframe
or framework migration is required.

Acceptance checks include stable header dimensions across routes and viewport
sizes, keyboard navigation, focus restoration, a single tab, history and
reload behaviour, and no duplicate timers. Test navigation while a chat
streams and while a Vault job runs. Verify page exit cannot stop a worker.

### 2. Read-only operational projection

Add a small Core adapter over the existing job registry, durable Vault status,
Home activity stream, plugin events and Rust Host runtime observations.
Publish timestamps, freshness and availability explicitly. Retain current
endpoints for older clients. Begin with Vault and Home, then add other
workspaces as their state contracts are verified. Avoid expensive scans or
model loading on shell mount. Cache read-only summaries and bound polling.

Distinguish loading the page, fetching data, refreshing cached data and
showing stale data on Home. Preserve the last good snapshot during refresh.
Use a clear unavailable state when no snapshot exists. Show reconnecting
locally when the browser loses contact, without publishing a false job stop.

Acceptance checks include concurrent jobs, stale timestamps, failed polls,
backend restart, disconnected tabs and an idle resident model. Check that
the companion receives the same semantic decision as the status display,
with no sensitive content in global events.

### 3. Vault progress and completion

Keep the durable completion report prominent with accepted, review,
rejected and failed counts and the current queued Inbox items. Separate
previous results from readiness to start. Reading a completed result must
never acquire a model lease. Show diagnostics in a collapsed section.

Extend worker status at safe boundaries with run ID, stage, completed and
total documents, current document segment, start time and accumulated
active time. Use measured progress only. Estimate remaining time from
observed work in the current stage after enough samples, and label the
estimate approximate. Pause the estimate during pauses and show unknown
for stages without a measurable denominator. Do not treat segments as
equal-sized documents or claim embeddings are finished before publication.
Preserve checkpoint integrity and existing resume rules.

Acceptance checks cover uninterrupted and resumed runs, pause and resume,
embedding failure, zero eligible documents, manual review, late arrivals,
completed-result reopening and browser closure. Verify no duplicate
processing, stable reports and no model load on result viewing.

### 4. Companion integration and naming

After the projection is stable, route semantic presentation through a single
Core arbiter using the existing host protocol. Audit direct emitters before
changing them. Keep old canonical states and assets, with a text fallback
for unsupported states. Use short status text for loading, working, paused,
complete, idle, reconnecting and offline. Completion is a bounded event
followed by idle. A background job may continue while the browser is offline.

Apply the verified infrastructure labels to the shell and System view.
Keep detailed endpoint and provider data in System. Avoid changing service
identifiers, network bindings, TLS, provider configuration or GPU policy.
Test out-of-order events, competing activities, host unavailable, expiry
and recovery. Companion delivery failure must never block a job or chat.

## Dependencies, risks and release gates

| Risk | Mitigation |
| --- | --- |
| Partial navigation breaks page scripts or session cleanup | Opt in per route, make lifecycle hooks explicit, retain full navigation fallback and test browser history. |
| Shell creates GPU work or changes ownership | Make status reads side-effect free. Test result viewing with model admission mocked and assert no calls. |
| Stale or conflicting state misleads the companion | Include source, sequence and freshness. Define priority, expiry and cancellation before enabling new mappings. |
| Frequent polling increases load | Reuse the current coalesced request, use bounded projections, back off on errors and avoid full Vault scans. |
| Layout shifts and inaccessible indicators | Reserve space, test desktop and narrow layouts, use text labels and accessible status announcements. |
| Deployment disrupts running work | Validate in temporary vaults and a development instance, review active work before any future restart and retain rollback to the current commits. |

Each phase should have focused Python and JavaScript tests plus internal-browser
visual checks. Use existing Rust tests for protocol compatibility. Release
navigation first, then the read-only projection, then progress and companion
mapping. Keep production on the existing path until each gate passes.

## Deferred

Dedicated appliance and unattended ingestion, cloud inference migration,
AI-generated companion animations and expanded Avatar Studio work remain
outside this proposal. No implementation or deployment is authorised by
this audit.
