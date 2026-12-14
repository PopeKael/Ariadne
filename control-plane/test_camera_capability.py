from __future__ import annotations

import io
import http.client
from pathlib import Path
import threading
import unittest
import time
from http.server import ThreadingHTTPServer
from unittest.mock import patch

import camera_capability as camera
import camera_onvif as onvif
import credential_store
import ollama_runtime


class _FakeProcess:
    def __init__(self) -> None:
        self.stdout = io.BytesIO()
        self.stderr = io.BytesIO()
        self.returncode = None
        self.terminated = False

    def poll(self):
        return self.returncode

    def terminate(self):
        self.terminated = True
        self.returncode = 0

    def wait(self, timeout=None):
        return self.returncode


class _ReadyReaderThread:
    def __init__(self, target, args, name, daemon):
        pass

    def start(self):
        with camera._FRAME_CONDITION:
            camera._FRAME = b"\xff\xd8jpeg\xff\xd9"
            camera._FRAME_SEQUENCE += 1
            camera._FRAME_CONDITION.notify_all()


class CameraCapabilityTests(unittest.TestCase):
    def setUp(self):
        camera.stop()

    def tearDown(self):
        camera.stop()

    def test_start_registers_host_session_and_stop_releases_stream(self):
        process = _FakeProcess()

        with patch.object(camera.shutil, "which", return_value="ffmpeg.exe"), \
             patch.object(camera.subprocess, "Popen", return_value=process) as popen, \
             patch.object(camera.threading, "Thread", _ReadyReaderThread), \
             patch.object(camera, "host_camera_session", return_value={"ok": True}) as host_session:
            status = camera.start("fixture")
            self.assertEqual(status["state"], "connected")
            self.assertTrue(camera.authorize_browser_session(status["session_token"]))
            args = popen.call_args.args[0]
            self.assertIn("-an", args)
            self.assertIn("/stream1", args[7])
            self.assertEqual(host_session.call_args.args[0], "register_camera_session")
            camera.stop()

        self.assertTrue(process.terminated)
        self.assertEqual(process.args, [])
        self.assertFalse(camera.authorize_browser_session(status["session_token"]))
        self.assertEqual(camera._SESSION_PASSWORD, None)
        self.assertEqual(camera._FRAME, b"")
        self.assertEqual(host_session.call_args.args[0], "release_camera_session")
        self.assertNotIn("fixture", repr(status))

    def test_missing_ffmpeg_reports_an_error_without_starting_a_process(self):
        with patch.object(camera.shutil, "which", return_value=None), \
             patch.object(camera.subprocess, "Popen") as popen:
            with self.assertRaisesRegex(RuntimeError, "FFmpeg is not available"):
                camera.start("fixture")
        popen.assert_not_called()

    def test_stale_browser_heartbeat_stops_process_and_releases_host_session(self):
        process = _FakeProcess()
        camera._PROCESS = process
        camera._SESSION_ID = "a" * 32
        camera._LAST_HEARTBEAT = time.monotonic() - 60
        with patch.object(camera, "host_camera_session", return_value={"ok": True}) as host_session:
            self.assertTrue(camera.expire_stale_browser_session())
            self.assertEqual(host_session.call_args.args, ("release_camera_session", "a" * 32))
        self.assertTrue(process.terminated)
        self.assertEqual(camera.snapshot()["state"], "error")

    def test_host_rejection_is_reported_without_returning_the_password(self):
        process = _FakeProcess()
        with patch.object(camera.shutil, "which", return_value="ffmpeg.exe"), \
             patch.object(camera.subprocess, "Popen", return_value=process), \
             patch.object(camera.threading, "Thread", _ReadyReaderThread), \
             patch.object(camera, "host_camera_session", side_effect=RuntimeError("Unsupported runtime IPC request.")):
            with self.assertRaisesRegex(RuntimeError, "does not recognize camera-session registration") as caught:
                camera.start("fixture")
        self.assertNotIn("fixture", str(caught.exception))
        self.assertTrue(process.terminated)

    def test_ffmpeg_failure_diagnostics_separate_auth_connectivity_and_decode(self):
        self.assertIn("authentication failed", camera._ffmpeg_failure_message(b"method DESCRIBE failed: 401 Unauthorized").casefold())
        self.assertIn("connectivity failed", camera._ffmpeg_failure_message(b"Connection timed out").casefold())
        self.assertIn("media processing failed", camera._ffmpeg_failure_message(b"Invalid data found when processing input").casefold())
        self.assertIn("Privacy Mode", camera._ffmpeg_failure_message(b""))
        self.assertNotIn("secret", camera._ffmpeg_failure_message(b"401 Unauthorized rtsp://user:secret@camera/stream"))

    def test_host_registration_diagnostics_classify_host_ipc_failures(self):
        self.assertIn("local Host IPC access was denied", camera._host_registration_message(RuntimeError("Access is denied"), "fixture"))
        self.assertIn("does not recognize camera-session registration", camera._host_registration_message(RuntimeError("Unsupported runtime IPC request."), "fixture"))
        self.assertNotIn("fixture", camera._host_registration_message(RuntimeError("bad fixture credential"), "fixture"))

    def test_host_camera_ipc_uses_versioned_registration_and_reports_host_errors(self):
        with patch.object(ollama_runtime, "_request_host_model", return_value={"ok": True}) as request:
            self.assertTrue(ollama_runtime.host_camera_session("register_camera_session", "a" * 32)["ok"])
        kwargs = request.call_args.kwargs
        self.assertEqual(request.call_args.args[0], "register_camera_session")
        self.assertEqual(kwargs["session_id"], "a" * 32)
        self.assertEqual(kwargs["owner_pid"], __import__("os").getpid())
        with patch.object(ollama_runtime, "_request_host_model", side_effect=RuntimeError("Rust-host residency request failed; local inference is blocked: Unsupported runtime IPC request.")):
            with self.assertRaisesRegex(RuntimeError, "Rust Host camera-session IPC failed: Unsupported runtime IPC request"):
                ollama_runtime.host_camera_session("register_camera_session", "b" * 32)

    def test_remember_uses_the_active_password_without_trimming_or_returning_it(self):
        camera._STATE = "connected"
        camera._SESSION_PASSWORD = bytearray("  fixture\t ".encode("utf-8"))
        with patch.object(credential_store, "save_credential") as save:
            camera.remember_active_password()
        save.assert_called_once_with(
            camera.CAMERA_PASSWORD_REFERENCE, "  fixture\t ",
            strip_whitespace=False, username=camera.CAMERA_ACCOUNT,
        )

    def test_remembered_password_is_loaded_only_for_an_explicit_start(self):
        process = _FakeProcess()
        with patch.object(credential_store, "get_credential", return_value="saved-secret") as get, \
             patch.object(camera.shutil, "which", return_value="ffmpeg.exe"), \
             patch.object(camera.subprocess, "Popen", return_value=process), \
             patch.object(camera.threading, "Thread", _ReadyReaderThread), \
             patch.object(camera, "host_camera_session", return_value={"ok": True}):
            status = camera.start("", use_saved=True)
            get.assert_called_once_with(camera.CAMERA_PASSWORD_REFERENCE, allow_environment=False)
            self.assertEqual(status["state"], "connected")
            self.assertNotIn("saved-secret", repr(status))
            camera.stop()

    def test_camera_credential_reference_is_a_dedicated_local_target(self):
        self.assertEqual(
            credential_store._target(camera.CAMERA_PASSWORD_REFERENCE),
            "Ariadne/Camera/TapoC220/RTSP_PASSWORD",
        )

    def test_device_password_field_excludes_password_managers_and_disables_autocomplete(self):
        html = Path(__file__).with_name("camera-console.html").read_text(encoding="utf-8")
        script = Path(__file__).with_name("camera-console.js").read_text(encoding="utf-8")
        css = Path(__file__).with_name("camera-console.css").read_text(encoding="utf-8")
        self.assertIn('id="camera-access-key" type="password"', html)
        self.assertNotIn('name="camera-access-key"', html)
        self.assertNotIn('<form id="camera-connect"', html)
        self.assertIn('autocomplete="off"', html)
        self.assertIn('data-lpignore="true"', html)
        self.assertIn('data-1p-ignore="true"', html)
        self.assertIn('data-bwignore="true"', html)
        self.assertIn('data-form-type="other"', html)
        self.assertIn('querySelector("#camera-access-key")', script)
        self.assertIn('addEventListener("keydown"', script)
        self.assertIn('connectButton.addEventListener("click", connectCamera)', script)
        self.assertIn('img[hidden]', css)

    def test_camera_password_persistence_stays_server_side_and_is_opt_in(self):
        html = Path(__file__).with_name("camera-console.html").read_text(encoding="utf-8")
        script = Path(__file__).with_name("camera-console.js").read_text(encoding="utf-8")
        server = Path(__file__).with_name("server.py").read_text(encoding="utf-8")
        self.assertIn('id="camera-remember-password"', html)
        self.assertIn('id="camera-forget-password"', html)
        self.assertIn('JSON.stringify({action: "remember"})', script)
        self.assertIn('JSON.stringify({action: "forget"})', script)
        self.assertIn('use_saved: useSaved', script)
        self.assertNotIn('localStorage', script)
        self.assertNotIn('sessionStorage', script)
        self.assertIn('camera_password_saved()', server)
        self.assertIn('remember_active_password()', server)
        self.assertIn('get_credential(CAMERA_PASSWORD_REFERENCE, allow_environment=False)', Path(__file__).with_name("camera_capability.py").read_text(encoding="utf-8"))

    def test_camera_console_layout_bounds_display_and_separates_control_groups(self):
        html = Path(__file__).with_name("camera-console.html").read_text(encoding="utf-8")
        css = Path(__file__).with_name("camera-console.css").read_text(encoding="utf-8")
        self.assertIn('class="camera-connection-actions"', html)
        self.assertIn('class="camera-control-group camera-position"', html)
        self.assertIn('class="camera-control-group camera-tools"', html)
        self.assertIn('class="camera-control-group camera-audio"', html)
        self.assertIn('grid-template-areas:"display controls"', css)
        self.assertIn('grid-template-areas:"display" "controls"', css)
        self.assertIn('.camera-viewport{align-self:start;height:auto;max-height:76vh}', css)
        self.assertIn('.camera-placeholder{grid-area:1/1;', css)

    def test_navigation_buttons_leave_through_existing_camera_session_cleanup(self):
        html = Path(__file__).with_name("camera-console.html").read_text(encoding="utf-8")
        script = Path(__file__).with_name("camera-console.js").read_text(encoding="utf-8")
        self.assertIn('<a class="camera-nav-button" href="/plugins">← Back to Tools</a>', html)
        self.assertIn('<a class="camera-nav-button" href="/">⌂ Ariadne Home</a>', html)
        self.assertIn('window.addEventListener("pagehide"', script)
        self.assertIn('navigator.sendBeacon("/api/camera/session", body)', script)
        self.assertIn('JSON.stringify({action: "stop"})', script)

    def test_controls_start_disabled_and_audio_requires_explicit_activation(self):
        html = Path(__file__).with_name("camera-console.html").read_text(encoding="utf-8")
        script = Path(__file__).with_name("camera-console.js").read_text(encoding="utf-8")
        self.assertIn('data-direction="left"', html)
        self.assertIn('id="ptz-stop"', html)
        self.assertIn('id="camera-home" type="button" disabled', html)
        self.assertIn('id="camera-snapshot" type="button" disabled', html)
        self.assertIn('id="camera-audio" controls muted hidden', html)
        self.assertIn('id="camera-talk" type="button" disabled', html)
        self.assertIn('request("audio_start")', script)
        self.assertIn('request("audio_stop")', script)
        server = Path(__file__).with_name("server.py").read_text(encoding="utf-8")
        self.assertIn('Set-Cookie', server)
        self.assertIn('HttpOnly', server)
        self.assertIn('SameSite=Strict', server)
        self.assertNotIn('sessionToken', script)

    def test_disconnected_view_has_inline_sigil_not_a_placeholder_image_file(self):
        html = Path(__file__).with_name("camera-console.html").read_text(encoding="utf-8")
        self.assertIn('<svg class="camera-sigil"', html)
        self.assertNotIn('src="camera-placeholder', html)

    def test_snapshot_returns_only_the_current_connected_frame(self):
        with camera._FRAME_CONDITION:
            camera._STATE = "connected"
            camera._FRAME = b"\xff\xd8current\xff\xd9"
        self.assertEqual(camera.capture_snapshot(), b"\xff\xd8current\xff\xd9")
        with camera._FRAME_CONDITION:
            camera._STATE = "offline"
        with self.assertRaisesRegex(RuntimeError, "Connect to the camera"):
            camera.capture_snapshot()

    def test_audio_stays_off_until_explicit_user_action_and_is_cleaned_up(self):
        process = _FakeProcess()
        camera._SESSION_PASSWORD = bytearray(b"fixture")
        camera._STATE = "connected"
        completed = __import__("subprocess").CompletedProcess([], 0, b'{"streams":[{"codec_name":"aac","sample_rate":"16000","channels":1}]}', b"")
        with patch.object(camera.shutil, "which", side_effect=lambda name: f"{name}.exe"), \
             patch.object(camera.subprocess, "run", return_value=completed) as probe, \
             patch.object(camera.subprocess, "Popen", return_value=process) as popen:
            result = camera.start_audio()
            self.assertEqual(result["codec"]["codec_name"], "aac")
            self.assertEqual(probe.call_count, 1)
            self.assertIn("libmp3lame", popen.call_args.args[0])
            self.assertIn("-vn", popen.call_args.args[0])
            camera.stop_audio()
        self.assertTrue(process.terminated)

    def test_audio_without_an_rtsp_audio_track_is_reported_without_starting_encoder(self):
        camera._SESSION_PASSWORD = bytearray(b"fixture")
        camera._STATE = "connected"
        completed = __import__("subprocess").CompletedProcess([], 0, b'{"streams":[]}', b"")
        with patch.object(camera.shutil, "which", side_effect=lambda name: f"{name}.exe"), \
             patch.object(camera.subprocess, "run", return_value=completed), \
             patch.object(camera.subprocess, "Popen") as popen:
            with self.assertRaisesRegex(RuntimeError, "did not expose an audio track"):
                camera.start_audio()
        popen.assert_not_called()

    def test_repeated_open_close_releases_each_video_and_host_session(self):
        processes = [_FakeProcess(), _FakeProcess(), _FakeProcess()]
        with patch.object(camera.shutil, "which", return_value="ffmpeg.exe"), \
             patch.object(camera.subprocess, "Popen", side_effect=processes), \
             patch.object(camera.threading, "Thread", _ReadyReaderThread), \
             patch.object(camera, "host_camera_session", return_value={"ok": True}) as host_session:
            tokens = []
            for _ in processes:
                state = camera.start("fixture")
                tokens.append(state["session_token"])
                camera.stop()
        self.assertTrue(all(process.terminated for process in processes))
        self.assertEqual(host_session.call_count, 6)
        self.assertTrue(all(not camera.authorize_browser_session(token) for token in tokens))

    def test_onvif_inspection_reports_only_advertised_controls(self):
        namespace = "{http://www.onvif.org/ver10/schema}"
        caps = onvif.ET.fromstring(f'<Envelope><PTZ><XAddr>{onvif.MEDIA_URL}</XAddr></PTZ></Envelope>')
        profiles = onvif.ET.fromstring(f'<Envelope><Profiles token="profile-1"><PTZConfiguration token="ptz-1"/></Profiles></Envelope>')
        nodes = onvif.ET.fromstring(f'<Envelope><PTZNode token="node-1"><SupportedPTZSpaces><ContinuousPanTiltVelocitySpace/></SupportedPTZSpaces><HomeSupported>true</HomeSupported></PTZNode></Envelope>')
        with patch.object(onvif, "_call", side_effect=[caps, profiles, nodes]):
            result = onvif.inspect("AriadneCam", "fixture")
        self.assertTrue(result["continuous_move"])
        self.assertTrue(result["home"])
        self.assertEqual(result["profile_token"], "profile-1")
        self.assertEqual(result["ptz_url"], onvif.MEDIA_URL)

    def test_onvif_continuous_move_is_bounded_and_stop_is_separate(self):
        with patch.object(onvif, "_call") as call:
            onvif.move("AriadneCam", "fixture", "profile-1", onvif.MEDIA_URL, "left")
            self.assertIn("PT0.8S", call.call_args.args[-1])
            self.assertIn('x="-0.25"', call.call_args.args[-1])
            onvif.stop("AriadneCam", "fixture", "profile-1", onvif.MEDIA_URL)
            self.assertEqual(call.call_args.args[4], "Stop")
        with self.assertRaisesRegex(ValueError, "Unknown camera direction"):
            onvif.move("AriadneCam", "fixture", "profile-1", onvif.MEDIA_URL, "diagonal")

    def test_onvif_service_addresses_are_pinned_to_the_camera(self):
        self.assertEqual(onvif._safe_service_url(onvif.MEDIA_URL), onvif.MEDIA_URL)
        self.assertIsNone(onvif._safe_service_url("http://127.0.0.1:2020/onvif/service"))
        self.assertIsNone(onvif._safe_service_url("http://192.168.1.200:2020/onvif/service"))
        self.assertIsNone(onvif._safe_service_url("http://user:secret@192.168.1.160:2020/onvif/service"))

    def test_camera_media_and_control_routes_reject_requests_without_session_cookie(self):
        import server

        httpd = ThreadingHTTPServer(("127.0.0.1", 0), server.AriadneHandler)
        worker = threading.Thread(target=httpd.serve_forever, daemon=True)
        worker.start()
        headers = {
            "Origin": "https://ariadne.dia.net.au",
            "Referer": "https://ariadne.dia.net.au/camera-console",
            "Sec-Fetch-Site": "same-origin",
        }
        try:
            for path in ("/api/camera/status", "/api/camera/feed", "/api/camera/snapshot",
                         "/api/camera/audio", "/api/camera/capabilities"):
                connection = http.client.HTTPConnection("127.0.0.1", httpd.server_address[1], timeout=4)
                connection.request("GET", path, headers=headers)
                response = connection.getresponse()
                response.read()
                connection.close()
                self.assertEqual(response.status, 403, path)
            body = b'{"action":"ptz_move","direction":"left"}'
            connection = http.client.HTTPConnection("127.0.0.1", httpd.server_address[1], timeout=4)
            connection.request("POST", "/api/camera/session", body,
                               {**headers, "Content-Type": "application/json"})
            response = connection.getresponse()
            response.read()
            connection.close()
            self.assertEqual(response.status, 403)

            with patch.object(credential_store, "credential_exists", return_value=True):
                connection = http.client.HTTPConnection("127.0.0.1", httpd.server_address[1], timeout=4)
                connection.request("GET", "/api/camera/credential", headers=headers)
                response = connection.getresponse()
                status_body = response.read()
                connection.close()
                self.assertEqual(response.status, 200)
                self.assertEqual(__import__("json").loads(status_body), {"ok": True, "saved": True})

            camera._STATE = "connected"
            camera._SESSION_PASSWORD = bytearray(b"fixture-camera-password")
            camera._BROWSER_SESSION_TOKEN = "remember-session-cookie"
            with patch.object(credential_store, "save_credential") as save:
                connection = http.client.HTTPConnection("127.0.0.1", httpd.server_address[1], timeout=4)
                connection.request("POST", "/api/camera/credential", b'{"action":"remember"}', {
                    **headers, "Content-Type": "application/json",
                })
                response = connection.getresponse()
                response.read()
                connection.close()
                self.assertEqual(response.status, 403)
                save.assert_not_called()

                connection = http.client.HTTPConnection("127.0.0.1", httpd.server_address[1], timeout=4)
                connection.request("POST", "/api/camera/credential", b'{"action":"remember"}', {
                    **headers, "Cookie": "AriadneCameraSession=remember-session-cookie",
                    "Content-Type": "application/json",
                })
                response = connection.getresponse()
                remember_body = response.read()
                connection.close()
                self.assertEqual(response.status, 200)
                self.assertEqual(__import__("json").loads(remember_body), {"ok": True, "saved": True})
                save.assert_called_once_with(
                    camera.CAMERA_PASSWORD_REFERENCE, "fixture-camera-password",
                    strip_whitespace=False, username=camera.CAMERA_ACCOUNT,
                )

            with patch.object(credential_store, "delete_credential") as delete:
                connection = http.client.HTTPConnection("127.0.0.1", httpd.server_address[1], timeout=4)
                connection.request("POST", "/api/camera/credential", b'{"action":"forget"}', {
                    **headers, "Content-Type": "application/json",
                })
                response = connection.getresponse()
                forget_body = response.read()
                connection.close()
                self.assertEqual(response.status, 200)
                self.assertEqual(__import__("json").loads(forget_body), {"ok": True, "saved": False})
                delete.assert_called_once_with(camera.CAMERA_PASSWORD_REFERENCE)

            with camera._FRAME_CONDITION:
                camera._STATE = "connected"
                camera._FRAME = b"\xff\xd8fixture\xff\xd9"
                camera._BROWSER_SESSION_TOKEN = "test-session-cookie"
            connection = http.client.HTTPConnection("127.0.0.1", httpd.server_address[1], timeout=4)
            connection.request("GET", "/api/camera/snapshot", headers={
                **headers, "Cookie": "AriadneCameraSession=test-session-cookie",
            })
            response = connection.getresponse()
            image = response.read()
            connection.close()
            self.assertEqual(response.status, 200)
            self.assertEqual(image, b"\xff\xd8fixture\xff\xd9")
            connection = http.client.HTTPConnection("127.0.0.1", httpd.server_address[1], timeout=4)
            connection.request("POST", "/api/camera/session", b'{"action":"stop"}', {
                **headers, "Cookie": "AriadneCameraSession=test-session-cookie",
                "Content-Type": "application/json",
            })
            response = connection.getresponse()
            response.read()
            clear_cookie = response.getheader("Set-Cookie", "")
            connection.close()
            self.assertEqual(response.status, 200)
            self.assertIn("Max-Age=0", clear_cookie)
            self.assertFalse(camera.authorize_browser_session("test-session-cookie"))
        finally:
            httpd.shutdown()
            httpd.server_close()
            worker.join(timeout=2)


if __name__ == "__main__":
    unittest.main()
