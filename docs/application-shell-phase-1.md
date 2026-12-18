# Application shell — Phase 1

## Scope

The shared shell now has a sticky, consistently sized header with navigation,
runtime indicators and model controls. Vault, Camera Console and News Service
use the shell. Focused plugin settings include Return to Tools, and Vault links
directly to Chat with Vault sources enabled.

Tools and About are the progressive navigation pilot. The shell and its
runtime polling remain mounted while workspace content and styles are replaced.
Tools cancels its pending registry request when unmounted. Browser history and
direct URLs remain available. Failed pilot loads fall back to document navigation.
Other workspaces still use full-document navigation until their session and
resource lifecycles can be validated individually.

The Vault loading gate retains its existing readiness and ownership behaviour.
Global navigation remains available above it. No backend job, inference policy,
checkpoint or infrastructure changes are included.

## Development preview

Run `python scripts/preview-application-shell.py` from the repository root and
open [About](http://127.0.0.1:18765/about). The preview binds to loopback and
uses read-only fixture responses. It cannot operate models, sessions or jobs.
Use Tools and About, browser Back and Forward, and the model menu to inspect
the shell. Other pages can be opened by direct URL, but their live backend
features are unavailable in the preview.

## Validation and limitations

- The focused shell regression tests and JavaScript syntax checks pass.
- The isolated browser preview verified Tools/About navigation and Back.
- Existing source-based tests in `test_home_navigation` and
  `test_workspace_shell` fail on pre-existing expectations for a Home source
  selector and the word Transcription on Create. Both expectations already
  fail against the unchanged HEAD markup.
- Live model ownership, durable jobs and chat sessions were not exercised by
  the fixture preview. They retain full-document navigation and their existing
  lifecycle code. A production rollout should include a smoke check of direct
  URLs, Vault completion reopening and chat history.
- Narrow-screen layout and the full workspace set still need Warren's visual
  acceptance. Production deployment is pending that review.

## Rollback

Revert this phase's commit and restore the prior deployed assets through the
normal deployment process. No data migration or runtime configuration change
is required.
