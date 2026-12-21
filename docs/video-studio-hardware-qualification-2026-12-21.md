# Video Studio hardware qualification

Started 2026-12-21T07:03:36.772232+00:00. Finished 2026-12-21T08:54:00.832309+00:00.

RX 7800 XT, DEV Wan 2.2 A14B Q4_K_M / LightX2V. Hardware verified means the
specific generated configuration completed, its output matched the requested
dimensions, frames and FPS, and FFmpeg decoded it. It does not establish
visual acceptance or compatibility at other frame counts.

Dedicated and shared peaks are sampled system-wide WDDM adapter totals in GiB.
Times include the request, generation, output processing and decode verification.
A cancellation has no output. Its verification covers stop, release and restart.

| Case | Generation | Output | Frames / fps | Status | Dedicated | Shared | Seconds | Notes |
|---|---|---|---|---|---:|---:|---:|---|
| portrait-rough | 288×512 | 288×512 | 5 / 8 | Hardware verified | 14.65 | 0.78 | 287.11 | start |
| portrait-balanced | 384×640 | 384×640 | 5 / 8 | Hardware verified | 14.41 | 0.76 | 422.17 | start |
| portrait-endpoints | 384×640 | 360×640 | 9 / 8 | Hardware verified | 14.42 | 0.77 | 704.47 | start_end |
| portrait-loop-short | 384×640 | 720×1280 | 9 / 8 | Hardware verified | 14.42 | 0.76 | 343.08 | loop |
| portrait-loop-41 | 384×640 | 720×1280 | 41 / 8 | Hardware verified | 15.19 | 0.76 | 672.53 | loop |
| cancel-recovery | 384×640 | none | 41 / 8 | Hardware verified | 14.66 | 0.76 | 30.38 | start; cancelled, restart verified |
| recovery-render | 384×640 | 384×640 | 5 / 8 | Hardware verified | 14.94 | 0.78 | 264.09 | start |
| 16x9-rough | 512×288 | 512×288 | 5 / 8 | Hardware verified | 14.31 | 0.76 | 270.31 | start |
| 1x1-rough | 384×384 | 384×384 | 5 / 8 | Hardware verified | 14.11 | 0.76 | 272.2 | start |
| 3x4-rough | 384×512 | 384×512 | 5 / 8 | Hardware verified | 14.13 | 0.76 | 278.31 | start |
| 4x3-rough | 512×384 | 512×384 | 5 / 8 | Hardware verified | 14.13 | 0.76 | 286.19 | start |
| 2x3-rough | 384×576 | 384×576 | 5 / 8 | Hardware verified | 14.13 | 0.76 | 280.45 | start |
| 3x2-rough | 576×384 | 576×384 | 5 / 8 | Hardware verified | 14.14 | 0.76 | 292.3 | start |
| 16x9-balanced | 640×384 | 640×384 | 5 / 8 | Hardware verified | 14.42 | 0.76 | 298.72 | start |
| 1x1-balanced | 512×512 | 512×512 | 5 / 8 | Hardware verified | 14.42 | 0.77 | 292.28 | start |
| 3x4-balanced | 480×640 | 480×640 | 5 / 8 | Hardware verified | 14.43 | 0.76 | 302.19 | start |
| 4x3-balanced | 640×480 | 640×480 | 5 / 8 | Hardware verified | 14.43 | 0.76 | 298.77 | start |
| 16x9-quality | 768×432 | 768×432 | 5 / 8 | Hardware verified | 14.41 | 0.76 | 318.76 | start |
| 9x16-extra-2 | 432×768 | 432×768 | 5 / 8 | Hardware verified | 14.45 | 0.77 | 309.44 | start |
| portrait-quality | 448×800 | 448×800 | 5 / 8 | Failed | 14.42 | 0.76 | 187.27 | Cancelled at the time limit before output. |
| 2x3-balanced | 512×768 | 512×768 | 5 / 8 | Not tested | — | — | — | start; not reached before qualification stopped |
| 3x2-balanced | 768×512 | 768×512 | 5 / 8 | Not tested | — | — | — | start; not reached before qualification stopped |
| 1x1-quality | 640×640 | 640×640 | 5 / 8 | Not tested | — | — | — | start; not reached before qualification stopped |
| 3x4-quality | 576×768 | 576×768 | 5 / 8 | Not tested | — | — | — | start; not reached before qualification stopped |
| 4x3-quality | 768×576 | 768×576 | 5 / 8 | Not tested | — | — | — | start; not reached before qualification stopped |
| 16x9-extra-3 | 1024×576 | 1024×576 | 5 / 8 | Not tested | — | — | — | start; not reached before qualification stopped |
| 1x1-extra-3 | 768×768 | 768×768 | 5 / 8 | Not tested | — | — | — | start; not reached before qualification stopped |
| 9x16-extra-4 | 576×1024 | 576×1024 | 5 / 8 | Not tested | — | — | — | start; not reached before qualification stopped |
| 2x3-quality | 640×960 | 640×960 | 5 / 8 | Not tested | — | — | — | start; not reached before qualification stopped |
| 3x2-quality | 960×640 | 960×640 | 5 / 8 | Not tested | — | — | — | start; not reached before qualification stopped |

## Lifecycle and limitations

- Host process stopped: True.
- GPU lease released: True.
- Final batch ended by stopping the managed process after the deadline.
  The first five renders used explicit model unloading and Host verification.
  The final lease release was verified after process termination.
- Retained models between cases in final batch: True.
- Stop reason: Qualification deadline reached. The 448 × 800 attempt was
  cancelled before output, so its hardware compatibility remains unverified.
- Cleanup error: none.
- The initial restart raced with listener teardown. The resumed run verified recovery.
- Runtime samples and generated files remain in the ignored qualification directory.
- No RUN deployment or GPU testing of unlisted configurations was performed.

## Representative clip

The requested clip is in
`control-plane/runtime/video-qualification/20261221T070336Z/Ariadne-Balanced-9x16-Loop-41f-8fps.mp4`.
It contains 41 frames at 8 fps, exported at 720 × 1280 from 384 × 640 generation.
The original render and a contact sheet remain beside it.

The contact sheet retains the green background and character appearance.
A 180 × 320 RGB comparison measured mean absolute frame difference of 1.79
between adjacent frames and 6.68 across the last-to-first seam, on a 0–255 scale.
The loop therefore still needs visual seam review.
