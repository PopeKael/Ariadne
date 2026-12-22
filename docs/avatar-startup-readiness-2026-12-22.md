# Desktop startup readiness

The resident host shows a startup bubble when the Core readiness endpoint responds. It displays RUN · WEB READY and HERA SIGNALS · CHECKING, then updates the signal line to WAITING or READY. READY requires both the Signal service and semantic matching to report healthy. The monitor checks every five seconds and leaves active avatar work and dialogue alone.

The previous Home header indicators remain available in the browser. The desktop bubble is a startup cue and normal activity can replace it. No Docker status is queried.

Rust tests passed with 55 passed and 4 ignored. The release build is staged at `.host-build-msvc/presence-readiness/release/ariadne-host.exe`. The normal executable was locked by the running host during replacement. Once the host exits, copy the staged executable to `control-plane/host/target-msvc/release/ariadne-host.exe` before starting again. The previous executable is backed up beside the staged build as `previous-ariadne-host.exe`. Desktop visual verification remains outstanding.
