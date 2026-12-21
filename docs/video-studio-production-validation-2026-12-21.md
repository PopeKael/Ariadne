# Video Studio production validation

## Cause and activation

RUN · HERA served current static files while the resident Python core still
exposed the older media catalogue. The previous UI also made native controls
optional, allowing Production requests to fall through to the legacy 81-frame
minimum. The new Video Studio contract sends the Wan tier, output mode and
timing mode explicitly. The server calculates duration-based frames using the
selected playback FPS and the Wan 4n+1 grid. Legacy requests retain their
existing validation.

The idle core was gracefully shut down through its existing shutdown endpoint
and restarted by the resident Host supervisor. The new core advertised
video_controls_version 2. No Host binary or model files were changed.
Refresh an already-open Video Studio tab to load the updated interface.

## Browser acceptance

The production browser submitted the existing chroma-key artwork using
9:16, Balanced, scaled 720 short edge, 5 seconds, 8 fps, Loop and seed 42.
The preview showed 384 × 640 generation, 720 × 1280 output and 41 frames.
The job completed in 982.6 seconds. FFprobe independently confirmed H.264,
720 × 1280, 41 frames, 8 fps and 5.125 seconds.
The managed Video process stopped automatically and the Host GPU lease was
released. The runtime reported owner NONE and transition IDLE.

The output is at
`D:/Downloads/Videos/ariadne-Ariadne-Loading-Model-on-cromakey-20261221T092902467181Z-30a031b8.mp4`.
Visual quality and seam smoothness still require human review.

## Using Video Studio

1. Open [Video Studio](https://ariadne.dia.net.au/video) and choose the source
   image and motion prompt.
2. Select 9:16, Balanced and Scaled · 720 short edge.
3. Set Duration to 5 seconds, Playback FPS to 8 and conditioning to Loop.
   The preview reports 41 generated frames and 5.125 seconds.
4. Choose Start process, wait for READY, then choose Generate video.
   The new timing workflow stops the managed process and releases its lease
   after the job. The saved clip remains available in Preview and Download.

Start and End Frames requires a separate end image. Advanced frame override
allows an explicit count. Requests exceeding 81 frames are rejected. Native
export and cropped-native export remain available. Hardware evidence applies
to the particular tested settings; other combinations are marked experimental.
Loop conditioning does not guarantee a seamless motion transition. The LTX
Quick Preview workflow remains available under Alternative workflow when installed.

## Tests

- Video Python tests: 18 passed.
- Focused media and renderer Python tests: 33 passed.
- Media workspace and Video Studio JavaScript tests: 4 passed.
- Full Python discovery: 947 tests, 9 failures and 20 errors. Unrelated
  failures included stale Vault paths, missing test mocks, configuration
  expectations and sandbox access to Windows credentials or Host IPC. Two
  representative failures also reproduced with the unchanged baseline server.
