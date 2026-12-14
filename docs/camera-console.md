# Camera Console

## Architecture and accepted baseline

The Tools registry exposes **Camera Console** as an on-demand capability. The
presentation lives in `control-plane/camera-console.html` and
`control-plane/camera-console.js`; the reusable device transport is in
`camera_capability.py`, with ONVIF SOAP calls isolated in `camera_onvif.py`.
Rust Host registers the active camera capability through its existing
`ariadne-runtime` IPC and maintains the owner/heartbeat record. The camera
capability does not request an inference or GPU lease.

On Connect, the masked device credential is sent to Ariadne over the same-origin
request. By default it is used in memory for RTSP and, while the session remains
active, ONVIF and optional audio access. It is not written to configuration,
browser storage, logs or files. FFmpeg stderr is discarded. A random session
token is issued only after successful streaming and Host registration, then set
as a browser-managed `HttpOnly`, `Secure`, `SameSite=Strict` cookie scoped to
`/api/camera`. Protected frame, snapshot, audio and control routes require that
cookie and the trusted Ariadne origin. Heartbeats refresh its 60-second expiry;
disconnect clears it. The token is never exposed to page JavaScript or placed in
a URL.

After connecting, Warren can explicitly choose **Remember on this PC**. The
backend then copies the active session password into the existing Windows
Credential Manager integration under a camera-specific target, preserving its
exact characters. It never sends the saved value back to the browser. On later
visits, the page shows only whether a value is saved; the user must still click
Connect, and a typed password takes precedence. **Forget saved password**
deletes that Credential Manager entry. The credential is stored for the Windows
account running Ariadne and remains local to that computer; it is not committed
to Git. Windows documents `CRED_PERSIST_LOCAL_MACHINE` as persisting across
logon sessions on the same computer for that user ([Microsoft Credential
structure](https://learn.microsoft.com/windows/win32/api/wincred/ns-wincred-credentiala)).

The original `/stream1` video path remains FFmpeg-to-MJPEG at 1280 pixels wide
and up to 8 frames per second. Frames are not recorded or ingested. The
disconnected state uses an inline SVG sigil; explicit hidden-state CSS prevents
the empty image element from displaying a broken-image glyph.

The device password remains a native masked input with a device-specific ID,
but has no `name` and is not inside an HTML login form. It disables autocomplete
and carries LastPass, 1Password and Bitwarden exclusion hints. The Connect
button and Enter key submit the exact input value without browser form
serialization. These extension hints are not an enforcement boundary. In
Opera with LastPass enabled, its red in-field icon remained visible on focus;
no suggestion dropdown or autofilled value appeared. The page cannot prevent an
extension from inspecting or decorating password inputs, so reliable exclusion
remains an extension limitation.

## Phase 2B controls

- **Pan/tilt:** after connection, the capability probe queries ONVIF media
  profiles and PTZ nodes using HTTP Digest authentication. Direction controls
  are enabled only when the camera advertises continuous pan/tilt. A movement
  request expires at the camera after 0.8 seconds and is refreshed every 350 ms
  while held. Pointer release sends ONVIF Stop. Session teardown also sends
  Stop; if the browser or network disappears, the short camera-side timeout
  bounds continued movement. No tracking or autonomous movement is present.
- **Home:** Go Home and Set Home Here appear enabled only if the PTZ node reports
  home support. Set Home Here changes the camera's saved home position only on
  Warren's explicit click.
- **Snapshot:** the callable `camera_capability.capture_snapshot()` returns the
  current JPEG frame from the active video source. The page previews it and
  offers a separate Save image link. Ariadne does not write or archive it.
- **Listening:** disabled by default and started only by the Listen button.
  FFprobe inspects audio stream metadata on demand; when a track is present, a
  second FFmpeg process converts it to mono MP3 for browser Media Source
  Extensions playback. The source codec is shown in the UI. Volume and mute are
  available; stopping listening or ending the camera session terminates its
  media process. The audio element is muted before activation, the browser buffer
  is trimmed, and queued data is bounded.
- **Full screen:** expands the video viewport using the browser fullscreen API.
- **Push to talk:** remains unavailable. ONVIF Profile S does not provide a
  two-way-audio backchannel. go2rtc documents a separate proprietary Tapo source
  that requires the Tapo account password, which is different from the local
  camera-account password. That credential is not part of this workflow, so no
  speaker path or microphone access was added.

The C220's ONVIF port 2020 and RTSP port 554 were reachable from this workstation.
An unauthenticated ONVIF `GetCapabilities` request returned service addresses;
an unauthenticated `GetProfiles` request was challenged with HTTP 401. No PTZ
movement, home-position change or audio playback was performed during code
validation. Device-reported availability and behavior still need Warren's live
acceptance through the updated console.

References: [TP-Link RTSP/ONVIF guide](https://www.tp-link.com/us/support/faq/2680/),
[TP-Link ONVIF FAQ](https://www.tp-link.com/us/support/faq/4465/), and
[go2rtc Tapo source](https://go2rtc.org/internal/tapo/).

## Resource lifecycle and security

- Rust Host tracks one active camera session. Python owns its FFmpeg video/audio
  processes and temporary ONVIF HTTP connections. The Python core and its child
  processes inherit the Host's Windows kill-on-close job. Normal disconnect,
  page leave, process exit and heartbeat expiry stop session-owned resources and
  release the Host record. Reopening first stops the previous session.
- Video-feed, snapshot, audio and PTZ calls require the active random session
  token, plus same-origin checks. Camera credentials are still required to start
  every new session, either typed into the masked field or retrieved server-side
  from Credential Manager after the user clicks Connect. A direct no-cookie GET
  to the configured public address returned nginx HTTP 403 on 14 December 2026.
  The NAS reverse-proxy configuration could not be inspected in that session,
  so the precise public allowlist policy remains unconfirmed. The configured
  default backend bind is loopback; LAN exposure depends on the actual proxy and
  local network boundary.
- Privacy Mode is camera-owned. Ariadne does not change it. If it blocks video,
  Ariadne reports that the feed is unavailable.
- The microphone is never opened. No recording, transcription, cloud AI, model
  inference or Vault access occurs in these camera routes.
- FFmpeg and FFprobe must be available on the Ariadne process PATH. Listening
  also needs the `libmp3lame` FFmpeg encoder and a browser supporting MSE
  `audio/mpeg`.
- The RTSP URL still contains the local camera password in the FFmpeg process
  command line, so a local process inspector can see it while the process runs.
  Ariadne now clears Python's retained `Popen.args` metadata immediately and
  does not persist or log the URL; that cannot hide the OS command line. Moving
  authentication out of process arguments needs a tested native client or
  credential-aware local proxy and remains unresolved.
- ONVIF and RTSP are unauthenticated at the network-transport layer even though
  the camera challenges for the media/control requests. Keep the camera and
  Ariadne on a trusted private network; do not publish its ports to the Internet.

## Existing model lifecycle finding

Opening the camera route does not itself start inference or load a model. The
existing control-plane startup path unconditionally schedules the configured
Home model preload after the HTTP server starts. A fresh Ariadne startup can
therefore load and retain that model even when Camera Console is the first page.
This is existing application policy and remains outside this camera-controls
change.

## Validation and outstanding device checks

Focused Python tests cover session registration/release, token invalidation,
repeated open/close cleanup, snapshot capture, ONVIF request construction and
movement timeout, audio probing/transcoding cleanup, and UI safety attributes.
An ephemeral loopback HTTP test confirms that camera status, frame, snapshot,
audio, capability and control routes reject requests without the session cookie;
a valid session cookie can fetch a snapshot and Disconnect clears it. JavaScript
syntax and Git whitespace checks are also run. These checks do not replace
hardware tests.

On 14 December 2026, the regression suite completed 29 Python tests successfully.
Python compilation, JavaScript syntax, and `git diff --check` passed. Opera with
LastPass enabled showed its in-field icon but no suggestion dropdown or autofill
when the revised device field was focused. Warren confirmed a live video feed in
Opera after the full Windows restart on 14 December 2026. The page reported
video connected, audio off and no recording; the optional ONVIF `GetProfiles`
probe showed HTTP 401. That optional failure does not prevent streaming.

Warren has since confirmed that manual password entry, **Remember on this PC**,
reopening with **Connect (saved)**, saved-password reconnect and Forget are
working in his live environment. The optional ONVIF profile probe still returns
HTTP 401; that does not affect video. Layout changes below do not alter the
credential or session code.

### Outstanding live device acceptance

The live console continues to report `ONVIF GetProfiles failed (HTTP 401)`.
Video playback is confirmed independently and remains available; the ONVIF
authorization issue is unresolved. Position/home controls must remain disabled
unless a later authenticated capability check advertises them. Do not treat the
401 as a video-stream failure or change camera configuration to clear it.

Separate physical-device acceptance is still outstanding for directional
movement and release stop, home behavior, snapshot preview/save, supported audio
codec and playback/mute, camera-unavailable handling, and Privacy Mode behavior.
Audio listening remains off until explicitly enabled; Push to Talk remains
intentionally unavailable. Repeated session cleanup has automated coverage and
basic live connect/disconnect validation, but deployed process/resource counts
after repeated browser close/reopen cycles have not been measured on the device.
The live Forget action was not exercised during layout validation to preserve
the saved credential; its endpoint is covered by a test with deletion mocked.

Warren accepted the layout following live inspection. The accepted changes are
ready for GitHub synchronization.

## 14 December 2026 regression diagnosis

The post-restart Host/Core telemetry showed the Core process started at 07:56
Bangkok. The checked-out `server.py` and `camera-console.js` were subsequently
modified at 08:16. The front end reads static assets from disk on each request,
while Python request handlers stay loaded in the running process. That allowed
the browser to receive newer console JavaScript while the Core still used its
pre-edit request handler. The correct recovery is a Core restart through the
resident Rust Host, which loads the current Python source without replacing the
Host or invoking the full shutdown path.

The release Host executable predates this restart but was built after camera
session support was added; its embedded strings include the camera-session
registration response and validation messages. Host logs show successful v1
residency IPC and no camera registration request in the retained log window.
That means the retained logs do not contain the failed request/response, so no
specific rejection from the Host can be claimed from this evidence alone. A
full Windows restart later that day started a new Host from the canonical
release path and a new Core after the edited Python modules. Startup and v1 Host
IPC readiness succeeded. Warren subsequently confirmed a successful live feed,
resolving the earlier pending playback check.

## 14 December 2026 layout refinement

The original two-column grid did not fully constrain the display item's
intrinsic width and stretched the 16:9 viewport to the full height of the taller
controls column. In Warren's desktop screenshot the display edge encroached on
the right control panel; the disconnected artwork shared that oversized frame.
The corrected layout gives the display and controls named grid areas, bounds
both columns and their children with `min-width: 0` and `max-width: 100%`, and
keeps the viewport aligned to the top at its own aspect ratio. The image and
placeholder occupy the same clipped display cell. At 1050 CSS pixels and below,
the display sits above the controls; the control groups then use two columns,
collapsing to one column on narrow phones.

Connection entry and its two actions now have separate rows. Connection,
position, snapshot and audio controls each have distinct grouped panels. Status
text wraps within its group instead of stretching other columns. The masked
credential field, JavaScript selectors, camera transport and backend were not
changed for this layout refinement.

Internal-browser validation used an 1800 x 1000 desktop viewport, 775 x 855
narrow viewport and 390 x 844 phone-width viewport. Desktop measurements showed
the display at 1078 x 606 and the 320-pixel controls column starting 16 pixels
after it; no overlap or horizontal overflow was present. The disconnected
placeholder remained clipped within the display. At phone width the 321 x 210
display reflowed above the controls without overlap or horizontal overflow.
Using the already-saved credential, the internal page connected and reported a
visible 1280 x 720 feed; Disconnect returned to the placeholder, removed the
feed URL and disabled session controls. Audio remained off. The live Forget
button was not used because it would remove Warren's actual saved credential;
the route is covered by a mocked test that does not delete it. These checks used
the internal browser, not Opera's desktop window.
