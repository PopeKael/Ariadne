# Pending Inbox filing

The Inbox recovers pending images from saved successful classification items
and current catalogue lifecycle state. It includes saved results from
interrupted analysis jobs, excludes explicit deferrals and active filing, and
deduplicates assets across jobs. A deterministic filing snapshot preserves
membership across restarts.

Destination preparation runs in the background. The Inbox shows progress and
enables approval only when every snapshot member has a validated destination.
The expandable preview lists proposed metadata, concerns and destinations.
Approval requires a fresh server-held authorization and explicit operator
action. The durable file job rechecks metadata and records approval with its
restart checkpoint in one transaction before the existing verified filing and
recovery process runs.

Preview authorizations expire after 15 minutes. The Inbox refreshes them
automatically. An interrupted filing job follows the existing explicit resume
or cancel procedure in Bulk jobs. No analysis is repeated by recovery.

Tests cover interrupted-job recovery, deferrals, changed metadata, guarded
filing, preview-only UI behaviour and a snapshot exceeding 10,000 images.
To roll back, revert the pending-batch change and restart the control plane
through its supervisor. Preserve the catalogue and filing journals.
