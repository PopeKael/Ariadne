"""Small, session-scoped ONVIF client for the Tapo camera capability."""
from __future__ import annotations

import html
import http.client
import urllib.error
import urllib.request
from urllib.parse import urlsplit
import uuid
import xml.etree.ElementTree as ET


CAMERA_HOST = "192.168.1.160"
ONVIF_PORT = 2020
DEVICE_URL = f"http://{CAMERA_HOST}:{ONVIF_PORT}/onvif/device_service"
MEDIA_URL = f"http://{CAMERA_HOST}:{ONVIF_PORT}/onvif/service"
PTZ_NS = "http://www.onvif.org/ver20/ptz/wsdl"
MEDIA_NS = "http://www.onvif.org/ver10/media/wsdl"
SCHEMA_NS = "http://www.onvif.org/ver10/schema"
DEVICE_NS = "http://www.onvif.org/ver10/device/wsdl"
SOAP_NS = "http://www.w3.org/2003/05/soap-envelope"
WSA_NS = "http://www.w3.org/2005/08/addressing"


class OnvifError(RuntimeError):
    """Safe-to-display ONVIF operation failure; never includes request data."""


def _envelope(action: str, body: str, service_url: str) -> bytes:
    message_id = f"urn:uuid:{uuid.uuid4()}"
    xml = (
        f'<s:Envelope xmlns:s="{SOAP_NS}" xmlns:a="{WSA_NS}" '
        f'xmlns:d="{DEVICE_NS}" xmlns:m="{MEDIA_NS}" xmlns:p="{PTZ_NS}" '
        f'xmlns:t="{SCHEMA_NS}"><s:Header>'
        f'<a:Action>{action}</a:Action><a:MessageID>{message_id}</a:MessageID>'
        f'<a:To>{service_url}</a:To></s:Header><s:Body>{body}</s:Body></s:Envelope>'
    )
    return xml.encode("utf-8")


def _call(username: str, password: str, service_url: str, namespace: str,
          operation: str, body: str = "") -> ET.Element:
    action = f"{namespace}/{operation}"
    payload = _envelope(action, f"<{operation_tag(namespace, operation)}>{body}</{operation_tag(namespace, operation)}>", service_url)
    manager = urllib.request.HTTPPasswordMgrWithDefaultRealm()
    manager.add_password(None, service_url, username, password)
    opener = urllib.request.build_opener(urllib.request.HTTPDigestAuthHandler(manager))
    request = urllib.request.Request(
        service_url, data=payload,
        headers={"Content-Type": "application/soap+xml; charset=utf-8", "Connection": "close"},
        method="POST",
    )
    try:
        with opener.open(request, timeout=4) as response:
            xml = response.read(2 * 1024 * 1024)
    except urllib.error.HTTPError as exc:
        raise OnvifError(f"ONVIF {operation} failed (HTTP {exc.code}).") from None
    except (OSError, TimeoutError, urllib.error.URLError, http.client.HTTPException):
        raise OnvifError(f"ONVIF {operation} could not reach the camera.") from None
    try:
        root = ET.fromstring(xml)
    except ET.ParseError:
        raise OnvifError(f"ONVIF {operation} returned an invalid response.") from None
    fault = next((node for node in root.iter() if _local(node.tag) == "Fault"), None)
    if fault is not None:
        raise OnvifError(f"The camera rejected ONVIF {operation}.")
    return root


def operation_tag(namespace: str, operation: str) -> str:
    prefix = "d" if namespace == DEVICE_NS else "m" if namespace == MEDIA_NS else "p"
    return f"{prefix}:{operation}"


def _local(tag: str) -> str:
    return tag.rsplit("}", 1)[-1]


def _text(node: ET.Element, name: str) -> str | None:
    child = next((item for item in node.iter() if _local(item.tag) == name), None)
    return child.text if child is not None else None


def _safe_service_url(value: str | None) -> str | None:
    if not value:
        return None
    try:
        candidate = urlsplit(value)
        if (candidate.scheme == "http" and candidate.hostname == CAMERA_HOST
                and candidate.port == ONVIF_PORT and candidate.username is None
                and candidate.password is None and candidate.path.startswith("/onvif/")
                and not candidate.query and not candidate.fragment):
            return value
    except ValueError:
        pass
    return None


def inspect(username: str, password: str) -> dict[str, object]:
    """Read media/PTZ support without moving the camera or changing settings."""
    caps = _call(username, password, DEVICE_URL, DEVICE_NS, "GetCapabilities", "<d:Category>All</d:Category>")
    ptz_url = None
    # Tapo exposes its ONVIF services on this port. The advertised PTZ XAddr is
    # captured by walking each PTZ capability element, regardless of namespaces.
    for node in caps.iter():
        if _local(node.tag) == "PTZ":
            ptz_url = _safe_service_url(_text(node, "XAddr"))
            if ptz_url:
                break
    ptz_url = ptz_url or MEDIA_URL
    profiles = _call(username, password, MEDIA_URL, MEDIA_NS, "GetProfiles")
    profile = next((node for node in profiles.iter() if _local(node.tag) == "Profiles"), None)
    if profile is None or not profile.get("token"):
        raise OnvifError("The camera did not advertise an ONVIF media profile.")
    profile_token = profile.get("token", "")
    ptz_config = next((node for node in profile.iter() if _local(node.tag) == "PTZConfiguration"), None)
    config_token = ptz_config.get("token", "") if ptz_config is not None else ""
    nodes = _call(username, password, ptz_url, PTZ_NS, "GetNodes")
    node = next((item for item in nodes.iter() if _local(item.tag) == "PTZNode"), None)
    if node is None:
        return {"ptz": False, "home": False, "continuous_move": False}
    supports_continuous = ptz_config is not None and any(
        _local(item.tag) == "ContinuousPanTiltVelocitySpace" for item in node.iter()
    )
    home_attr = next((item for item in node.iter() if _local(item.tag) == "HomeSupported"), None)
    home = (home_attr.text or "").strip().lower() == "true" if home_attr is not None else False
    return {
        "ptz": supports_continuous,
        "home": home,
        "continuous_move": supports_continuous,
        "profile_token": profile_token,
        "ptz_url": ptz_url,
        "config_token": config_token,
    }


def move(username: str, password: str, profile_token: str, ptz_url: str,
         direction: str) -> None:
    vectors = {"left": (-0.25, 0.0), "right": (0.25, 0.0),
               "up": (0.0, 0.25), "down": (0.0, -0.25)}
    if direction not in vectors:
        raise ValueError("Unknown camera direction.")
    x, y = vectors[direction]
    body = (
        f"<p:ProfileToken>{html.escape(profile_token)}</p:ProfileToken>"
        f"<p:Velocity><t:PanTilt x=\"{x:.2f}\" y=\"{y:.2f}\"/>"
        f"</p:Velocity><p:Timeout>PT0.8S</p:Timeout>"
    )
    _call(username, password, ptz_url, PTZ_NS, "ContinuousMove", body)


def stop(username: str, password: str, profile_token: str, ptz_url: str) -> None:
    body = f"<p:ProfileToken>{html.escape(profile_token)}</p:ProfileToken><p:PanTilt>true</p:PanTilt><p:Zoom>false</p:Zoom>"
    _call(username, password, ptz_url, PTZ_NS, "Stop", body)


def home(username: str, password: str, profile_token: str, ptz_url: str) -> None:
    body = f"<p:ProfileToken>{html.escape(profile_token)}</p:ProfileToken>"
    _call(username, password, ptz_url, PTZ_NS, "GotoHomePosition", body)


def set_home(username: str, password: str, profile_token: str, ptz_url: str) -> None:
    body = f"<p:ProfileToken>{html.escape(profile_token)}</p:ProfileToken>"
    _call(username, password, ptz_url, PTZ_NS, "SetHomePosition", body)
