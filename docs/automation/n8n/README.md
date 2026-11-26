# n8n News Service workflow exports

These sanitized workflow definitions document the Synology workflows. Workflow IDs, node parameters and connection topology are retained; credential IDs and execution pins are omitted. Webhook URLs and tokens are never stored in workflow exports or Git. The existing encrypted n8n credential rows are retained; the current dynamic Following sender reads the private webhook map from the ACL-restricted shared config described below. The collector export describes the intended RSS retry, YouTube page fallback, collection status, and candidate diagnostics. Its live publication state is tracked in the dated audit below.

- `news-service-collector.json` — `VP0Bro3F98I523YD`, **News Service - manual collector (draft)**. The current published candidate (`f7df7a43-0c08-4190-a464-a6d580ab68ad`) has a one-minute schedule and dynamic Following registry loading. Live executions currently stop at **Load Following Registry** because n8n cannot read `/home/node/.n8n-files/following/following-config.json`; see the 2026-11-15 live audit below. The intended collector keeps the newest two publications per source, synchronizes them and delivery receipts to Ariadne, and sends through the destination map synchronized from Ariadne.
- `news-service-publication-snapshot.json` — `HGKHZh3Uuw88fJrl`, **News Service - LAN snapshot (draft)**. Reads the publication table, sorts newest first, and returns the newest two per source.

## Feed recovery and diagnostics

The local export retries RSS reads twice with a short delay. For each failed or empty YouTube feed it fetches the channel's videos, Shorts, and live tabs, then opens candidate watch pages and validates channel identity, video ID, publication time, and public availability before treating a result as a publication. The parser limits recovery to a small recent set per source. Normalized RSS and recovered publications rejoin the same cache, eligibility, and delivery path, so existing publication and Discord receipt keys continue to prevent duplicate posts. The HTTP fallback uses bounded retries and does not depend on the Ariadne sync endpoint. The live workflow's matching fallback nodes were present and executed in run #1270 on 2026-11-15; that confirms the path ran, not that every source returned results.

`Build Feed Diagnostics` upserts one compact status row per channel in **News Service Delivery Ledger**, plus a collection summary. A healthy RSS collection is `ok`; recoveries alongside RSS failures or empty feeds are `degraded`; and a run with no usable RSS or fallback results is `failed`. It records RSS errors, fallback outcome, latest recovered item, collection counts, and last error. This prevents a green n8n execution from being mistaken for a successful collection when every source failed. The node is present in the active workflow and executed in run #1270.

`Build Feed Diagnostics` records the check time and execution ID, entry/error counts, newest feed item, and the last feed error. Stable per-channel keys keep the table bounded as minute checks continue. `Prepare Discord Candidates` also records a stable per-video decision row when a feed item is newer than its source checkpoint, including whether it was skipped and the precise gate that skipped it, or whether it reached the delivery candidate stage. The existing inflight and delivery receipt rows remain authoritative for actual Discord attempts and outcomes. Diagnostic rows use separate key prefixes and are excluded from Ariadne's delivery-history sync.

These diagnostics let an operator distinguish an RSS outage recovered through channel pages, a source on which both collection methods failed, a candidate rejected by a named eligibility rule, and a candidate that entered Discord delivery but received an error or no receipt. The active Synology workflow is configured for a one-minute schedule. Ariadne synchronization is a separate best-effort branch; an unavailable Ariadne service should not stop cache updates or Discord delivery.

## Discord delivery path

`Load Following Registry` reads Ariadne's source and destination registry from `/home/node/.n8n-files/following/following-config.json` (overridable with `ARIADNE_FOLLOWING_CONFIG_PATH`). Ariadne synchronizes changes to `V:\ariadne-news-backend\following-config\following-config.json`; the n8n Compose definition mounts that directory read-only. The file contains a private webhook map alongside source and destination metadata. Keep the share ACL restricted; never include the file or webhook values in Git, workflow exports, logs, or support output. Existing n8n data, encryption configuration, publication rows, delivery history, and credentials remain intact.

`Prepare Discord Candidates` retains the activation boundary, source rules, delivery-key deduplication, and Components V2 formatter. The custom sender reads the current destination map for every run, so adding a destination in Ariadne does not require a Switch rule or a code edit in n8n. It handles each candidate independently and continues after a failed destination. Successful sends return safe Discord metadata to `Build Delivery Receipt` and `Persist Delivery Receipt`. The existing delivery ledger remains the authority for duplicate suppression and retry. Only production executions send or synchronize live; editor/manual runs remain dry runs. Historical execution #284 delivered two `ai_noise` cards (HTTP 200) and recorded their Discord message IDs in the existing ledger.

## Verification

Before the 2026-11-05 repair, the collector was hourly and ran on Synology independently of Ariadne. The 2026-11-04 22:00:59 scheduled execution (#284) completed successfully with 375 feed items across 25 enabled sources and the 50-publication review window (two per source). The production sync inserted one new publication into Ariadne, counted 41 duplicates and skipped the 8 historical baseline items. Two eligible AI Noise cards received HTTP 200 from Discord and their message IDs were recorded in the persistent ledger. The new Less Bitter card, “AI was responsible for the biggest hack in human history,” appeared first in Ariadne's Following view; “AI Lurches Towards RSI” appeared beneath it. Manual execution #285 completed successfully as a dry run and did not resend either card. Earlier bot failures remain historical rejected receipts and were not replayed.

`control-plane/test_news_n8n_stage4_workflow.py` checks the sanitized workflow's activation gate, delivery deduplication, two-item retention, dynamic destination routing, and receipt-ledger connections. Run it with the focused Ariadne News Service tests.

## Live audit — 2026-11-05

The live Synology database was inspected read-only through the existing SMB
mapping (`V:\n8n\data`). Initially, the active collector was hourly at published
revision `f5e117a9-726b-4b6b-a5bc-d04b75b68f94`. Production executions #303 and
#304 (2026-11-05 07:00 and 08:00 UTC) both failed in `Prepare Discord
Candidates` with `Node 'Code in JavaScript' hasn't been executed`. The cached
registry fallback (`Code in JavaScript3`) had run, while the live registry node
had not. Candidate preparation reads the live registry node without guarding
for that fallback case, so none of the three Discord sender nodes ran in those
executions. The active revision also does not contain the newer feed and
candidate diagnostic nodes at all; those four nodes exist only in the local
export. That is why no `__feed__:` or `__candidate__:` rows were present.

The repair was published in n8n at 2026-11-05 15:55:59 Bangkok time as
revision `50c07bf0-b88f-410b-a3e8-170af82d8040`. It changes the schedule trigger
to every 15 minutes and catches the missing live registry node when the cached
registry branch runs. The next production execution (#305) started at 16:00:59
Bangkok time and completed successfully at 16:05:56 while Ariadne was not
running. It processed 15 delivery candidates: five `ai_noise` and ten
`thailand_news`; all 15 webhook requests returned HTTP 200, Discord message IDs
were recorded, and the corresponding ledger receipts are `sent`.

Discord transport had already been working: before the repair, the receipt
ledger showed 12 successful sends. The failures were in candidate preparation
when the cached registry path was used, before any sender ran. The active live
workflow still does not include the four optional feed/candidate diagnostic
nodes described by the local export.

The authenticated n8n editor was used to publish the optional-node guard and
15-minute trigger. Ariadne was not required for that scheduled run or its
Discord delivery.

## Live audit — 2026-11-15

The Ariadne Home Following view loaded 52 cached videos. An earlier check
mistook the maximum `publications.collected_at` value for a sync heartbeat. It
is the insert time of the newest publication, so it does not show when the last
duplicate-only synchronization occurred.

Read-only inspection of the active n8n SQLite database confirmed workflow
`VP0Bro3F98I523YD` is active at version
`f13814b4-d730-4374-b8fc-04e3078c363f`. The schedule trigger continues to run
every 15 minutes. In execution #1270, collection, publication-window
maintenance, and the Ariadne sync node all completed. The sync returned
`ok=true`, `inserted=0`, `duplicates=52`, and `baseline_skipped=2`; the existing
Following set was synchronized, with no new publications found in that run.

Execution #1270 failed at `Code in JavaScript4` with
`Unknown delivery destination`. Its five delivery candidates included one
`news_d997167fc9cb243735d0fcc1` item, which is the Ariadne destination **Videos
to Watch**. The live validator and Switch accepted only `ai_noise`,
`thailand_news`, and `news_3cf8b10043ab9e794da82060` (**Wazza's Video Blog**).
The same error and failing node are recorded in executions #807 (2026-11-10),
#1160 (2026-11-14), and #1270 (2026-11-15). The six subsequent executions
#1271–#1276 reported success, but the live route remains absent and will fail
again when an eligible **Videos to Watch** candidate reaches delivery.

The two enabled sources assigned to **Videos to Watch** are Maxinomics and
Statrys. At that point, creating the destination in Ariadne did not update the
collector's static route. The failures persisted delivery receipts as
`inflight` before the validator threw. Later read-only verification tied seven
such rows to three pre-send failures; none reached a sender. They need a
controlled retry after the config becomes readable by n8n.

The later live candidate moved to dynamic file-based routing and a one-minute
schedule. Its active version is `f7df7a43-0c08-4190-a464-a6d580ab68ad`. Read-only
inspection of n8n's SQLite database confirmed executions #1355–#1428 fail at
`Load Following Registry` with
`The Synology Following configuration file is unavailable or invalid.` The
valid host-side configuration exists on V: (7,495 bytes, 27 sources, 4
destinations), and `/volume1/docker/n8n-compose/compose.yaml` declares its
read-only bind mount. Before Compose recreation, Docker inspection showed the
running `n8n-n8n-1` container had only the persistent database mount at
`/home/node/.n8n`; the Following mount was absent. After recreation, the
read-only bind mount appeared, but the n8n process (`uid=1000`, `gid=1000`)
still could not read the file. A root inspection inside the container showed
both the mounted directory and file as mode `0700`, owned by `uid=1026`,
`gid=100`. Thus there were two sequential faults: a stale container without
the mount, followed by restrictive host file permissions that deny the
container user traversal and read access. The permission repair is still
pending; the config has not been made broadly readable. Direct host `sudo`
inspection commands are not authorized by the NAS sudo rule, which permits
Docker only.

The same database confirms seven unsent attempts remain `inflight` with no HTTP
status or Discord message ID. Executions #807, #1160, and #1270 all failed at
`Code in JavaScript4` with `Unknown delivery destination`; the Discord sender
nodes did not execute in any of those runs. In #1270, all five candidates were
marked inflight before the batch validator failed. That includes video
`ibbxQPhhRaA`, “I Planned My Retirement for a World That No Longer Exists,”
assigned to Wazza's Video Blog and published at `2026-11-15T02:19:02Z`.
These entries are confirmed unsent and can be retried after restoring config
access by changing their existing receipts to `failed` while preserving
attempt history. Do not replay any other inflight entry without its execution
showing that no sender ran.

### Adding a custom destination

The Ariadne Discord Settings **Add Destination** action stores the webhook URL
in Windows Credential Manager and its reference in `news-service.sqlite3`.
Ariadne then atomically synchronizes the current registry and webhook map to
the restricted V: share. n8n reads the new map on its next run. No destination
credential or routing-table edit in n8n is required. If a run fails after
writing an `inflight` row, inspect the execution before retrying; only a
confirmed pre-send failure is safe to mark `failed` for retry.

## RSS outage audit and fallback — 2026-11-12

Production executions between 13:30 and 14:30 Bangkok time reported YouTube
RSS HTTP 404 responses across all 27 configured sources. A later scheduled run
recovered without a configuration change and delivered Pope Kael's missed
video at 15:01 Bangkok time. At 15:06, matched feed requests returned HTTP 200
from both Synology and the Windows desktop, with YouTube RSS server headers and
valid Atom entries. This points to a transient YouTube RSS outage rather than a
persistent Synology IP block or malformed local request. The failed 404 bodies
were not preserved in those executions, so the exact upstream response page
could not be compared retrospectively. FreeTube maintainers have also
documented recurring YouTube-wide RSS outages in 2026.

The recovery implementation in `news-service-collector.json` adds bounded RSS
and page-request retries, a YouTube channel/watch-page parser fallback, source
and collection status rows, and a placeholder item so the publication merge
still executes when RSS returns no normalized items. The 2026-11-15 live audit
above confirms these fallback and diagnostic nodes are present in the active
workflow and ran in execution #1270. The remaining failure is the separate
Discord destination routing gap recorded in that audit.
