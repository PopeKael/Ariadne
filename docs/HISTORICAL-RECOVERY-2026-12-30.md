# Historical Archive production recovery — 30 December 2026

> **Superseded live state.** Earlier incident notes below record the eight-image
> stop/resume sample and an older unrestricted run. The authoritative current
> stabilisation checkpoint is the final section of this file. The unrestricted
> job is paused. Do not resume it without operator acceptance.

## Mandatory stabilisation checkpoint

The read-only production catalogue showed 1,635 processed, 778 filed, 857
exceptions and 24,328 remaining. The exact old exception reasons were 792
`Subject classification remains ambiguous.`, 35 `Semantic review required:
Description needs review`, and 30 `Classification requires operator review.`
The 30 included 29 `other` suggestions and one additional missing description.
All 857 had saved suggestions from `qwen2.5vl:7b`, the same model used by Inbox.
The prompt, context, resize, temperature and JSON response shape were shared.

The divergence occurred after inference. Historical processing added a
historical-only requirement for subject keywords in both description and tags,
compared confidence against alternative categories, rejected `other`, and
required an acceptance gate after a sample. Inbox instead called the shared
semantic candidate and hard-quality assessment, retained uncertainty and
warnings as operator-review concerns, and used the established enabled
categories. The two-source subject requirement accounted for 792 exceptions.
The other 65 were semantic hard-quality cases. The corrected code has one
`assess_classification` path for Inbox and Historical Archive. It keeps
destination, enabled-category, integrity, duplicate, provenance and conflict
safeguards. It records concerns and automatically applies the operator's
historical Start Processing authorisation under the established Inbox rules.

One interrupted move was found in `verified_destination`, with the original source
and destination journaled and the destination SHA-256 verified. It was
recovered through the existing journaled move path. Original files are never
overwritten. Recovery records preserve the previous exception state and reason
until successful filing.

The current 857-image recovery job is `4065bc5d-119c-4148-8b88-1d91032d822f`.
It reuses saved analysis and performs a single recorded repair inference only
for missing descriptions. The job is running and remains independently
checkpointed. Its live counters and any new exceptions are in the catalogue.
This record makes no recovery completion claim. The separate unrestricted job
remains paused and has not been resumed.

Three fresh production-core restarts were navigated immediately in the internal
browser without an HTTP preflight, retry or manual refresh. Document TTFB was
488, 39 and 34 ms. Usable controls appeared at 1,343, 903 and 616 ms, and the
first thumbnail loaded at 1,398, 830 and 600 ms. The control-plane restart to
new core socket took 16.83, 23.58 and 45.53 seconds. These were new production
core processes under the existing resident Host. Windows itself and its file
cache were not restarted, so this evidence is not a three-boot cold-OS test.
The prior 30-second retry symptom did not recur in these three measured
navigations. Historical root discovery is separate background work. Earlier
telemetry measured it between 6.4 and 11.0 seconds, while local catalogue and
worker construction took approximately 3–8 ms. A stale-while-revalidate fix
keeps the last inventory available through refreshes.

The production browser selected three new root images, started a bounded job,
stopped after one verified image, and resumed the remaining two. The UI showed
`Stopping`, then `Paused`, and resumed from one of three. All three filed
automatically as `Screenshots/2026/2026-07-27-agency-dashboard.png`,
`Photographs/2026/2026-07-27-man-riding-motorcycle.png`, and
`Screenshots/2026/2026-07-27-production-dashboard.png`. The original physical
filenames were retained. Destination files were read back and matched journal
and catalogue SHA-256 values. Sources were absent, catalogue paths matched,
and journal states were `cleaned`. The first sample attempt was safely paused
by GPU admission because the exact vision-model residency profile had not yet
been verified. The existing Rust Host calibration path verified the model's
profile and released its lease before the sample resumed. No alternate
inference or filing path was introduced.

Photo Vault cold start now separates gallery browsing from archive discovery.
The original logs show the catalogue count reaching 73.7 seconds and archive
directory facts 55.5 seconds during concurrent startup activity. Later stage
timings put root enumeration at 6.4–11.0 seconds and directory facts at 291 ms.
Those measurements identify SMB discovery as the remaining variable stage,
while the live page rendered the local catalogue independently. The exact
30-second historical symptom was not reproduced during the three measured
core restarts.

## Earlier incident evidence

## Incident and safe stop

The operator initially reported eight exceptions. By the time the live catalogue
was inspected, the full job had reached 21 exceptions, zero filed and zero
failures. Job `45a48c16-424a-485e-9955-bb7945708cec` reached its paused boundary
with no running items or filing journal entries. Repeated read-only snapshots
confirmed it remained paused. The original job was never resumed.

The old UI could disable Stop during a request, and the worker checked the
job state separately from claiming the next item. A stop could therefore race
with a claim. Historical browser clicks were not individually recorded, so the
exact cause of each original click cannot be established.

Stop now immediately displays Stopping, persists the request, and serialises
state checking and item claiming with the stop transaction. The worker checks
again before processing, finishes any current verified transaction, records the
paused boundary and releases its work. Stop is idempotent. A partially completed
filing journal pauses the job for recovery.

## Classification mismatch

Inbox approval treats uncertainty as a review concern while enforcing hard
quality checks. Historical approval had treated those concerns as blockers and
rejected every Other category. The revised historical policy retains the hard
checks and uncertainty provenance. Where concerns exist, the subject must
appear in both the description and tags and outrank competing categories.
Other can map to Nature/Animals only when the saved evidence supports it.
Ambiguity, conflicts and integrity failures remain held.

The first eight original reasons, preserved in recovery events, were

| Source filename | Original reason |
| --- | --- |
| 1994-05-08-amusement-park-scene-2.jpg | Semantic review required: Unresolved uncertainty requires review; Classification uncertainty requires review |
| 1996-10-13-amusement-park-aerial-view.jpg | Same uncertainty checks |
| 1999-02-02-girl-and-dog.jpg | Same uncertainty checks |
| 1999-02-02-girl-with-puppy-2.jpg | Same uncertainty checks |
| 1999-02-02-girl-with-puppy.jpg | Same uncertainty checks |
| 1999-02-02-puppy-lounging-on-couch.jpg | Classification requires operator review |
| 1999-02-02-puppy-on-chair.jpg | Classification requires operator review |
| 1999-02-02-puppy-resting-indoors.jpg | Classification requires operator review |

At the initial checkpoint, the other 13 held images remained in the exception
queue. Their reasons and generated metadata were retained. Select a small set of held images and use
**Recover selected exceptions** to reuse their saved analysis.

## Production verification

The internal browser started controlled recovery job
`a86b2bb4-f17f-43b7-b058-a624e078627b` for the eight files above. Stop was
requested at 04:26:11 UTC and the worker recorded the boundary at 04:26:16 UTC
with one of eight processed. The browser displayed Stopping immediately.
The request returned HTTP 200. After the explicit sample resume at 04:26:36 UTC,
the sample completed eight filings. Each destination was read from the archive
and its SHA-256 matched both the catalogue and journal. All eight original
filenames were preserved, catalogue paths matched, sources were absent, and
all journal records were cleaned. No new inference was needed.

At the initial checkpoint, the full job had 25,942 pending items and 21 historical job errors.
Eight of those errors have separate successful recovery records, leaving
13 current exceptions. The completed sample awaited explicit operator acceptance
before full resume.
Inbox unattended authorisation is unchanged.

## Subsequent authorised processing

The remaining 13 original exceptions were recovered in batches of ten and
three. Three additional held records were reviewed using their saved analysis.
Their descriptions identified people, their contextual tags described the
setting, and their primary confidence exceeded the alternatives. A narrowly
scoped exception for those three filenames was logged in the approval decision.
All 24 recovered files passed destination SHA-256, catalogue path, source
absence and cleaned-journal checks.

The operator subsequently authorised full processing. The existing full job
was resumed through the browser at approximately 04:47 UTC. It was running at
the last check. The browser estimated roughly 74 hours at 5.83 images per minute.
This is a variable estimate, and completion has not yet been verified.
New exceptions can still be held under the two-source subject check. A proposed
change to that check requires explicit approval after automatic review flagged
the potential for misfiling. The job continues through other images.

## Recovery and rollback

Keep the live catalogue, journal and archive together. Do not restore a
pre-move database over the current catalogue or delete either copy of an
interrupted move. Inspect the journal and hashes before recovering a move.
If reverting code, stop the control plane at a safe boundary and preserve the
current database and journal. Reverting code does not reverse verified moves.
