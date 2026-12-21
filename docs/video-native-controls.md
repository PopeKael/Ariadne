# Video Studio native controls

The default Production and Draft workflows retain their existing presets and
duration-based timing. Enable **Choose Wan quality tier and output** to select
Rough Draft, Balanced or Quality, generated frames, playback FPS and output sizing
independently. Quick Preview continues to use its LTX controls.

Each aspect ratio has all three named tiers. Additional fixed native sizes
remain available where previously offered. The server resolves the selected
tier against the catalogue and rejects unknown tiers.

Custom output modes are native dimensions, an exact-aspect centre crop, and a
centre crop scaled to a 720-pixel short edge. Native export can retain a
non-exact aspect ratio, such as 384 × 640. The preview shows the dimensions
that will be generated and saved. Scaling uses the existing FFmpeg Lanczos
path and can also reduce dimensions.

Custom Wan generation accepts 16-pixel spatial alignment and 4n+1 frames up
to 81. Playback FPS sets the encoded rate directly, so 41 frames at 8 fps
play for 5.125 seconds. Legacy duration-based requests retain their 16 fps
generation and duration-preserving conversion.

The catalogue identifies the existing landscape production preset and the
576 × 384, 49-frame RX 7800 XT lab result. Other sizes are marked experimental.
Lab evidence applies to the measured configuration only. Higher resolutions
and longer clips may exceed available memory. Existing Host admission and
resource-release checks still apply.

## Frame conditioning

Wan offers Start Frame Only by default, Start and End Frames with a separate
image, and Loop, which connects the same source image to both endpoints.
Endpoint conditioning requires at least five frames. Each input is resized
and centre-cropped by ComfyUI to the generation dimensions.

Start and end conditioning uses the installed `WanFirstLastFrameToVideo`
node. The [ComfyUI 14B example](https://github.com/Comfy-Org/workflow_templates/blob/main/templates/video_wan2_2_14B_flf2v.json)
uses the Wan 2.2 I2V model family. Ariadne's GGUF and LightX2V four-step
combination has graph-level coverage only for these new modes. GPU execution,
identity fidelity and seam quality remain unverified. Matching endpoint
conditioning does not guarantee identical decoded frames or continuous motion.
Quick Preview uses LTX and does not expose Wan endpoint conditioning.

## Verification

From `control-plane`, run

```powershell
python -m unittest test_video_native_controls test_media_formats test_native_video test_media_acceptance
node test_video_ui.cjs
```

The tests use mocked ComfyUI requests and a synthetic CPU FFmpeg clip when
FFmpeg is available. They do not load a model or require a GPU.

These changes are development code. Production activation and hardware
acceptance require separate approval. Revert the change commit to restore
the previous controls.
