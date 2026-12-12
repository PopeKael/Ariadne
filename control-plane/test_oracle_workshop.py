from __future__ import annotations

import json
import tempfile
import threading
import unittest
from contextlib import contextmanager
from unittest.mock import patch

import server
from workspace_proxy import rewrite_workspace_text


class _Response:
    status = 200

    def __init__(self, payload):
        self.payload = payload

    def read(self, _limit=None):
        return json.dumps(self.payload).encode("utf-8")

    def close(self):
        pass


class _IdentityResponse:
    def __init__(self, body, headers=None):
        self.body = body
        self.headers = headers or {}

    def __enter__(self):
        return self

    def __exit__(self, *_args):
        pass

    def read(self, _limit=None):
        return self.body


class _FakeConnection:
    created = []

    def __init__(self, *_args, **_kwargs):
        self.body = None
        self.headers = None
        self.closed = threading.Event()
        self.created.append(self)

    def request(self, _method, _path, *, body, headers):
        self.body = json.loads(body)
        self.headers = headers

    def getresponse(self):
        return _Response({"message": {"content": "A complete reading."}, "done": True,
                          "done_reason": "stop", "prompt_eval_count": 17, "eval_count": 8})

    def close(self):
        self.closed.set()


class OracleWorkshopTests(unittest.TestCase):
    def setUp(self):
        self.original_root = server.ORACLE_ROOT
        self.original_url = server.OLLAMA_URL
        self.original_shutdown = server.SHUTDOWN_REQUESTED
        self.original_operation = server.ORACLE_OPERATION
        self.original_failure = server.ORACLE_LAST_FAILURE
        server.ORACLE_ROOT = server.Path(__file__).resolve().parents[2] / "Oracle of Eris"
        # These tests can run in a standalone Ariadne checkout.
        if not (server.ORACLE_ROOT / "prompts").is_dir():
            root = tempfile.TemporaryDirectory()
            self.addCleanup(root.cleanup)
            server.ORACLE_ROOT = server.Path(root.name)
            prompts = server.ORACLE_ROOT / "prompts"
            prompts.mkdir()
            for name in ("identity", "personality", "interpretation", "conversation", "examples"):
                (prompts / f"eris-{name}.md").write_text(f"Test {name}", encoding="utf-8")
        server.OLLAMA_URL = "http://127.0.0.1:11434"
        server.SHUTDOWN_REQUESTED = False
        server.ORACLE_OPERATION = None
        server.ORACLE_LAST_FAILURE = None
        with server.ORACLE_GENERATION_LOCK:
            server.ORACLE_GENERATIONS.clear()
        _FakeConnection.created.clear()

    def tearDown(self):
        server.ORACLE_ROOT = self.original_root
        server.OLLAMA_URL = self.original_url
        server.SHUTDOWN_REQUESTED = self.original_shutdown
        server.ORACLE_OPERATION = self.original_operation
        server.ORACLE_LAST_FAILURE = self.original_failure
        with server.ORACLE_GENERATION_LOCK:
            server.ORACLE_GENERATIONS.clear()

    def test_oracle_application_javascript_bypasses_generic_proxy_rewriter(self):
        oracle_app = server.ORACLE_ROOT / "app.js"
        if not oracle_app.is_file():
            self.skipTest("Oracle of Eris checkout is unavailable")
        source = oracle_app.read_bytes()
        delivered = rewrite_workspace_text(
            source, "/workspaces/oracle-of-eris", "http://127.0.0.1:8755",
            javascript=True, rewrite_javascript=False,
        )
        self.assertEqual(delivered, source)

    @staticmethod
    def payload(**overrides):
        value = {
            "name": "", "question": "What should I notice?", "model": "chat:latest",
            "cards": [
                {"position": position, "name": name, "orientation": "upright",
                 "keywords": "patience; craft", "meaning": "A reflective card."}
                for position, name in (("PAST", "The Magician"), ("PRESENT", "Justice"), ("FUTURE", "The Star"))
            ],
            "influences": {"seed": 42, "style": "reflective"},
            "history": [{"role": "user", "content": "Original reading prompt"}],
            "request_id": "d6a046da-4c06-4a98-8d8b-b0e872324df1",
        }
        value.update(overrides)
        return value

    def _patch_generation(self, fake_class=_FakeConnection, response_payload=None):
        catalogue = {"ok": True, "models": [{"id": "chat:latest", "label": "Chat", "resident": True,
                                                  "resident_context_tokens": 8192}]}
        capabilities = {"available": True, "reasoning_modes": ["off", "thinking"], "context_max": 32768}
        return (
            patch.object(server, "oracle_model_catalogue", return_value=catalogue),
            patch.object(server, "ollama_model_capability_details", return_value=capabilities),
            patch.object(server, "_context_for_model", return_value=8192),
            patch.object(server, "inference_lease"),
            patch("server.http.client.HTTPConnection", side_effect=fake_class),
        )

    def test_local_reading_disables_thinking_uses_lease_and_reports_complete_answer(self):
        patches = self._patch_generation()
        with patches[0], patches[1], patches[2], patches[3] as lease, patches[4] as connection_class:
            payload, status = server.oracle_reading(self.payload())
        self.assertEqual(status, 200)
        self.assertTrue(payload["complete"])
        self.assertEqual(payload["answer"], "A complete reading.")
        request = _FakeConnection.created[-1].body
        self.assertIs(request["think"], False)
        self.assertFalse(request["stream"])
        self.assertEqual(request["model"], "chat:latest")
        self.assertEqual(request["options"]["num_ctx"], 8192)
        serialized = json.dumps(request)
        self.assertNotIn("shuffleToCutMs", serialized)
        self.assertNotIn("startedMono", serialized)
        lease.assert_called_once_with("chat:latest", server.OLLAMA_URL, context_length=8192,
                                      allow_calibration=False, inference_kind="generate")
        lease.return_value.__exit__.assert_called_once()

    def test_length_stopped_reading_is_returned_as_incomplete(self):
        class LengthConnection(_FakeConnection):
            def getresponse(self):
                return _Response({"message": {"content": "The pattern may"}, "done": True,
                                  "done_reason": "length"})

        fake = LengthConnection
        patches = self._patch_generation(fake)
        with patches[0], patches[1], patches[2], patches[3] as lease, patches[4]:
            payload, status = server.oracle_reading(self.payload())
        self.assertEqual(status, 200)
        self.assertFalse(payload["complete"])
        self.assertEqual(payload["completion_status"], "incomplete")

    def test_followup_keeps_original_draw_and_bounded_conversation_order(self):
        followup = self.payload(history=[
            {"role": "user", "content": "Original immutable draw prompt."},
            {"role": "assistant", "content": "The first interpretation."},
            {"role": "user", "content": "Please look closer at Justice."},
        ])
        patches = self._patch_generation()
        with patches[0], patches[1], patches[2], patches[3], patches[4]:
            result, status = server.oracle_reading(followup)
        self.assertEqual(status, 200)
        messages = _FakeConnection.created[-1].body["messages"]
        self.assertEqual([message["role"] for message in messages], ["system", "user", "assistant", "user"])
        self.assertIn("Original question: What should I notice?", messages[1]["content"])
        self.assertIn("Justice", messages[1]["content"])
        self.assertEqual(messages[-2]["content"], "The first interpretation.")
        self.assertEqual(messages[-1]["content"], "Please look closer at Justice.")
        self.assertEqual(result["answer"], "A complete reading.")

    def test_unlisted_model_is_rejected_before_opening_ollama(self):
        patches = self._patch_generation()
        _FakeConnection.created.clear()
        with patches[0], patches[4] as connection_class:
            result, status = server.oracle_reading(self.payload(model="not-installed"))
        self.assertEqual(status, 400)
        self.assertIn("installed compatible", result["error"])
        connection_class.assert_not_called()

    def test_cancel_marks_request_and_closes_active_ollama_connection(self):
        class BlockingConnection(_FakeConnection):
            def getresponse(self):
                self.closed.wait(2)
                raise OSError("cancelled")

        patches = self._patch_generation(BlockingConnection)
        result_box = {}

        def run_reading():
            result_box["result"] = server.oracle_reading(self.payload())

        with patches[0], patches[1], patches[2], patches[3] as lease, patches[4]:
            worker = threading.Thread(target=run_reading)
            worker.start()
            for _ in range(100):
                with server.ORACLE_GENERATION_LOCK:
                    active = server.ORACLE_GENERATIONS.get(self.payload()["request_id"])
                if active and active.get("connection"):
                    break
                threading.Event().wait(0.01)
            cancelled = server.cancel_oracle_reading(self.payload()["request_id"])
            worker.join(2)
        self.assertTrue(cancelled["cancelled"])
        self.assertFalse(worker.is_alive())
        self.assertEqual(result_box["result"][1], 503)
        self.assertNotIn(self.payload()["request_id"], server.ORACLE_GENERATIONS)
        lease.return_value.__exit__.assert_called_once()

    def test_independently_running_oracle_is_never_stopped(self):
        original_process = server.ORACLE_PROCESS
        server.ORACLE_PROCESS = None
        try:
            with patch.object(server, "_oracle_identity", return_value={"external_configured": False}):
                result = server.stop_oracle()
            self.assertFalse(result["ok"])
            self.assertIn("does not own", result["message"])
        finally:
            server.ORACLE_PROCESS = original_process

    def test_identity_accepts_independent_semantic_release_with_status_contract(self):
        responses = [
            _IdentityResponse(b"<title>The Oracle of Eris</title>", {"X-Oracle-Of-Eris": "0.4.1"}),
            _IdentityResponse(b'{"provider":"Groq","model":"openai/gpt-oss-120b","external_configured":false}',
                             {"Content-Type": "application/json"}),
        ]
        with patch("server.urllib.request.urlopen", side_effect=responses):
            identity = server._oracle_identity()
        self.assertEqual(identity["provider"], "Groq")
        self.assertFalse(identity["external_configured"])

    def test_model_catalogue_filters_embeddings_and_prefers_resident_model(self):
        payload = {
            "ok": False, "catalogue": [{"id": "chat-cold"}], "active_model": "chat-cold", "detail": "Home model is not resident",
            "models": [
                {"can_chat": True, "runtime_model": "chat-cold", "canonical_name": "Chat cold", "resident": False},
                {"can_chat": True, "runtime_model": "chat-warm", "canonical_name": "Chat warm", "resident": True,
                 "resident_context_tokens": 32768},
                {"can_chat": False, "runtime_model": "embed", "canonical_name": "Embedding", "resident": True},
            ],
        }
        with patch.object(server, "model_control_payload", return_value=payload):
            result = server.oracle_model_catalogue()
        self.assertTrue(result["ok"], "installed chat catalogue is available even when Home is not resident")
        self.assertEqual([item["id"] for item in result["models"]], ["chat-cold", "chat-warm"])
        self.assertEqual(result["resident_model"], "chat-warm")
        self.assertEqual(result["preferred_model"], "chat-warm")
        self.assertEqual(next(item for item in result["models"] if item["id"] == "chat-warm")["resident_context_tokens"], 32768)

    def test_model_control_carries_context_from_actual_loaded_details(self):
        catalog = {
            "available": True,
            "models": [{"name": "chat:latest", "digest": "abc"}],
            "loaded_details": [{"name": "chat:latest", "context_length": 32768, "size_vram": 7000000000}],
        }
        model = {"can_chat": True, "canonical_name": "Chat", "runtime_model": "chat:latest",
                 "installed_names": ["chat:latest"]}
        with patch.object(server, "ollama_catalog", return_value=catalog), \
             patch.object(server, "ollama_status", return_value={"available": True}), \
             patch.object(server, "_ollama_model_index", return_value=[model]), \
             patch.object(server.INFERENCE_REGISTRY, "route", return_value=None), \
             patch.object(server, "gpu_owner_status", return_value={}), \
             patch.object(server, "ai_gpu_work_in_flight", return_value={}):
            result = server.model_control_payload()
        self.assertTrue(result["models"][0]["resident"])
        self.assertEqual(result["models"][0]["resident_context_tokens"], 32768)

    def test_warm_model_context_is_reused_for_admission_and_generation(self):
        catalogue = {"ok": True, "models": [{"id": "chat:latest", "label": "Chat", "resident": True,
                                                  "resident_context_tokens": 32768}]}
        capabilities = {"available": True, "reasoning_modes": ["off"], "context_max": 65536}
        with patch.object(server, "oracle_model_catalogue", return_value=catalogue), \
             patch.object(server, "ollama_model_capability_details", return_value=capabilities), \
             patch.object(server, "_context_for_model", return_value=8192) as context_policy, \
             patch.object(server, "inference_lease") as lease, \
             patch("server.http.client.HTTPConnection", side_effect=_FakeConnection):
            result, status = server.oracle_reading(self.payload())
        self.assertEqual(status, 200)
        self.assertTrue(result["complete"])
        self.assertEqual(_FakeConnection.created[-1].body["options"]["num_ctx"], 32768)
        lease.assert_called_once_with("chat:latest", server.OLLAMA_URL, context_length=32768,
                                      allow_calibration=False, inference_kind="generate")
        context_policy.assert_not_called()

    def test_cold_reading_uses_the_same_profile_as_explicit_preload_without_home(self):
        # The selected model may have a different limit from the current Home model.
        cases = ((32768, 32768, 65536, 32768), (24576, 8192, 65536, 24576),
                 (32768, 32768, 12288, 12288), (4096, 4096, 65536, 4096))
        for policy, home_context, model_limit, expected in cases:
            with self.subTest(policy=policy, limit=model_limit):
                catalogue = {"ok": True, "models": [{"id": "chat:latest", "resident": False}]}
                capabilities = {"available": True, "context_max": model_limit}
                with patch.object(server, "SESSIONS", {}), \
                     patch.object(server, "HOME_CONTEXT_POLICY_TOKENS", policy), \
                     patch.object(server, "HOME_CONTEXT_TOKENS", home_context), \
                     patch.object(server, "oracle_model_catalogue", return_value=catalogue), \
                     patch.object(server, "ollama_model_capability_details", return_value=capabilities), \
                     patch.object(server, "inference_lease") as lease, \
                     patch("server.http.client.HTTPConnection", side_effect=_FakeConnection):
                    result, status = server.oracle_reading(self.payload(name="Jim", question="I'm bored."))
                self.assertEqual(status, 200)
                self.assertTrue(result["complete"])
                lease.assert_called_once_with("chat:latest", server.OLLAMA_URL, context_length=expected,
                                              allow_calibration=False, inference_kind="generate")
                lease.return_value.__exit__.assert_called_once()
                options = _FakeConnection.created[-1].body["options"]
                self.assertEqual(options["num_ctx"], expected)
                self.assertEqual(options["num_predict"], 2048)

    def test_cold_unverified_model_does_not_calibrate_or_send_a_chat_request(self):
        catalogue = {"ok": True, "models": [{"id": "chat:latest", "resident": False}]}
        with patch.object(server, "oracle_model_catalogue", return_value=catalogue), \
             patch.object(server, "ollama_model_capability_details", return_value={"available": True}), \
             patch.object(server, "inference_lease", side_effect=RuntimeError(
                 "No verified full-GPU residency profile exists")) as lease, \
             patch("server.http.client.HTTPConnection") as connection:
            result, status = server.oracle_reading(self.payload())
        self.assertEqual(status, 409)
        self.assertEqual(result["state"], "calibration_required")
        self.assertFalse(result["model_status"]["resident"])
        self.assertEqual(lease.call_count, 1)
        self.assertFalse(lease.call_args.kwargs["allow_calibration"])
        connection.return_value.request.assert_not_called()

    def test_calibration_error_is_actionable_and_keeps_technical_detail(self):
        patches = self._patch_generation()
        with patches[0], patches[1], patches[2], patches[3] as lease, patches[4]:
            lease.side_effect = RuntimeError("No verified full-GPU residency profile exists; explicit calibration required.")
            result, status = server.oracle_reading(self.payload())
        self.assertEqual(status, 409)
        self.assertEqual(result["state"], "calibration_required")
        self.assertIn("explicit model calibration workflow", result["error"])
        self.assertIn("full-GPU residency profile", result["diagnostic"])
        self.assertFalse(result["model_status"]["ready"])

    def test_resource_and_busy_failures_have_distinct_user_messages(self):
        cases = (
            ("WDDM reports insufficient free VRAM for this admission.", "insufficient_resources", "GPU capacity"),
            ("A model inference lease is currently busy.", "temporarily_busy", "temporarily busy"),
        )
        for detail, expected_state, expected_text in cases:
            with self.subTest(expected_state=expected_state):
                patches = self._patch_generation()
                with patches[0], patches[1], patches[2], patches[3] as lease, patches[4]:
                    lease.side_effect = RuntimeError(detail)
                    result, status = server.oracle_reading(self.payload())
                self.assertEqual(status, 409)
                self.assertEqual(result["state"], expected_state)
                self.assertIn(expected_text, result["error"])
                self.assertIn(detail, result["diagnostic"])

    def test_launch_reuses_verified_instance_without_starting_duplicate(self):
        original_process = server.ORACLE_PROCESS
        server.ORACLE_PROCESS = None
        try:
            with patch.object(server, "_oracle_identity", return_value={"external_configured": False}), \
                 patch.object(server.subprocess, "Popen") as popen:
                result = server.start_oracle()
            self.assertTrue(result["ok"])
            popen.assert_not_called()
        finally:
            server.ORACLE_PROCESS = original_process

    def test_failed_launch_returns_html_recovery_page_not_raw_json(self):
        handler = server.AriadneHandler.__new__(server.AriadneHandler)
        handler.path = "/launch/oracle-of-eris"
        with patch.object(server, "start_oracle", return_value={"ok": False, "message": "Oracle not ready"}), \
             patch.object(handler, "send_bytes") as send_bytes:
            handler.do_GET()
        payload, content_type, status = send_bytes.call_args.args
        page = payload.decode("utf-8")
        self.assertEqual(status, 503)
        self.assertTrue(content_type.startswith("text/html"))
        self.assertIn("Retry", page)
        self.assertIn("Return to Workshop", page)
        self.assertNotIn('"ok": false', page)

    def test_reentry_accepts_ready_managed_process_instead_of_reporting_starting(self):
        class RunningProcess:
            def poll(self):
                return None

        original_process, original_operation = server.ORACLE_PROCESS, server.ORACLE_OPERATION
        server.ORACLE_PROCESS, server.ORACLE_OPERATION = RunningProcess(), "starting"
        try:
            with patch.object(server, "_oracle_identity", return_value={"external_configured": False}), \
                 patch.object(server.subprocess, "Popen") as popen:
                result = server.start_oracle()
            self.assertTrue(result["ok"])
            self.assertEqual(result["state"], "Running")
            self.assertIsNone(server.ORACLE_OPERATION)
            popen.assert_not_called()
        finally:
            server.ORACLE_PROCESS, server.ORACLE_OPERATION = original_process, original_operation

    def test_failed_start_is_reported_and_a_later_retry_recovers(self):
        class RunningProcess:
            returncode = None
            def poll(self): return None

        original_process, original_root = server.ORACLE_PROCESS, server.ORACLE_ROOT
        process = RunningProcess()
        with tempfile.TemporaryDirectory() as temporary:
            root = server.Path(temporary)
            (root / "server.py").write_text("# test", encoding="utf-8")
            server.ORACLE_ROOT, server.ORACLE_PROCESS = root, None
            try:
                with patch.object(server, "_oracle_identity", return_value=None), \
                     patch.object(server, "_oracle_listener_responds", return_value=False), \
                     patch.object(server.subprocess, "Popen", side_effect=OSError("simulated bind failure")):
                    failed = server.start_oracle()
                self.assertEqual(failed["state"], "Failed")
                with patch.object(server, "_oracle_identity", return_value=None), \
                     patch.object(server, "_oracle_listener_responds", return_value=False):
                    self.assertEqual(server.oracle_status()["state"], "Failed")
                with patch.object(server, "_oracle_identity", side_effect=[None, {"external_configured": False}]), \
                     patch.object(server, "_oracle_listener_responds", return_value=False), \
                     patch.object(server.subprocess, "Popen", return_value=process):
                    recovered = server.start_oracle()
                self.assertTrue(recovered["ok"])
                self.assertEqual(server.ORACLE_LAST_FAILURE, None)
            finally:
                server.ORACLE_PROCESS, server.ORACLE_ROOT = original_process, original_root

    def test_relative_oracle_proxy_routes_survive_ariadne_asset_rewriting(self):
        source = (
            "function oracleApiBase() { return '.'; }\n"
            "function oracleAriadneApi(path) { return new URL(`../../${path}`, location.href).pathname; }\n"
            "fetch(`${oracleApiBase()}/api/status`);"
        )
        rewritten = rewrite_workspace_text(source.encode(), "/workspaces/oracle-of-eris/",
                                           "http://127.0.0.1:8755/", javascript=True).decode()
        self.assertEqual(rewritten, source)

    def test_oracle_workspace_proxy_allows_the_own_provider_timeout(self):
        handler = server.AriadneHandler.__new__(server.AriadneHandler)
        handler.path = "/workspaces/oracle-of-eris/app.js"
        handler.headers = {"X-Forwarded-Proto": "https"}
        with patch.object(server, "proxy_workspace") as proxy:
            self.assertTrue(handler.workspace_request())
        proxy.assert_called_once_with(handler, "/workspaces/oracle-of-eris/", server.ORACLE_URL,
                                      timeout=server.ORACLE_PROXY_TIMEOUT_SECONDS, rewrite_javascript=False)
        self.assertGreaterEqual(server.ORACLE_PROXY_TIMEOUT_SECONDS, 65)

    def test_missing_installation_is_reported_without_starting_a_process(self):
        original_process = server.ORACLE_PROCESS
        server.ORACLE_PROCESS = None
        missing = server.Path(tempfile.gettempdir()) / "oracle-installation-not-present"
        try:
            with patch.object(server, "ORACLE_ROOT", missing), patch.object(server, "_oracle_identity", return_value=None), \
                 patch.object(server.subprocess, "Popen") as popen:
                status = server.oracle_status()
                result = server.start_oracle()
            self.assertFalse(status["installed"])
            self.assertEqual(status["state"], "Installation unavailable")
            self.assertFalse(result["ok"])
            popen.assert_not_called()
        finally:
            server.ORACLE_PROCESS = original_process

    def test_owned_instance_uses_authenticated_shutdown_and_is_not_force_killed(self):
        class ShutdownResponse(_IdentityResponse):
            status = 202

        class OwnedProcess:
            pid = 12345

            def __init__(self):
                self.poll = unittest.mock.Mock(side_effect=[None, 1])

        original_process, original_root = server.ORACLE_PROCESS, server.ORACLE_ROOT
        process = OwnedProcess()
        with tempfile.TemporaryDirectory() as temporary:
            root = server.Path(temporary)
            (root / ".oracle-server.token").write_text("simulated-shutdown-token", encoding="ascii")
            server.ORACLE_ROOT, server.ORACLE_PROCESS = root, process
            try:
                with patch.object(server, "_oracle_identity", return_value={"external_configured": False}), \
                     patch("server.urllib.request.urlopen", return_value=ShutdownResponse(b"{}")) as urlopen, \
                     patch.object(server, "_terminate_process_tree") as force_kill:
                    result = server.stop_oracle()
                request = urlopen.call_args.args[0]
                self.assertEqual(request.get_header("X-oracle-shutdown-token"), "simulated-shutdown-token")
                self.assertTrue(result["ok"])
                force_kill.assert_not_called()
                self.assertIsNone(server.ORACLE_PROCESS)
            finally:
                server.ORACLE_ROOT, server.ORACLE_PROCESS = original_root, original_process


if __name__ == "__main__":
    unittest.main()
