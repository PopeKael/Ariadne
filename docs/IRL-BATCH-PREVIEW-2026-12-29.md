# IRL filing preview recovery

The Inbox reported a JSON parsing error after an HTML response. The original
response was not retained, so its source is unconfirmed. The saved 200-image
batch opened on retry. A local read-only destination preview took 30.72 seconds.
The previous UI held one HTTP request open for the entire destination check.

The batch UI now starts a read-only preview and polls for metadata and
destination progress. The server limits concurrent previews to two and shares
an in-progress preview for the same batch. Completed previews expire after
15 minutes and are lost on a control-plane restart. Retry preparation if
expired. Filing still requires explicit approval and current metadata tokens.
The existing synchronous endpoint remains available for single-image checks.

Regression checks cover slow previews, errors, shared work, route dispatch,
polling and a temporary-catalogue preview that leaves sources unchanged.
The production investigation did not submit any filing or inference.

To roll back, revert the preview change in each checkout and restart the
Ariadne control plane through its normal supervisor. Preserve the catalogue,
Inbox and archive.
