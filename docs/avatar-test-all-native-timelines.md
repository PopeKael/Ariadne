# Test All States playback

Test All States walks the canonical state list and each configured WebM slot in order. The host plays each clip once, acknowledges successfully presented frames, and reports completion after the final frame's duration. The media timestamps determine the duration. Normal runtime transitions and random variant cycling remain unchanged.

The browser waits for the host's completion result before requesting the next variant. Stop cancels the active test and returns the avatar to Idle. Missing or failed animations produce a test failure and the test returns to Idle.

The native integration test `avatar_test_all_native_timelines` exercises every configured clip at its full duration with a simulated renderer acknowledgement. Run it with `cargo test --release --locked --offline --manifest-path control-plane/host/Cargo.toml --target-dir .host-build-msvc/presence-readiness avatar_test_all_native_timelines -- --ignored --nocapture`. It requires FFmpeg with VP9 support. The mixed-duration unit test also covers 5, 15 and 10 seconds.

PNG flash removal passed live acceptance. The native test uses simulated presentation acknowledgements and does not verify the Windows desktop window or browser interaction. The release host was rebuilt and installed. Restart the core and reload the configuration page to use the new test controls.
