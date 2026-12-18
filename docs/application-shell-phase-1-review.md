# Phase 1 application shell

The shared shell lives in `control-plane/page-shell.js` and `page-shell.css`.
Desktop navigation and runtime indicators share a compact row when space permits.
The progressive workspace runtime retains the shell, visited workspace DOM and
last successful configuration data in the current tab. Refreshes remain
asynchronous and stale status is identified. Browser history and direct URLs
remain supported.

Tools, Setup, Workshop, Create, Model Lab and About participate in progressive
navigation. Home, Chat, Vault, System and specialist pages retain document
navigation to preserve their existing session, stream and job lifecycles.
Filing Assistant opens focused Setup with a return to Tools. Vault retains its
link to Chat. This phase changes no inference or backend job policy.

## Runtime and acceptance

The Windows Rust Host starts `control-plane/server.py` from the project root.
The server serves the frontend assets from this tree with `no-store` headers.
Restart Ariadne from its Windows tray and open https://ariadne.dia.net.au/ for
visual acceptance. Check desktop header sizing, navigation and Back/Forward,
Setup refresh and unsaved edits, Filing Assistant return, and Vault to Chat.

The previously measured health endpoint took 13.9 seconds in one loopback
sample. Setup renders saved data while health refreshes separately. Earlier
fixture navigation timings are not production performance measurements.
Visual acceptance and live transition timings remain to be confirmed after
restart. Roll back by reverting the Phase 1 commit and restarting from the tray.
