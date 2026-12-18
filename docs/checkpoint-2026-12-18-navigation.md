# Navigation and operational awareness checkpoint · 18 December 2026

## Stable production baseline

Warren confirmed production acceptance of the single-tab navigation release.
The accepted application commit is `5d66a36f42c045090eddf46957d0c790a79cc86e`
on `main`. This checkpoint records that acceptance. No further production restart
or functional change was performed for the checkpoint.

The navigation audit is complete through Phase 2. The shared shell retains
Phase 1 navigation, history and workspace lifecycle improvements. The Phase 2
read-only operational projection remains in place with existing runtime and job
authorities. The cached MCP module correction restored Home health and article
chat creation. Discovery TLDR and Think with Ariadne now create chats in the
current tab and preserve article context. Vault-to-Chat and plugin links stay
in the current tab. External source links may open separately.

The focused navigation, article handoff, shell and operational-state tests
passed. An isolated browser preview verified Vault-to-Chat and Back with one
tab. Production acceptance was reported by Warren after the full-restart review.

## Release trail

| Commit | Change |
| --- | --- |
| `dbfaea8` | Phase 1 production baseline, with Vault index evidence off the HTTP request path. |
| `ee5af8f` | Phase 2 read-only operational state projection. |
| `41261f7` | Correct cached MCP access for Home health and article chats. |
| `5d66a36` | Keep internal navigation in the current tab. |

## Deferred work

- Vault progress and completion presentation, including measured stage progress
  and timing across pause, resume and recovery, remains for Phase 3.
- Companion synchronization and arbitration remain for Phase 4. Preserve
  existing avatar assets, protocol and runtime ownership until that work is approved.
- Embedding optimisation remains unimplemented. The [timing investigation](vault-embedding-timing-2026-12-18.md)
  measured full-Vault chunk enumeration and index read/serialization overhead.
  Per-request Nomic timing remains unknown. Consider separate stage measurements
  before proposing changes to the atomic publication pipeline.

Resume from this checkpoint after checking current Git and runtime state.
Obtain approval before starting Phase 3. The [architecture audit](application-shell-operational-awareness-audit.md)
and [Phase 2 contract](application-shell-phase-2.md) retain the detailed boundaries.
