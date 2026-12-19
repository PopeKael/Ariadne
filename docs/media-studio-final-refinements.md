# Media Studio final refinements

## Baseline and scope

The independently accepted five-second video job `b317981998a6431c8c35d512423b56ea` completed in 1,878.4 seconds. Playback, saving and GPU release were confirmed by Warren. Its record contained no live sampling events. The model, workflow, GPU admission and generation limits remain unchanged. Smaller draft sizes still accept five seconds.

## Progress and avatar

The bundled Host-selected Python lacks the optional `websockets` package. ComfyUI progress now uses a standard-library loopback WebSocket reader. It receives execution and sampling events, ignores preview images and reports connection failures explicitly. History remains the completion authority. Stage durations reflect observed event boundaries and remain in the existing job archive. Historical missing events cannot be reconstructed.

Media lifecycle notifications send state and text together. Idle clears the bubble after work completes. The Host measures wrapped text before drawing the bubble. Background work continues to report its actual state.

A synthetic benchmark of 100,000 progress JSON events on this workstation measured 0.163 seconds for JSON parsing and 0.200 seconds with event mapping, or approximately 0.37 microseconds of additional mapping per event. This measures CPU event mapping only. GPU overhead and live ComfyUI performance were not measured in another render.

## Names and provenance

New outputs receive a safe descriptive name, UTC creation timestamp and random suffix. Video inherits an embedded PNG title when available, then the source filename. Creator and project labels can be saved from either Studio. PNG international text and MP4 metadata carry the title, author, creation time and provenance. JSON sidecars remain available. Existing files are untouched. A selected image project retains the existing candidate workflow.

## Validation and activation

The Python regression suite, Image UI tests and Rust Host tests passed. A loopback mock verified WebSocket handshake and progress delivery. A short CPU-generated clip verified MP4 metadata with FFprobe. The Host release build was created under `.host-build-msvc/release`; the running Host was not replaced or restarted. Activation requires the normal Host release installation and restart procedure in `control-plane/docs/RESIDENT-HOST.md`. Verify the avatar visually and observe a controlled Studio job during independent acceptance. No GPU generation was initiated for these refinements.

Revert the refinement commit and restore the previous Host release if activation fails. Preserve all media and job archives.
