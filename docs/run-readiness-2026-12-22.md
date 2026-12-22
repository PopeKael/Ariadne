# RUN readiness

Home shows RUN · WEB READY when the page receives a backend health response. The badge opens System details. HERA SIGNALS · READY requires both Signal service health and semantic matching to report healthy. While either is unready, the badge shows WAITING. Individual indicators retain their diagnostic details.

Shutdown restores the RUN selection silently. Runtime deployment and shutdown messages no longer mention Docker. Manual deployment tooling remains available separately.

The observed startup delay could not be timed from container logs because the configured SSH key was denied in the investigation session. The live health endpoint subsequently reported healthy. No service was restarted for this change.

Focused deployment and shutdown tests passed, and the Home JavaScript syntax check passed. Visual acceptance and activation in the running host remain to be verified. Revert the associated commit to restore the previous presentation.
