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

## Navigation priority and companion readiness

Global links supersede pending workspace preparation. Navigation cancellation
only aborts the pending page fetch. Active cleanup jobs and benchmark streams
remain owned by their existing sessions while a workspace is parked. Closing
the document leaves active cleanup sessions for server-side expiry after the
job finishes. Unsaved edits and in-flight writes retain their existing guards.

The Host previously announced Offline on the first unsuccessful startup check.
It now reports startup progress for up to 30 seconds and requires 30 seconds of
continuous readiness failure before reporting a previously ready core offline.
Actual process exit and launch failures remain immediate.

The Windows tray's Restart action restarts the Python core only. To load an
updated Rust Host, use Exit Ariadne from the tray, then start Ariadne through
the usual Windows launcher. The release executable is built with
`cargo build --release --locked --manifest-path control-plane/host/Cargo.toml --target-dir control-plane/host/target-msvc`.
If the running
executable is locked, build in a separate target directory and replace the
release executable after preserving the previous binary. The previous local
binary was retained as `ariadne-host.before-phase1-navigation.exe` in the
release directory. Host binaries are local build artifacts.
