# Transfer notifications

The IRL Inbox and Browse views show completed VRL transfers with **Open in VRL**
and **Dismiss**. Dismissal hides only that receipt. The panel disappears when
there are no remaining notifications. Visible tabs refresh receipts every 15
seconds and when they become visible again. A new transfer gets its own receipt,
including when VRL reports an existing asset.

The IRL SQLite `acknowledgements` table stores the event sequence under a
`vrl-transfer:` key. The original `vrl_transferred` event remains in `events`.
No image, VRL asset, filing state or transfer record is deleted. The API lists
undismissed receipts at `GET /irl/api/v1/transfers` and accepts an idempotent
JSON POST to `/irl/api/v1/transfers/{receipt_id}/dismiss`.

The change requires the updated IRL package to be installed in Ariadne and its
control plane restarted through the normal procedure. To roll back, restore the
previous code revision. The acknowledgement rows can remain in the catalogue;
no schema migration or data restoration is required.

## Checkpoint verification · 30 December 2026

- VRL Python suite passed 89 tests, including the isolated TLS gateway and
  transfer round trip. JavaScript passed 23 tests.
- Ariadne focused IRL and shutdown suite ran 24 tests with one skip for the
  standalone VRL module, covered by the VRL suite. Six JavaScript tests passed.
- The new tests cover reopening the catalogue, idempotent dismissal, new
  receipts, preserved events and source hashes, panel visibility and stale
  refresh responses. Tests use temporary catalogues and images.
- The initial VRL run exposed a missing shutdown flag in the TLS test harness.
  The harness now supplies it. The complete VRL rerun passed.
- The full Ariadne suite was not rerun for this checkpoint. Its previous
  [regression triage](REGRESSION-TRIAGE-2026-12-29.md)
  records 12 unresolved baseline or environment-dependent modules. Live browser
  activation requires the normal control-plane restart.
