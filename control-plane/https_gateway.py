"""Owned HTTPS edge for the local core and Hera's embedding-only Ollama route."""

import http.client
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import logging
from logging.handlers import RotatingFileHandler
import os
import re
import uuid
from pathlib import Path
import threading
from urllib.parse import urlsplit

from tls_transport import server_context

HOP_HEADERS = {"connection", "keep-alive", "proxy-authenticate", "proxy-authorization", "te", "trailer", "transfer-encoding", "upgrade"}
EMBED_CONTEXT_TOKENS = 2_048
EMBED_NUM_GPU = 0

_vrl_log_lock = threading.Lock()
_vrl_log = None

def vrl_request_id(value=None):
    return value if value and re.fullmatch(r"[0-9a-f]{32}", value) else uuid.uuid4().hex

def vrl_trace(hop, method, path, status, content_type, request_id):
    # Log only routing diagnostics. Never record titles, bodies, query strings or credentials.
    global _vrl_log
    route = urlsplit(path).path
    if not route.startswith("/vrl/api/v1/"):
        return
    if method == "GET" and status < 400:
        return
    resource = route.removeprefix("/vrl/api/v1/").split("/")[0]
    if resource not in {"assets", "references", "characters", "character-templates", "inspect", "info", "operations"}:
        resource = "unknown"
    try:
        with _vrl_log_lock:
            if _vrl_log is None:
                directory = Path(os.environ.get("LOCALAPPDATA") or Path.home()) / "Ariadne"
                directory.mkdir(parents=True, exist_ok=True)
                logger = logging.getLogger("ariadne.vrl.http")
                logger.setLevel(logging.INFO)
                logger.propagate = False
                handler = RotatingFileHandler(directory / "vrl-http.log", maxBytes=1_048_576, backupCount=3, encoding="utf-8")
                handler.setFormatter(logging.Formatter("%(asctime)s %(message)s"))
                logger.addHandler(handler)
                _vrl_log = logger
        _vrl_log.info("%s", json.dumps({"hop": hop, "method": method, "resource": resource,
            "status": status, "content_type": (content_type or "").split(";")[0],
            "request_id": vrl_request_id(request_id)}, separators=(",", ":")))
    except OSError:
        # Diagnostics must never prevent the request from completing.
        pass


def create_gateway(settings):
    peers = set(settings["allowed_peers"])
    if not peers:
        raise ValueError("HTTPS gateway requires an explicit peer allowlist.")
    origins = {name: urlsplit(settings[name]) for name in ("core_url", "ollama_url")}
    for origin in origins.values():
        if origin.scheme != "http" or origin.hostname not in {"127.0.0.1", "localhost", "::1"} or origin.path not in {"", "/"}:
            raise ValueError("Raw HTTPS gateway backends must be local loopback listeners.")
    tls = server_context({"ARIADNE_TLS_REQUIRED": "true", "ARIADNE_TLS_CERT_FILE": settings["certificate"], "ARIADNE_TLS_KEY_FILE": settings["private_key"]})

    class Handler(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"

        def error(self, code, message):
            body = json.dumps({"ok": False, "message": message}).encode()
            self.send_response(code)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Connection", "close")
            self.end_headers()
            self.wfile.write(body)
            self.close_connection = True

        def send_error(self, code, message=None, explain=None):
            # BaseHTTPRequestHandler otherwise emits HTML for unsupported API methods.
            if getattr(self, "path", "").startswith("/vrl/api/v1/"):
                request_id = vrl_request_id(self.headers.get("X-VRL-Request-ID"))
                vrl_trace("https-gateway", self.command, self.path, code, "application/json", request_id)
                self.error(code, "The VRL API could not accept this request. Check the request method and retry.")
            else:
                super().send_error(code, message, explain)
        def forward(self):
            if self.server.admissions_closed.is_set():
                self.error(503, "Ariadne is shutting down; the HTTPS gateway is not accepting new work.")
                return
            if self.client_address[0] not in peers:
                self.error(403, "This HTTPS listener accepts only its configured proxy peers.")
                return
            internal = self.path.startswith("/internal/ollama")
            route = self.path.removeprefix("/internal/ollama") if internal else self.path
            if internal and (self.command, route) not in {("GET", "/api/tags"), ("POST", "/api/embed")}:
                self.error(404, "Only model availability and embeddings are exposed on this private route.")
                return
            try:
                length = int(self.headers.get("Content-Length", "0"))
            except ValueError:
                self.error(400, "Invalid content length.")
                return
            if length < 0 or self.headers.get("Transfer-Encoding"):
                self.error(400, "A finite Content-Length is required for request bodies.")
                return
            if internal and length > 1_048_576:
                self.error(413, "Embedding request exceeds the private route's body limit.")
                return
            body = self.rfile.read(length) if length else None
            embedding_context = EMBED_CONTEXT_TOKENS
            if internal and self.command == "POST":
                try:
                    payload = json.loads(body or b"{}")
                    if not isinstance(payload, dict) or payload.get("model") not in {"nomic-embed-text", "nomic-embed-text:latest"}:
                        raise ValueError("The private embedding route permits only nomic-embed-text.")
                    if set(payload) - {"model", "input", "truncate", "options"}:
                        raise ValueError("Unsupported embedding options.")
                    options = payload.get("options", {})
                    if not isinstance(options, dict) or set(options) - {"num_ctx", "num_gpu"}:
                        raise ValueError("Only explicit num_ctx and CPU-only num_gpu embedding options are permitted.")
                    embedding_context = int(options.get("num_ctx", embedding_context))
                    if embedding_context != EMBED_CONTEXT_TOKENS:
                        raise ValueError(f"nomic-embed-text is configured for {EMBED_CONTEXT_TOKENS} tokens; other contexts require a separately verified Host profile and matching Ollama residency.")
                    if "num_gpu" in options and int(options["num_gpu"]) != EMBED_NUM_GPU:
                        raise ValueError("nomic-embed-text is configured for CPU-only inference (num_gpu=0).")
                    # Force CPU-only inference so background embeddings allocate
                    # zero VRAM and never need or block a Rust-host GPU lease.
                    payload["options"] = {"num_ctx": embedding_context, "num_gpu": EMBED_NUM_GPU}
                    body = json.dumps(payload).encode("utf-8")
                except (ValueError, TypeError) as exc:
                    self.error(400, str(exc))
                    return
            origin = origins["ollama_url" if internal else "core_url"]
            forwarded_host = str(self.headers.get("Host") or "").split(",")[0].strip()
            headers = {key: value for key, value in self.headers.items()
                       if key.casefold() not in HOP_HEADERS | {"host", "content-length", "x-forwarded-host", "x-forwarded-proto", "x-vrl-request-id"}}
            if body is not None:
                # The embedding request may have been normalized above. Never
                # forward the caller's length for a rewritten body: Ollama
                # otherwise reads a truncated JSON document and returns EOF.
                headers["Content-Length"] = str(len(body))
            headers["Host"] = origin.netloc
            if not internal and forwarded_host:
                # Preserve the browser-facing Host across the loopback hop so
                # CSPEE preview scopes match location.origin.
                headers["X-Forwarded-Host"] = forwarded_host
            headers["X-Forwarded-Proto"] = "https"
            request_id = None
            if not internal and self.path.startswith("/vrl/api/v1/"):
                request_id = vrl_request_id(self.headers.get("X-VRL-Request-ID"))
                headers["X-VRL-Request-ID"] = request_id
            upstream = http.client.HTTPConnection(origin.hostname, origin.port, timeout=300)
            started = False
            try:
                upstream.request(self.command, route, body=body, headers=headers)
                response = upstream.getresponse()
                if request_id:
                    vrl_trace("https-gateway", self.command, self.path, response.status,
                              response.getheader("Content-Type"), request_id)
                rewritten = None
                if internal and self.command == "GET" and response.status == 200:
                    catalogue = json.loads(response.read())
                    rewritten = json.dumps({"models": [model for model in catalogue.get("models", []) if model.get("name") in {"nomic-embed-text", "nomic-embed-text:latest"}]}).encode()
                self.send_response(response.status)
                for name, value in response.getheaders():
                    if name.casefold() not in HOP_HEADERS and not (rewritten is not None and name.casefold() == "content-length"):
                        self.send_header(name, value)
                if rewritten is not None:
                    self.send_header("Content-Length", str(len(rewritten)))
                self.send_header("Connection", "close")
                self.send_header("X-Accel-Buffering", "no")
                self.end_headers()
                started = True
                if rewritten is not None:
                    self.wfile.write(rewritten)
                else:
                    while chunk := response.read1(16_384):
                        self.wfile.write(chunk)
                        self.wfile.flush()
            except (OSError, ValueError, http.client.HTTPException):
                if request_id and not started:
                    vrl_trace("https-gateway", self.command, self.path, 502, "application/json", request_id)
                if not started:
                    self.error(502, "The local backend could not complete this request.")
            finally:
                self.close_connection = True
                upstream.close()

        do_GET = forward
        do_POST = forward
        do_DELETE = forward
        do_PUT = forward
        # VRL metadata and reference updates use PATCH through this TLS edge.
        do_PATCH = forward
        do_HEAD = forward

        def log_message(self, *args):
            # Avoid logging private request URLs, prompts or credentials.
            pass

    class GatewayServer(ThreadingHTTPServer):
        def __init__(self, *args, **kwargs):
            super().__init__(*args, **kwargs)
            self.admissions_closed = threading.Event()

        def process_request_thread(self, request, client_address):
            # Browser preconnections may accept TCP without starting TLS.
            # Handshake in the worker so one idle peer cannot stop accept().
            try:
                request.settimeout(10)
                request.do_handshake()
                request.settimeout(None)
            except OSError:
                self.shutdown_request(request)
                return
            super().process_request_thread(request, client_address)

    httpd = GatewayServer((settings["bind"], int(settings["port"])), Handler)
    try:
        httpd.socket = tls.wrap_socket(httpd.socket, server_side=True, do_handshake_on_connect=False)
    except Exception:
        httpd.server_close()
        raise
    return httpd


def load_gateway(path):
    path = Path(path)
    if not path.is_file():
        return None
    return create_gateway(json.loads(path.read_text(encoding="utf-8-sig")))


def start_gateway(httpd):
    worker = threading.Thread(target=httpd.serve_forever, name="ariadne-https", daemon=True)
    worker.start()
    return worker
