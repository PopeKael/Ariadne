# Media formats and Quick Preview

Image and Video Studio share the ratio catalogue in `control-plane/media_formats.py`. Both installed image model families use the SDXL latent grid. Video presets use dimensions aligned to the Wan and LTX 32-pixel grids. The catalogue supplies native and output dimensions, and the server validates selections independently of the browser.

Production retains the accepted Wan 16:9 path of 640 × 384 generation, a 640 × 360 centre crop and 1280 × 720 Lanczos upscale. Other production ratios use matching native dimensions and matching output ratios. Draft outputs remain native. No new production ratio has been GPU-tested.

Quick Preview uses the LTX Video 2B v0.9.5 comparison graph, native 24 fps and a minimum of nine frames. It defaults to the smaller available resolution. It skips upscaling and frame-rate conversion. The mode is disabled when the checkpoint or text encoder is missing. The default model paths are under `control-plane/runtime/video-lab/comparison-models`; the Host video model-path configuration includes them. Custom Host model-path configurations must also include those files.

Both modes use the existing Host-owned process, exclusive GPU lease, commit watchdog, model release and reserve verification. Progress and stage timing use the existing job archive. The nine-frame preview has not been rendered during this checkpoint.

Validation covered catalogue ratios and alignment, graph construction, LTX file availability, existing mocked regressions and JavaScript syntax. No engine was started. Activation requires restarting the core through the normal Host procedure. No model files were downloaded or changed.
