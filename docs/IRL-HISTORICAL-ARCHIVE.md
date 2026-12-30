# Historical Archive

The Historical Archive view processes image files directly inside the configured
archive root. It never walks subdirectories and never enables Inbox automation.
Browse to **Photo Vault → Historical Archive**.

## Read-only baseline

On 30 December 2026 the configured root contained 25,963 images and 16 excluded
directories. All 25,963 images were catalogued with hashes and unchanged
size/mtime. No catalogue root image was missing on disk. All require filing.
Of these, 25,945 were indexed and 18 reviewed. Seventeen reviewed records met
the current semantic quality checks and have usable categories. One reviewed
record requires further attention. There were no saved classification suggestions.
Two reviewed records had saved enrichments with confidence 0.7 and 0.8. Their
reviewed metadata takes precedence when complete. Unreviewed suggestions that
fail the configured semantic quality rules are held for review.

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

1. Open Historical Archive. Catalogue thumbnails appear while the root is
   verified in the background. Selection and processing wait for verification.
2. Select **Start Processing** to authorise continuous historical filing.
   Optional validation tools can run a controlled subset for development checks.
   Normal production starts require no recurring subset acceptance. A full job
   paused by the incident recovery safeguard requires acceptance of a completed
   recovery sample before it can be resumed.
3. Stop after the current image when needed. Resume explicitly after a stop
   or host restart. Installation never starts a full job.
4. Review held images through the catalogue link. Select up to ten exceptions
   or failures in the gallery and use **Recover selected exceptions** to retry
   using saved analysis. A reappeared source requires manual inspection and is
   never automatically removed.

The displayed rate uses active session time, excluding pauses. ETA applies to
the current job and includes held items in the processed count. Discovery
refreshes automatically. The remaining counter
excludes held exceptions and failures, which are counted separately.

## Safety and recovery

The policy reuses complete reviewed metadata and saved suggestions or
enrichments before requesting local vision. New inference uses the existing
GPU admission and model lease. Historical approval uses the Inbox hard quality
checks. Origin uncertainty is retained in the metadata and audit record.
Where concerns exist, the proposed subject must be supported by both the
description and tags, with higher confidence than competing categories.
Three explicitly identified historical records have a logged exception for
people described in the text with contextual tags. All other checks still apply.
An Other suggestion can be mapped to Nature/Animals only with this evidence.
Confidence is a model heuristic. Ambiguity and processing failures are
persisted and processing continues. Resource denial pauses the job. An
unfinished filing journal pauses processing for recovery.

Stop is persisted and checked under the same database write lock used to claim
the next item. The interface immediately displays Stopping. The current
transaction finishes before the worker records the paused boundary. Resume
requires an explicit action. See [the production recovery report](HISTORICAL-RECOVERY-2026-12-30.md).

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
publication and catalogue integrity. The production recovery report records
the controlled live sample and its hash and catalogue checks.

```powershell
python -B -m unittest discover -s tests -p test_irl_historical.py -v
python -B scripts/verify_irl_historical.py --root '\\KStore\home\Photos\PhotoLibrary' --reviewed-catalogue 'D:/AriadneData/irl/catalogue.sqlite3'
```

The verification script uses temporary copies. Its optional
`--ariadne-control-plane D:/Downloads/Ariadne/control-plane` requests real
admitted inference on up to three copies. Start Processing remains an explicit
operator action after the normal control-plane restart.
