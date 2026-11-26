# Ariadne Discord webhook node

## Purpose

`packages/n8n-nodes-ariadne-discord` provides the dynamic Following registry
reader and Discord sender used by the Synology collector. It reads
`ARIADNE_FOLLOWING_CONFIG_PATH`, defaulting to
`/home/node/.n8n-files/following/following-config.json`.

Ariadne maintains sources, destinations, and the webhook credential references
in its local database and Windows Credential Manager. When Following changes,
Ariadne atomically syncs the current registry and webhook map to
`V:\ariadne-news-backend\following-config\following-config.json`. The n8n
Compose project bind-mounts this directory read-only. The file contains private
webhook URLs, so keep the Synology share ACL restricted. Never commit it, export
it, or include its values in execution logs or diagnostic output.

The node supports three operations:

- **Read Following Registry** returns only source and destination metadata.
- **Send Card** reads the candidate's destination and sends its existing
  Components V2 payload. Each input item is handled independently, so one
  destination failure does not stop later candidates.
- **Inspect Webhook Destination** makes a GET request and returns safe Discord
  destination metadata without posting a message.

The node never includes webhook URLs in workflow output. File read errors expose
only a safe operating-system error code such as `ENOENT` or `EACCES`. Network
errors remain uncertain outcomes and must be reconciled through the existing
delivery ledger before retrying.

The workflow retains its existing activation checkpoint, publication table,
delivery keys, receipt history, and n8n encrypted credential rows. The dynamic
sender uses the shared private webhook map; it does not require a Switch rule,
static destination allowlist, or new n8n credential whenever Ariadne adds a
destination. The existing n8n database and encryption configuration must stay
together during any Compose update.

## Build and test

From the package directory:

```powershell
npm install
npm run build
npm test
npm pack --pack-destination "D:\Downloads\N8N Automations\artifacts"
```

The package requires n8n's existing `n8n-workflow` runtime as a peer. The
`n8n.nodes` manifest path must match the emitted file at
`dist/AriadneDiscordWebhook/AriadneDiscordWebhook.node.js`.

## Synology installation

The existing n8n project bind-mounts `/volume1/docker/n8n/data` to
`/home/node/.n8n` and the Following config folder to
`/home/node/.n8n-files/following` as read-only. Install the package under
`/volume1/docker/n8n/data/nodes/node_modules/n8n-nodes-ariadne-discord`, then
recreate/restart the existing **n8n** Compose project. Do not run a second n8n
instance against its SQLite database.

Before restarting, verify the package manifest and emitted node file are
present on the existing data mount. After restart, verify `/healthz`, confirm
that the node loads, and execute **Read Following Registry** in production
mode. It must return the configured source and destination counts without any
webhook values. Confirm the schedule is one minute and that the round-robin
cursor advances by one enabled source per run.

## Recovering an unsent delivery

Do not retry an `inflight` entry based on age alone. Inspect the corresponding
execution first. If it failed before any Discord sender node ran, preserve the
row and mark its existing receipt `failed`; the workflow will retry it with the
next attempt number. If a sender ran or the transport outcome is uncertain,
reconcile against Discord before changing the ledger.

## Local test coverage

The package tests validate URL parsing, registry filtering, Components V2
payloads, per-item failure isolation, safe inspection output, and safe file
read-error reporting. They use a stub request helper; they are not evidence of
live Synology collection or Discord delivery.
