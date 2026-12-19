# Media production acceptance corrections

## Recovered evidence

The live Video job endpoint returned job `499670f892a8465da5ffc2ffb54b806b`, completed in 1,178.3 seconds. FFprobe independently reported H.264, 576 × 384, 49 frames, 30 fps, 1.633333 seconds and no audio. Its provenance confirms Wan 2.2 I2V A14B and seed 42. The native log ended with 19:35 of engine execution, approximately 3.3 seconds less than the job total. The log shows two sampling passes of approximately 318 and 35 seconds, including model initialization. The first pass spent about 171 seconds at its initial model initialization. These are rounded progress-bar observations. Separate loading, decoding, encoding and saving timestamps were not recorded. The remaining roughly 822 seconds cannot be assigned reliably to individual stages.

The Video startup trace reached workspace ready in 31.812 seconds before that job. The latest Image startup trace reached health in 15.891 seconds. The Image status endpoint returned no retained job after the core restart. The older Image engine log ends with a 129.91-second prompt and 24 sampling steps, but no reliable link to Warren's latest image could be established. Its request-to-completion and individual stage timings remain unavailable. No generation was repeated to recover them.

## Output and feasibility

The former 640-pixel cap was application validation. The Wan graph additionally requires dimensions divisible by 32 and frame counts of 4n+1. Native 1280 × 720 fails that height alignment. The production option generates 640 × 384 at 16 fps, crops to 640 × 360 and explicitly scales to 1280 × 720 using FFmpeg Lanczos. Five seconds requires 81 native frames. Playback FPS conversion preserves time by duplicating or dropping frames. It does not interpolate motion. Soundtrack attachment muxes existing audio and pads short tracks. The selected workflow has no audio-driven animation or lip-sync.

Existing RX 7800 XT tests demonstrated 576 × 384 and 49 frames with up to 14.59 GiB sampled dedicated usage. The new 640 × 384, 81-frame generation has about 1.84 times the spatial-temporal pixel count. Memory consumption is not necessarily linear. Native 720p and the longer production generation remain unverified on this card. The upscale itself runs on the CPU. No further expensive GPU renders were performed. Production acceptance requires an independent controlled run and visual inspection. Preserve the Host admission, reserve checks, commit watchdog and existing timeouts.

## Monitoring and recovery

ComfyUI WebSocket events supply stages and sampling counters. History polling determines completion. Stage durations reflect observed event boundaries and can include uninstrumented time. The elapsed clock uses the original request time. Sampling estimates appear only after observed step changes. Completed jobs and their event records are saved under the ignored `control-plane/runtime/media-jobs` directory and can be reviewed in Previous jobs. Existing jobs cannot be retroactively reconstructed. The process lease remains owned until the workspace is stopped. A cancellation interrupts the exclusively admitted Video engine and requests a Host-managed stop.

Run `python -m unittest test_media_acceptance test_image_jobs test_image_generation test_native_video test_video_startup_trace test_image_startup_trace test_vault_job_monitor` from `control-plane`, and `node control-plane/test_image_ui.cjs` from the repository root. FFmpeg and FFprobe must be on PATH for production output. On acceptance, inspect the actual file and motion, test reconnect and cancellation, verify GPU ownership after stopping, and confirm Image generation still works.

Rollback by reverting the correction commit and restarting Ariadne normally. Preserve saved outputs, sidecars and job archives.
