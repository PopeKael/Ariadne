# Historical Archive

The Historical Archive view processes only images directly in the configured
archive root. It uses the existing Photo Vault gallery, catalogue thumbnails,
pagination, selection controls and original-image viewer. It never walks
subdirectories and never enables Inbox unattended filing.

## Processing rules

Inbox and historical approval call the same `assess_classification` function
and `quality_findings` checks. Subject must be enabled and the established
hard quality checks must pass. Existing reviewed metadata, saved suggestions
and enrichments are reused. Model uncertainty and quality warnings remain in
the approval audit as concerns. Historical authorisation accepts those concerns
under the same operator-approved classification rules used by Inbox filing.
Historical processing does not require subject keywords in both description
and tags, compare confidence with alternatives as an extra gate, or reject the
established `other` category.

Filing uses the established `filing_policy.proposal`, `publish_verified` and
`remove_verified` mechanisms. The existing physical filename is kept. Existing
destination conflicts, category validation, content changes and incomplete
journals remain protected. A SHA-256-verified journal, catalogue update and
audit events are required before a source is removed.

## Controls and recovery

**Start Processing** explicitly authorises continuous historical archive
processing. It does not grant Inbox unattended authorisation. Stop is persisted
and serialized with the worker's next-item claim. The current image completes
its safe transaction before the worker pauses and releases inference resources.
Resume uses the saved job checkpoint. Startup recovery pauses active work and
never resumes it automatically.

Recover selected or bulk exceptions reuses saved semantic results. Missing
descriptions may receive one recorded, schema-constrained description repair.
Original analysis and repair attempts remain in the audit trail. Original exception
reasons remain visible until a filing is verified. A recovery request event
records the previous state and reason. Genuine ambiguity, policy violations,
conflicts, and filing failures remain in the exception queue.

Archive discovery is read-only and root-only. After the first inventory,
stale-while-revalidate refresh keeps the last verified gallery available while
background SMB enumeration runs. Missing directory facts are indexed in short
transactions after the root list is published. Processing waits for indexing. A refresh failure is displayed without
discarding the available catalogue view. Each image is independently checked
before classification and filing.

## Diagnostics and verification

Production stage timings are written to
`%LOCALAPPDATA%\Ariadne\irl-requests.jsonl`. Browser performance marks on the
Photo Vault page report document TTFB, API response, catalogue render, first
thumbnail and usable controls. Catalogue browsing reads local indexed data;
archive enumeration and maintenance are background work.

Focused regression tests cover shared classification policy, recovery status
visibility, root-only scope, stop/resume, interrupted journal recovery,
duplicate protection, integrity and catalogue consistency.

```powershell
python -B -m unittest discover -s tests -p test_irl_historical.py -v
node --check irl/web/app_v4.js
```

The dated production stabilisation record documents observed cold-core
restarts, live browser timings, the controlled filing sample and the recovery
checkpoint. Full-archive processing remains paused pending operator acceptance.
