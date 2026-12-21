# Ariadne Resident Host migration

## Responsibilities

`ariadne-host.exe` is the small Windows resident process. It owns the
system-tray icon and menu, the per-user single-instance mutex, Python-core
startup/shutdown/restart, the Ollama server process lifecycle, the desktop
avatar overlay, and local named-pipe receivers. It does not reason about
queries, access the Vault, run inference, or replace Ariadne's HTTP server.

The Python Core remains `control-plane/server.py`. It owns Ariadne Home, the
HTTP API, retrieval, Vault access, routing, and tools. It sends model requests
through the Rust host's admission and residency IPC; Rust owns Ollama startup,
memory preflight, model admission, unloading and residency release. GPU
workload transitions unrelated to model residency remain coordinated by the
existing Python services. Home emits optional presentation hints through
`avatar_events.py`; transport failure is deliberately ignored by the core.

## Dungeon exclusive-workload handoff

The System page calls the Python Core's `/api/dungeon/start` boundary. Core
blocks new AI admissions, drains active work, suspends Home model leases and
asks this Host for the exclusive `dungeon` GPU lease before sending the launch
message. The Host starts the configured `ARIADNE_DUNGEON_EXECUTABLE` (default
`F:\AI\DungeonCrawler\DungeonCrawler.exe`) and waits for Dungeon's local HTTP
health endpoint.

Dungeon's tray is single-instance. A second launcher may signal the existing
tray and exit with code 0 before the application becomes healthy. The Host
therefore continues the readiness check after a successful early launcher
exit; once healthy, it reports `ACTIVE` and supervises the service endpoint
through normal tray-managed shutdown. After health stays unavailable for the
shutdown grace period, the Host reports `CLOSED`, reconciles GPU use, and
resumes Ariadne's runtime. Failed launches and failed restoration remain
reported as failures. Python restores still-live Home session model leases;
idle Home preload runs only when no session lease was restored.

The startup script reports the embedding-index file size without loading the
large JSON index into PowerShell memory. Vault retrieval remains owned by the
Python Core after startup.

## Build and manual run

From the repository root, with Rust installed:

```powershell
cargo build --release --manifest-path .\control-plane\host\Cargo.toml --target-dir .\control-plane\host\target-msvc
Start-Process .\control-plane\host\target-msvc\release\ariadne-host.exe -WorkingDirectory (Get-Location)
```

The host resolves Python in this order: `ARIADNE_PYTHON`, the repository
`.venv`, the conventional per-user Python 3.12 location, then `PATH`. It
launches `server.py` with `pythonw.exe` when available, so normal startup has
no console window. Set `ARIADNE_PYTHON` when a different interpreter is
required.

## IPC protocol v1

Pipe: `\\.\pipe\ariadne-control`

Messages are UTF-8, newline-delimited JSON. The host ignores malformed,
unknown-version, and unknown-state messages:

```json
{"v":1,"type":"state","state":"thinking"}
{"v":1,"type":"say","text":"Checking the Vault."}
{"v":1,"type":"show"}
{"v":1,"type":"hide"}
{"v":1,"type":"move","x":1600,"y":700}
{"v":1,"type":"reload_avatar"}
{"v":1,"type":"clear_status"}
```

Canonical states are: `idle`, `listening`, `thinking`, `searching_vault`,
`reading`, `cross_referencing`, `loading_model`, `working`, `speaking`,
`waiting`, `success`, `warning`, `confused`, `recovering`, `error`, and
`offline`.

Python callers should use `avatar_events.emit_state()` or the other helpers;
they must not open the pipe directly in request code.

## Ollama runtime protocol v1

Pipe: `\\.\pipe\ariadne-runtime`

The pipe uses a protected DACL for its owner, LocalSystem, and Administrators,
and rejects remote clients. Python opens it only when launched by the resident
host. Requests and responses are UTF-8, newline-delimited JSON. The current
request asks the host to ensure a local Ollama endpoint, model-store path, and
required model catalogue:

```json
{"v":1,"type":"ensure_ollama","endpoint":"http://127.0.0.1:11434","model_store":"F:\\AI\\Models\\Ollama","required_models":["qwen3.5:9b-q4_K_M"]}
```

The host validates the required manifests, starts Ollama with the selected
`OLLAMA_MODELS`, and verifies that the owned PID still listens on port 11434
and exposes the required catalogue. It logs process/version changes and
reconciles after an installer finishes. All model inference, explicit unloads,
startup cleanup, and idle/pressure release decisions pass through the Rust
custodian. Host lifecycle details are written to
`%LOCALAPPDATA%\Ariadne\host.log`.

Model admission returns a lease ID. Short inference calls release that lease
when they finish; a long-lived Home or Knowledge Vault session renews its lease
on its session heartbeat and releases it when the session closes. The host
expires a lease after fifteen minutes without renewal. Only one inference model
may occupy GPU memory at any time (`size_vram > 0`); admitting another GPU model
unloads any competing GPU-resident model and waits for `/api/ps` confirmation
before sampling WDDM memory and loading the target. `nomic-embed-text` runs
CPU-only (`num_gpu=0`, zero VRAM) without taking a Rust-host GPU lease, so
background embedding requests do not interfere with GPU model unloading or
switching. Admission uses verified runtime residency profiles stored at
`%LOCALAPPDATA%\Ariadne\host\residency-profiles.json`. A profile is keyed by
the exact Ollama model digest, Ollama API version, requested context length and
effective `OLLAMA_NUM_PARALLEL`. Chat requests calibration on demand when no
matching profile or verified warm residency exists. Other callers must enable
calibration explicitly. Rust releases competing GPU-resident
models, samples WDDM, preloads without a Vault prompt, then verifies the
requested context and full GPU residency through `/api/ps` (`size_vram == size`).
It records the WDDM total-memory increase and the before/after snapshots. A
calibration is accepted only when at least the configured 512 MiB post-load
safety reserve remains free (while cold pre-load checks and non-Ollama GPU
workload leases retain the 1 GiB reserve); otherwise Rust unloads the attempted
model, restores the prior idle GPU residency where possible, and returns the
measured reason. Catalogue file size is not used as a VRAM estimate, and
partial CPU offload for GPU inference models is not admitted. The Knowledge
Vault's explicit session start enables calibration for its 8K context; its
session lease still covers the full page session.

## Planned release requirement: Ollama model lifecycle checks

Future Ariadne releases should check model lifecycle state across the Ollama
library, Ollama's installed catalogue, and Ariadne's task assignments. The
check should:

- Show the exact installed model name and digest, its Ariadne assignments, and
  whether a newer library version is available for that same model tag.
- Verify that every configured assignment resolves to an installed model after
  a model update or tag change; report missing or ambiguous assignments.
- Keep model downloads explicit. After an update, verify the installed digest
  and assignment again, then require a residency profile for that exact digest
  before normal inference resumes.
- Report custom or locally created models as not checked against the Ollama
  library when no upstream version can be established.

Release acceptance should cover unchanged models, an available upstream
update, a completed update with a changed digest, a missing assigned model,
and a custom model without a library version. Ariadne must continue to show
which model is active and whether it is ready to serve requests throughout the
check and update lifecycle.

## Avatar assets

The renderer reads `assets/avatar/avatar_states.json`, then resolves the
filename for the semantic state. The current manifest names sixteen PNG
files, but the renderer boundary is filename-based rather than extension-
based. Missing or invalid assets are logged and do not terminate the host.
The transparent, borderless, topmost overlay has no taskbar button; close is
treated as hide. Its last position is stored under `%LOCALAPPDATA%\Ariadne`.

An Avatar Pack is a directory containing `avatar_states.json` and the files
named by its `states` object. The selected directory is stored in
`%LOCALAPPDATA%\Ariadne\configuration.json` under `avatar.enabled` and
`avatar.asset_directory`. The `/configuration/avatar` page validates all
sixteen canonical Avatar States, shows available thumbnails, sends Preview
events, and can open the selected folder. `reload_avatar` makes the running
host reread the file without restarting Python. Disabling the avatar hides
only the overlay; the host, tray, Python core, Home, and IPC remain active.
The setup page can temporarily test each canonical state or run the full
sequence; `clear_status` removes only the temporary status bubble and leaves
the current Avatar State unchanged.
Missing or invalid assets are logged once per state and fall back to `idle`;
if that is also unavailable, the overlay is hidden without terminating the
host. Manifest paths must remain inside the selected pack.

Animated entries are stored in the manifest's `animations` object. The Host
uses video presentation timestamps and the final frame duration to schedule
loops on a monotonic clock. Repeated status updates keep the current playback
generation. A new state stops it immediately. Individual Test overrides remain
active until another state is selected or Return to Idle is pressed.

For high-resolution clips, the Host uses the installed FFmpeg software
`libvpx-vp9` decoder to prepare display-sized transparent frames. FFmpeg must
be on the Host's PATH. The built-in Rust decoder prepares the cache if FFmpeg
is unavailable. This can take substantially longer. Display caches are limited
to 256 MiB per active clip. Larger clips use the streaming Rust decoder and
may lose frames if decoding cannot keep up.

The December 2026 timing acceptance used the saved Loading Model and Reading
clips. Both have 124 frames and a 5.167-second video timeline. Host logs showed
consecutive cycles 5.167 seconds apart, with no reported lateness. Repeated
production state events retained the same playback generation. The individual
Test override previously returned to Idle after two seconds, and Reading's
bounded presentation cue returned after 800 ms. Animated states now remain
active until a new state event arrives. The individual Test control stays
active until another state is selected.

## Startup migration

The normal user-facing entry is `Ariadne.lnk` in the current user's Start Menu
Programs folder. The separate startup entry is `Ariadne Host.lnk` in the
current user's `shell:startup` folder. Both target the release
`ariadne-host.exe` and use `host/assets/branding/ariadne.ico`:

```powershell
.\control-plane\install-startup.ps1
```

The installer audits and removes duplicate Ariadne-named shortcuts from the
user/common Start Menu and Startup roots before creating exactly those two
entries. It also refuses to install while the legacy Scheduled Task exists
unless `-RemoveLegacyTask` is supplied.

After confirming the host manually, remove the legacy task during migration:

```powershell
.\control-plane\install-startup.ps1 -RemoveLegacyTask
```

This requires no administrator rights. Remove the normal entry with:

```powershell
.\control-plane\remove-startup.ps1
```

Add `-RemoveLegacyTask` only when the old task should also be removed. The
scripts report an existing legacy task rather than silently creating duplicate
startup paths.

## Verification

1. Build the release executable.
2. Run one host and confirm the tray icon appears; a second host exits because
   of the `Local\AriadneHost` mutex.
3. Confirm `http://localhost:8765/` and `/api/status` work.
4. Use the tray menu to open Home, hide/show the avatar, restart the core, and
   exit. The host should remain alive when Python is unavailable or crashes.
5. Open `/configuration/avatar`, validate all sixteen states, save a test
   pack, Preview a state, switch to Disabled, then re-enable it and confirm
   the running host reloads the setting.
6. With a supplied test asset, send a `thinking` event from Python and confirm
   the visible pose changes. Delete that asset and confirm the idle fallback
   and bounded host log entry.
7. Inspect `%LOCALAPPDATA%\Ariadne\host.log`; it records lifecycle and
   transport diagnostics, not query contents.

## Rollback

The old Python tray is retained in `control-plane/tray.py`. During migration,
run:

```powershell
.\control-plane\start-ariadne.ps1 -LegacyPythonTray -OpenBrowser
```

Remove the Startup shortcut first if it is installed. Do not run both resident
paths at once; they are separate supervisors even though the old tray mutex
prevents two old trays from coexisting.

## Current limitations

The supplied artwork is intentionally absent. The Stage 1 renderer supports
static transparent PNGs only; animated WebP/APNG is reserved for a later
renderer implementation. Rust release build and Windows visual smoke tests
require a Rust toolchain and a desktop session.


## Lab Runner ownership

The host accepts `launch_lab_runner` with two lowercase 32-character hexadecimal
identifiers: run_id and launch_id. It constructs the canonical HTTPS Coding Runner URL,
launches installed Edge with fullscreen kiosk flags in a dedicated local profile,
and acknowledges LAUNCHED / FAILED / CLOSED to the core loopback callback.
The core validates a successful Qwen Code workspace, passing tests and saved
interactive preview checks before asking the host to launch; the Runner wrapper
separately reports READY after the sandboxed workspace preview loads.
Only one presentation session may run at once. Alt+F4 closes the session and the
host restores the avatar if it was visible before launch. Preview stays in Chat's
Workbench pane. Each launch has a separate profile under
%LOCALAPPDATA%/Ariadne/LabRunner/Sessions/<launch_id>, retained as owned runtime
state for session diagnostics and never committed. A kill-on-close Windows job
owns Edge and its descendants so host shutdown cannot leave an orphan kiosk.
Separate profiles prevent Chromium from delegating a new launch to an older
session. The coding-job view displays launch progress and errors next to its
Runner button.
Session completion follows the Windows job's active process count, not the exit
of Edge's starter, which can hand off to a child process. Host diagnostics record
the starter exit status and owned process count for failed-launch investigation.
At launch the host searches visible top-level windows whose processes
belong to the Runner's lifecycle job. It raises that window without changing size
or making it permanently topmost, requests foreground activation, and confirms
GetForegroundWindow matches. If necessary it briefly attaches the foreground
thread's input queue and the Runner UI thread's queue, then immediately detaches
both after activation. Attempts stop
after success or ten seconds; switching away afterward is respected. A separate
FOCUS acknowledgement records foreground=true/false without replacing READY or
terminal states. Workbench reports a denied activation honestly.

## Desktop Avatar animation slots

Open [Desktop Avatar configuration](https://ariadne.dia.net.au/configuration/avatar).
Expand **Animations** on any state, select a WebM in a slot, and press **Play**
to preview it. Use **Stop** to return to the PNG preview. Save the page to
apply changes to the running Host, then use **Test** to inspect the companion.
Replace or remove individual slots and save again as needed.

The shared Host player displays the PNG with no available animations, loops one
animation, alternates two, and randomly chooses among three without repeating
the current animation. Each clip uses its source timestamps. Changing state
interrupts playback, while status updates for the same state retain the timeline.

The manifest stores up to three optional filenames in `animation_variants`
and original display names in `animation_variant_labels`. Existing
`animations` entries remain readable and are retained as a compatibility
mirror when a state is saved. Uploads are validated before associations change.
The player shares a 256 MiB display-frame cache budget across clips and uses
streaming when an individual clip exceeds the cache limit.
