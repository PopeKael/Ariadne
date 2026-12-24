# Review avatar return to idle

Configured terminal animations previously took the looping animation path before
the host reached its terminal-state timer. Review acknowledgement also sent a
status string with the idle state. Terminal clips now play once, with a bounded
fallback for static assets. Returning to idle clears the transient status.

Review presentation events carry the review job ID. Leaving the workspace
retires only that job's presentation. A still-running operation continues and
its report remains available, while its later completion cannot take over the
avatar on another page. A different activity cannot be cleared by an old review
acknowledgement.

The release host must be started after the update. Restarting only the Python
core does not reload the native host. The prior executable is retained beside
the installed executable as `ariadne-host.before-review-idle.exe` for rollback.
The Python core also needs to reload the updated routes. Desktop playback remains
to be checked after a full host exit and launch.

Validation covered the review bridge, simulated navigation and acknowledgement,
Vault regressions and the Rust host suite. No production review records were
modified by the tests.

## Page-entry defaults

The shared page shell now requests the idle pose on page entry and refresh when
the operational snapshot shows no active work. It uses the existing Core
avatar preview endpoint, so this page-entry behaviour takes effect on the next
page load without restarting either process. Active work and explicit launches
retain their own state. Navigation never waits for the avatar request.
