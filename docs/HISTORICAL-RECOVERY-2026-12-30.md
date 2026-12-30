# Historical Archive production recovery — 30 December 2026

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
