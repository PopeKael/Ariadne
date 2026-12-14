"""Reusable Tapo camera transport, independent of the Camera Console page."""
from __future__ import annotations

import atexit
import hmac
import re
import secrets
import shutil
import subprocess
import threading
import time
import uuid
from urllib.parse import quote

from ollama_runtime import host_camera_session


CAMERA_HOST = "192.168.1.160"
CAMERA_ACCOUNT = "AriadneCam"
CAMERA_STREAM = "/stream1"
CAMERA_PASSWORD_REFERENCE = "ARIADNE_CAMERA_TAPO_RTSP_PASSWORD"
_LOCK = threading.RLock()
_PROCESS: subprocess.Popen[bytes] | None = None
_SESSION_ID: str | None = None
_FRAME = b""
_FRAME_SEQUENCE = 0
_STATE = "offline"
_DETAIL = "Camera is not connected."
_LAST_HEARTBEAT = 0.0
_FRAME_CONDITION = threading.Condition()
_SESSION_PASSWORD: bytearray | None = None
_ONVIF_CAPABILITIES: dict[str, object] | None = None
_BROWSER_SESSION_TOKEN: str | None = None
_AUDIO_PROCESS: subprocess.Popen[bytes] | None = None
_AUDIO_CODEC: dict[str, object] | None = None
_AUDIO_CLIENT_ACTIVE = False


def _set_state(state: str, detail: str) -> None:
    global _STATE, _DETAIL
    with _FRAME_CONDITION:
        _STATE, _DETAIL = state, detail
        _FRAME_CONDITION.notify_all()


def _forget_process_arguments(process: subprocess.Popen[bytes]) -> None:
    # Popen.args is only diagnostic metadata after CreateProcess has returned.
    # The OS process still exposes its command line until termination.
    try:
        process.args = []
    except Exception:
        pass


def snapshot() -> dict[str, object]:
    with _LOCK:
        process = _PROCESS
        if process is not None and process.poll() is not None and _STATE == "connected":
            _set_state("error", "The camera stream ended unexpectedly. Close and reopen the console to retry.")
        with _FRAME_CONDITION:
            return {"state": _STATE, "detail": _DETAIL, "sequence": _FRAME_SEQUENCE}


def latest_frame(after: int = 0, timeout: float = 10.0) -> tuple[bytes, int] | None:
    deadline = time.monotonic() + timeout
    with _FRAME_CONDITION:
        while _FRAME_SEQUENCE <= after and _STATE == "connected":
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                return None
            _FRAME_CONDITION.wait(remaining)
        if _FRAME_SEQUENCE > after:
            return _FRAME, _FRAME_SEQUENCE
        return None


def capture_snapshot() -> bytes:
    """Return the current decoded JPEG without creating or retaining an archive."""
    with _LOCK, _FRAME_CONDITION:
        if _STATE != "connected" or not _FRAME:
            raise RuntimeError("Connect to the camera before taking a snapshot.")
        return bytes(_FRAME)


def authorize_browser_session(token: object) -> bool:
    with _LOCK:
        return bool(_BROWSER_SESSION_TOKEN and isinstance(token, str)
                    and hmac.compare_digest(_BROWSER_SESSION_TOKEN, token))


def _onvif_credentials() -> tuple[str, str]:
    if not _SESSION_PASSWORD:
        raise RuntimeError("The authenticated camera session is not available.")
    return CAMERA_ACCOUNT, _SESSION_PASSWORD.decode("utf-8")


def onvif_capabilities() -> dict[str, object]:
    global _ONVIF_CAPABILITIES
    with _LOCK:
        if _STATE != "connected" or not _SESSION_PASSWORD:
            return {"ptz": False, "home": False, "continuous_move": False, "detail": "Connect to the camera first."}
        if _ONVIF_CAPABILITIES is None:
            from camera_onvif import inspect as inspect_onvif
            username, password = _onvif_credentials()
            try:
                _ONVIF_CAPABILITIES = inspect_onvif(username, password)
            except Exception as exc:
                return {"ptz": False, "home": False, "continuous_move": False, "detail": str(exc)[:180]}
        return {key: value for key, value in _ONVIF_CAPABILITIES.items() if not key.endswith("_token") and key != "ptz_url" and key != "config_token"}


def ptz_move(direction: str) -> None:
    with _LOCK:
        caps = onvif_capabilities()
        if not caps.get("continuous_move"):
            raise RuntimeError(str(caps.get("detail") or "Camera positioning is unavailable."))
        from camera_onvif import move
        username, password = _onvif_credentials()
        move(username, password, str(_ONVIF_CAPABILITIES["profile_token"]),
             str(_ONVIF_CAPABILITIES["ptz_url"]), direction)


def ptz_stop() -> None:
    with _LOCK:
        if not _SESSION_PASSWORD or not _ONVIF_CAPABILITIES:
            return
        from camera_onvif import stop as stop_onvif
        username, password = _onvif_credentials()
        stop_onvif(username, password, str(_ONVIF_CAPABILITIES["profile_token"]),
                   str(_ONVIF_CAPABILITIES["ptz_url"]))


def go_home() -> None:
    with _LOCK:
        caps = onvif_capabilities()
        if not caps.get("home"):
            raise RuntimeError("The camera does not advertise ONVIF home-position support.")
        from camera_onvif import home as home_onvif
        username, password = _onvif_credentials()
        home_onvif(username, password, str(_ONVIF_CAPABILITIES["profile_token"]),
                   str(_ONVIF_CAPABILITIES["ptz_url"]))


def set_home() -> None:
    with _LOCK:
        caps = onvif_capabilities()
        if not caps.get("home"):
            raise RuntimeError("The camera does not advertise ONVIF home-position support.")
        from camera_onvif import set_home as set_home_onvif
        username, password = _onvif_credentials()
        set_home_onvif(username, password, str(_ONVIF_CAPABILITIES["profile_token"]),
                        str(_ONVIF_CAPABILITIES["ptz_url"]))


def _rtsp_url(password: str) -> str:
    userinfo = f"{quote(CAMERA_ACCOUNT, safe='')}:{quote(password, safe='')}"
    return f"rtsp://{userinfo}@{CAMERA_HOST}:554{CAMERA_STREAM}"


def _drain_ffmpeg_stderr(stream, tail: bytearray, lock: threading.Lock, capture: threading.Event) -> None:
    """Drain FFmpeg diagnostics without retaining an unbounded log or URL."""
    if stream is None:
        return
    try:
        while True:
            block = stream.read(2048)
            if not block:
                return
            if capture.is_set():
                with lock:
                    tail.extend(block)
                    if len(tail) > 8192:
                        del tail[:-8192]
    except (OSError, ValueError):
        return


def _ffmpeg_failure_message(stderr: bytes | bytearray) -> str:
    """Classify known RTSP failures without returning FFmpeg's raw, secret-bearing text."""
    detail = bytes(stderr).decode("utf-8", errors="replace").casefold()
    if re.search(r"\b401\b|unauthorized|authentication failed|invalid credentials", detail):
        return "Camera authentication failed. Check the camera account password and try again."
    if re.search(r"connection refused|connection timed out|timed out|no route to host|network is unreachable|failed to connect|connection reset", detail):
        return "Camera connectivity failed. Check that the camera is reachable on the local network."
    if re.search(r"invalid data|error while decoding|could not find codec|decoder .* not found|no frame", detail):
        return "Camera media processing failed. FFmpeg could not decode a video frame from the RTSP stream."
    return "The RTSP stream did not produce a video frame. Check stream availability and camera Privacy Mode; Ariadne does not change Privacy Mode."


def _host_registration_message(exc: Exception, password: str) -> str:
    detail = str(exc).replace(password, "[redacted]") if password else str(exc)
    detail = re.sub(r"rtsp://[^\s]+", "RTSP URL [redacted]", detail)[:240]
    folded = detail.casefold()
    if "access is denied" in folded or "access denied" in folded:
        return "Rust Host session registration failed because local Host IPC access was denied. Restart Ariadne through its resident Host and retry."
    if "unsupported runtime ipc request" in folded or "does not support camera" in folded:
        return "Rust Host does not recognize camera-session registration. Update and restart the resident Host before retrying."
    if "timed out" in folded or "timeout" in folded:
        return "Rust Host did not answer the camera-session registration request before it timed out."
    return f"Rust Host session registration failed{': ' + detail if detail else '.'}"


def start_audio() -> dict[str, object]:
    """Explicitly probe and transcode the camera microphone to browser MP3."""
    global _AUDIO_PROCESS, _AUDIO_CODEC
    with _LOCK:
        if _STATE != "connected" or not _SESSION_PASSWORD:
            raise RuntimeError("Connect to the camera before enabling audio.")
        if _AUDIO_PROCESS and _AUDIO_PROCESS.poll() is None:
            return {"state": "enabled", "codec": _AUDIO_CODEC or {}}
        ffmpeg, ffprobe = shutil.which("ffmpeg"), shutil.which("ffprobe")
        if not ffmpeg or not ffprobe:
            raise RuntimeError("FFmpeg and FFprobe are required for camera audio.")
        password = _SESSION_PASSWORD.decode("utf-8")
        rtsp_url = _rtsp_url(password)
        probe = [ffprobe, "-v", "error", "-rtsp_transport", "tcp", "-i", rtsp_url,
                 "-select_streams", "a", "-read_intervals", "%+#1",
                 "-show_streams", "-show_entries", "stream=codec_name,sample_rate,channels",
                 "-of", "json"]
        try:
            result = subprocess.run(probe, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                                    stderr=subprocess.DEVNULL, timeout=8,
                                    creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0), check=False)
            import json
            streams = json.loads(result.stdout.decode("utf-8", errors="replace")).get("streams", [])
        except (OSError, subprocess.TimeoutExpired, ValueError, UnicodeError):
            raise RuntimeError("FFprobe could not inspect the camera audio stream.") from None
        finally:
            probe[:] = ["[redacted]"] * len(probe)
        if result.returncode != 0 or not streams:
            raise RuntimeError("The RTSP stream did not expose an audio track.")
        _AUDIO_CODEC = {key: streams[0].get(key) for key in ("codec_name", "sample_rate", "channels")}
        command = [ffmpeg, "-hide_banner", "-loglevel", "error", "-rtsp_transport", "tcp",
                   "-i", rtsp_url, "-vn", "-ac", "1", "-ar", "24000", "-c:a", "libmp3lame",
                   "-b:a", "48k", "-f", "mp3", "pipe:1"]
        try:
            _AUDIO_PROCESS = subprocess.Popen(command, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                                              stderr=subprocess.DEVNULL, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
            _forget_process_arguments(_AUDIO_PROCESS)
        except OSError:
            _AUDIO_CODEC = None
            raise RuntimeError("FFmpeg could not start the camera audio stream.") from None
        return {"state": "enabled", "codec": _AUDIO_CODEC}


def audio_chunk(size: int = 8192) -> bytes:
    with _LOCK:
        process = _AUDIO_PROCESS
        if process is None or process.poll() is not None or process.stdout is None:
            return b""
        stream = process.stdout
    return stream.read(size)


def claim_audio_client() -> bool:
    global _AUDIO_CLIENT_ACTIVE
    with _LOCK:
        if _AUDIO_CLIENT_ACTIVE:
            return False
        _AUDIO_CLIENT_ACTIVE = True
        return True


def release_audio_client() -> None:
    global _AUDIO_CLIENT_ACTIVE
    with _LOCK:
        _AUDIO_CLIENT_ACTIVE = False


def stop_audio() -> None:
    global _AUDIO_PROCESS, _AUDIO_CODEC
    with _LOCK:
        process = _AUDIO_PROCESS
        _AUDIO_PROCESS = None
        _AUDIO_CODEC = None
        if process is None:
            return
        if process.poll() is None:
            process.terminate()
            try:
                process.wait(timeout=2)
            except subprocess.TimeoutExpired:
                process.kill()
                process.wait(timeout=2)
        if process.stdout:
            process.stdout.close()
        stderr = getattr(process, "stderr", None)
        if stderr:
            try:
                stderr.close()
            except OSError:
                pass


def _read_frames(process: subprocess.Popen[bytes]) -> None:
    global _FRAME, _FRAME_SEQUENCE
    stream = process.stdout
    if stream is None:
        return
    carry = bytearray()
    while process.poll() is None:
        block = stream.read(64 * 1024)
        if not block:
            break
        carry.extend(block)
        start = carry.find(b"\xff\xd8")
        while start >= 0:
            end = carry.find(b"\xff\xd9", start + 2)
            if end < 0:
                if start:
                    del carry[:start]
                break
            frame = bytes(carry[start:end + 2])
            del carry[:end + 2]
            with _FRAME_CONDITION:
                _FRAME = frame
                _FRAME_SEQUENCE += 1
                _FRAME_CONDITION.notify_all()
            start = carry.find(b"\xff\xd8")
        if len(carry) > 8 * 1024 * 1024:
            carry.clear()
    if process.poll() is not None:
        with _LOCK:
            if _PROCESS is process:
                _stop_locked()
        _set_state("error", "The camera disconnected or FFmpeg stopped. Close and reopen the console to retry.")


def camera_password_saved() -> bool:
    import credential_store
    return credential_store.credential_exists(CAMERA_PASSWORD_REFERENCE)


def remember_active_password() -> None:
    """Persist the connected session password in this Windows user's vault."""
    import credential_store
    with _LOCK:
        if _STATE != "connected" or not _SESSION_PASSWORD:
            raise RuntimeError("Connect to the camera before saving its password.")
        password = _SESSION_PASSWORD.decode("utf-8")
    credential_store.save_credential(
        CAMERA_PASSWORD_REFERENCE, password, strip_whitespace=False, username=CAMERA_ACCOUNT,
    )


def forget_camera_password() -> None:
    import credential_store
    credential_store.delete_credential(CAMERA_PASSWORD_REFERENCE)


def _saved_camera_password() -> str:
    import credential_store
    password = credential_store.get_credential(CAMERA_PASSWORD_REFERENCE, allow_environment=False)
    if not password:
        raise ValueError("No saved camera password is available. Enter it to connect.")
    return password


def start(password: str, *, use_saved: bool = False) -> dict[str, object]:
    global _PROCESS, _SESSION_ID, _FRAME, _FRAME_SEQUENCE, _LAST_HEARTBEAT, _SESSION_PASSWORD, _ONVIF_CAPABILITIES, _BROWSER_SESSION_TOKEN
    if use_saved:
        if password:
            raise ValueError("Choose either the entered password or the saved camera password.")
        password = _saved_camera_password()
    if not isinstance(password, str) or not password:
        raise ValueError("Enter the camera password to connect.")
    ffmpeg = shutil.which("ffmpeg")
    if not ffmpeg:
        raise RuntimeError("FFmpeg is not available to Ariadne. Install it or add it to PATH, then restart Ariadne.")
    with _LOCK:
        _stop_locked()
        _set_state("connecting", "Connecting to the camera’s high resolution stream…")
        with _FRAME_CONDITION:
            _FRAME, _FRAME_SEQUENCE = b"", 0
        # Credential stays in the local request/process memory; never log or persist the RTSP URL.
        rtsp_url = _rtsp_url(password)
        command = [ffmpeg, "-hide_banner", "-loglevel", "error", "-rtsp_transport", "tcp",
                   "-i", rtsp_url, "-an", "-vf", "fps=8,scale=1280:-2", "-q:v", "5",
                   "-f", "image2pipe", "-vcodec", "mjpeg", "pipe:1"]
        try:
            process = subprocess.Popen(command, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                                       stderr=subprocess.PIPE, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        except OSError as exc:
            _set_state("error", "FFmpeg could not start. Check the local FFmpeg installation.")
            raise RuntimeError("FFmpeg could not start.") from exc
        _forget_process_arguments(process)
        _PROCESS = process
        stderr_tail = bytearray()
        stderr_lock = threading.Lock()
        capture_stderr = threading.Event()
        capture_stderr.set()
        stderr_reader = threading.Thread(target=_drain_ffmpeg_stderr,
                                         args=(getattr(process, "stderr", None), stderr_tail, stderr_lock, capture_stderr),
                                         name="ariadne-camera-diagnostics", daemon=True)
        stderr_reader.start()
        reader = threading.Thread(target=_read_frames, args=(process,), name="ariadne-camera-frames", daemon=True)
        reader.start()
        deadline = time.monotonic() + 12
        with _FRAME_CONDITION:
            while not _FRAME and process.poll() is None and time.monotonic() < deadline:
                _FRAME_CONDITION.wait(min(0.2, deadline - time.monotonic()))
        if not _FRAME:
            _stop_locked()
            stderr_reader.join(timeout=0.5)
            with stderr_lock:
                diagnostic_tail = bytes(stderr_tail)
                stderr_tail[:] = b"\x00" * len(stderr_tail)
                stderr_tail.clear()
            capture_stderr.clear()
            detail = _ffmpeg_failure_message(diagnostic_tail)
            diagnostic_tail = b""
            if use_saved and "authentication failed" in detail.casefold():
                detail = "The saved camera password was rejected. Enter the current password, connect, and save it again if needed."
            _set_state("error", detail)
            raise RuntimeError(detail)
        capture_stderr.clear()
        with stderr_lock:
            stderr_tail[:] = b"\x00" * len(stderr_tail)
            stderr_tail.clear()
        session_id = uuid.uuid4().hex
        try:
            host_camera_session("register_camera_session", session_id)
        except Exception as exc:
            _stop_locked()
            message = _host_registration_message(exc, password)
            _set_state("error", "The Host rejected the camera session; the stream was stopped.")
            raise RuntimeError(message) from None
        _SESSION_ID = session_id
        _SESSION_PASSWORD = bytearray(password.encode("utf-8"))
        _ONVIF_CAPABILITIES = None
        _BROWSER_SESSION_TOKEN = secrets.token_urlsafe(32)
        _LAST_HEARTBEAT = time.monotonic()
        _set_state("connected", "Live video connected · audio is off by default · no recording")
        return {**snapshot(), "session_token": _BROWSER_SESSION_TOKEN}


def renew() -> dict[str, object]:
    global _LAST_HEARTBEAT
    with _LOCK:
        if not _SESSION_ID or not _PROCESS or _PROCESS.poll() is not None:
            return snapshot()
        try:
            host_camera_session("renew_camera_session", _SESSION_ID)
            _LAST_HEARTBEAT = time.monotonic()
            return snapshot()
        except Exception:
            _stop_locked()
            _set_state("error", "Rust Host session renewal failed; the camera stream was stopped.")
            return snapshot()


def _stop_locked() -> None:
    global _PROCESS, _SESSION_ID, _SESSION_PASSWORD, _ONVIF_CAPABILITIES, _BROWSER_SESSION_TOKEN, _FRAME, _FRAME_SEQUENCE
    process, session_id = _PROCESS, _SESSION_ID
    try:
        ptz_stop()
    except Exception:
        # Every continuous movement also carries a sub-second camera timeout.
        pass
    stop_audio()
    _PROCESS = None
    _SESSION_ID = None
    if process is not None:
        if process.poll() is None:
            process.terminate()
            try:
                process.wait(timeout=3)
            except subprocess.TimeoutExpired:
                process.kill()
                process.wait(timeout=2)
        if process.stdout:
            process.stdout.close()
        _forget_process_arguments(process)
    if session_id:
        try:
            host_camera_session("release_camera_session", session_id)
        except Exception:
            # Rust Host expires abandoned camera sessions after 45 seconds.
            pass
    if _SESSION_PASSWORD is not None:
        _SESSION_PASSWORD[:] = b"\x00" * len(_SESSION_PASSWORD)
    _SESSION_PASSWORD = None
    _ONVIF_CAPABILITIES = None
    _BROWSER_SESSION_TOKEN = None
    with _FRAME_CONDITION:
        _FRAME = b""
        _FRAME_SEQUENCE = 0
        _FRAME_CONDITION.notify_all()
    _set_state("offline", "Camera is disconnected.")


def stop() -> dict[str, object]:
    with _LOCK:
        _stop_locked()
        return snapshot()


def _watch_browser_session() -> None:
    while True:
        time.sleep(5)
        expire_stale_browser_session()


def expire_stale_browser_session() -> bool:
    """Stop a stream whose browser heartbeat has gone away."""
    with _LOCK:
        process = _PROCESS
        if process is not None and process.poll() is None and _LAST_HEARTBEAT and time.monotonic() - _LAST_HEARTBEAT > 40:
            _stop_locked()
            _set_state("error", "The browser session ended without closing cleanly; the camera stream was stopped.")
            return True
        return False


threading.Thread(target=_watch_browser_session, name="ariadne-camera-session-watch", daemon=True).start()


atexit.register(stop)
