# Photo Vault startup and historical processing

Photo Vault retains the existing IRL routes, database, storage and identifiers.
The Historical Archive view uses the shared gallery, thumbnail cache, viewer,
selection and pagination. It lists direct root files only. A background
directory scan verifies the catalogue listing. Until it finishes, the gallery
may show catalogue entries awaiting verification and selection is disabled.
Rescan is available for exceptional cases.

Start Processing explicitly authorises continuous historical filing. The worker
reuses reviewed metadata and saved analysis, applies the configured semantic
quality checks and uses the existing verified, no-overwrite filing routine.
It preserves physical filenames and records provenance. Exceptions and failures
remain available for inspection. Stop after current image pauses the job.
Resume is explicit after a restart. Optional subset tools are for development
validation and do not gate production. Inbox unattended filing remains separate.

## Startup investigation

Production request and stage timings are written to
`%LOCALAPPDATA%/Ariadne/irl-requests.jsonl`. The existing
`/api/startup` trace records core startup stages. Add `&perf=1` to a library
view URL to display browser timing under Library activity.

The production root enumeration measured 17.5 seconds for 25,963 images.
It runs off the browsing path. Historical schema installation and recovery
also run in the worker. Established catalogues open in WAL mode without
changing journal mode on every connection. A regression test holds a SQLite
write lock while checking that browsing continues and recovery proceeds after
the lock is released.

An earlier uninstrumented request took 53 seconds. The precise cause of that
older event cannot be established retrospectively. Subsequent instrumented
cold catalogue initialisation took 4–12 ms. Measure the browser and core
separately because the core restart includes shutdown and supervisor time.

The final production core restart reached a new ready instance in 17.92 s
from the graceful shutdown request. The new Python core listened after 2.72 s.
Internal-browser navigation to Historical Archive showed its first visible
thumbnail after 4.34 s and the visible gallery completed at 4.45 s. The root
verification continued in the background before selection became available.
The browser check opened the shared original viewer and selected and cleared
one image without starting processing.

## Historical review recovery

Open **Inspect catalogue** for a historical failure or exception, approve and
save the metadata, then choose **Recover and file**. Confirm the individual
verified filing. The full historical job remains paused. The worker rechecks
approval before filing and holds changed records for review. **Recover selected
images** remains available for up to ten held images. Check Bulk jobs if the
result is uncertain.

Focused tests cover the individual recovery route, failure and exception
states, checkpoint reconciliation and preserved pause state using disposable
files. Live browser acceptance of the new action remains outstanding.

## Recovery

Jobs and the move journal remain durable. A restart pauses interrupted historical
work until an operator resumes it. Preserve the catalogue and archive when
recovering an interrupted move. Never overwrite a destination or remove a
source without verifying its hash and catalogue state.

Run the focused checks with

```powershell
python -m unittest discover -s tests -p 'test_irl*.py'
python -m unittest discover -s tests -p 'test_photo_vault_startup.py'
node --test tests/test_irl_selection.cjs
```

In the Ariadne checkout the Python tests are under `control-plane`.

## Historical review guidance · 2027-01-01

Assisted Review highlights missing category and description requirements. Apply saved recommendations or edit and save the fields, then use **Recover and file**. After verification, **Next outstanding image** opens the next review. Approval alone does not move the file. The original failure remains in the audit history.

An empty legacy review could materialize default values and make saved recommendations appear stale. Acceptance now handles those defaults while preserving protection against real edits. Filing records destination timestamps for subsequent previews. The isolated internal-browser workflow was verified with synthetic files. The full historical job remains paused.

## Individual filename collisions

Individual historical recovery preserves the filename in a dated subfolder when the intended destination is occupied. If necessary it uses a SHA-256 subfolder. Existing files remain untouched, and the chosen path is audited. Full historical processing continues to hold collisions for review.
