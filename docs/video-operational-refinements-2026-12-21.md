# Video Studio operational refinements

## Companion status

Video job progress now drives the existing Host state and status channel.
ComfyUI node events identify the high- and low-noise sampling stages and include
step counts when available. The companion also receives actual saving,
scaling and resource-release events. Updates are coalesced and sampling
updates are limited to roughly one per second, with the final step retained.
Idle navigation events preserve the current video status while the job runs.
Terminal states replace the activity text and the Host returns to idle through
its existing presentation timing. The existing bubble already measures and
draws wrapped text. No animation playback or artwork changes were made.

## Downloads

Image and Video Studio download links request an attachment response. The
server supplies the stored basename through Content-Disposition using the
shared media naming helper. Preview URLs remain inline and support video
seeking. Project images use the same attachment behaviour. Existing files and
their matching JSON sidecars remain unchanged. A browser may still append a
suffix if the same name already exists in its download folder.

## Verification and activation

The RUN browser downloaded an existing video and an existing image with their
stored filenames. Copy Output Path reported success. A recorded video job's
32 events were replayed through the status bridge with Host delivery mocked.
Focused Python tests passed (49) and JavaScript tests passed (4).

The idle Python core was restarted under the resident Host to activate the
server changes. Refresh existing browser tabs for the updated download links.
No new GPU render was initiated. Live companion stage transitions and visual
wrapping still need observation during the next real render. The browser's
diagnostic log and the companion use the same progress source.
