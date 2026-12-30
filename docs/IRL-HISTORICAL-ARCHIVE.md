# Historical Archive

The Historical Archive view processes image files directly inside the configured
archive root. It never walks subdirectories and never enables Inbox automation.
Browse to **Image Reference Library → Historical Archive**.

## Read-only baseline

On 30 December 2026 the configured root contained 25,963 images and 16 excluded
directories. All 25,963 images were catalogued with hashes and unchanged
size/mtime. No catalogue root image was missing on disk. All require filing.
Of these, 25,945 were indexed and 18 reviewed. Seventeen reviewed records met
the current semantic quality checks and have usable categories. One reviewed
record requires further attention. There were no saved classification suggestions.
Two reviewed records had saved enrichments with confidence 0.7 and 0.8. Their
reviewed metadata takes precedence when complete. Unreviewed suggestions below
the historical threshold are held for review.

The read-only audit can be repeated without decoding or changing files.

```powershell
python -B scripts/irl_historical_audit.py --root '\\KStore\home\Photos\PhotoLibrary' --database 'D:/AriadneData/irl/catalogue.sqlite3'
```

The audit compares direct directory entries with a read-only SQLite snapshot.
The counts describe the baseline, not a promise about the current archive.

## Operation

Archive writes and the existing local classifier must be available. The
historical controls require their own explicit authorisation and do not change
`allow_unattended` or Inbox cleanup settings.

1. Inspect discovery and select up to ten root images. With no selection,
   the first ten eligible images are used. Start the controlled subset.
2. Inspect the results, destinations and catalogue records. Stop after the
   current image when needed. Resume explicitly after a stop or host restart.
3. Accept the completed subset only after verifying its results. At least one
   verified filing is required. Starting the full archive remains a separate
   explicit action. No full job is started by installation or acceptance.
4. Review held images through the catalogue link. Return a resolved exception
   or failure to the queue for a later authorised run. A reappeared source
   requires manual inspection and is never automatically removed.

The displayed rate uses active session time, excluding pauses. ETA applies to
the current job and includes held items in the processed count. Discovery
refreshes periodically and after explicit refresh. The remaining counter
excludes held exceptions and failures, which are counted separately.

## Safety and recovery

The policy reuses complete reviewed metadata and saved suggestions or
enrichments before requesting local vision. New inference uses the existing
GPU admission and model lease. Automatic approval requires an enabled,
non-Other category, confidence of at least 0.95 and passing semantic checks.
Confidence is a model heuristic. Ambiguity and processing failures are
persisted and processing continues. Resource denial pauses the job.

The existing filing policy selects the category/year destination. The
historical path preserves the physical filename, including legacy names.
The existing verified staging and no-overwrite publication routine is shared
with Inbox filing. A durable journal records the move. SHA-256 is checked
before updating the existing catalogue identity and removing the verified
source. Metadata provenance and events remain attached to that identity.
Destination conflicts are held without overwriting. A restart pauses historical
jobs, including queued jobs, until explicitly resumed.

Back up the catalogue with the existing SQLite backup procedure before
activation. Preserve the archive and configuration. For interrupted moves,
resume the recorded job or return a failed item to the queue after inspecting
the journal and both paths. Never manually remove either copy until hashes
and catalogue state are verified. Rollback requires stopping the control plane,
preserving the current catalogue and journal, and restoring the prior source
revision. A pre-move catalogue backup alone does not reverse file moves.

## Verification

Focused tests cover scope, authorization, saved metadata, conflict protection,
failure continuation, resource pause, stop/resume, restart recovery, interrupted
publication and catalogue integrity. The internal-browser preview used synthetic
images. Three temporary copies of reviewed real records filed with matching
hashes and SQLite integrity. Three separate temporary copies were analysed
through the admitted Ariadne adapter and all were held for review. No live
archive files or production catalogue rows were changed during these checks.

```powershell
python -B -m unittest discover -s tests -p test_irl_historical.py -v
python -B scripts/verify_irl_historical.py --root '\\KStore\home\Photos\PhotoLibrary' --reviewed-catalogue 'D:/AriadneData/irl/catalogue.sqlite3'
```

The verification script uses temporary copies. Its optional
`--ariadne-control-plane D:/Downloads/Ariadne/control-plane` requests real
admitted inference on up to three copies. Production subset acceptance and
full processing remain operator actions after the normal control-plane restart.
