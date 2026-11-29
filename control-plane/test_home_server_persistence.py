import json
import sys
import tempfile
import threading
import unittest
import urllib.error
import urllib.request
from contextlib import nullcontext
from pathlib import Path
from unittest.mock import patch


ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT))

import server  # noqa: E402
from home_chat_store import ChatStore  # noqa: E402


class FakeMcp:
    def __init__(self):
        self.calls = []
        self.fail = False
        self.telemetry = {
            "total_duration": 35_300_000_000, "load_duration": 6_800_000_000,
            "prompt_eval_count": 2_184, "prompt_eval_duration": 1_420_000_000,
            "eval_count": 763, "eval_duration": 16_000_000_000,
        }

    def identity_system_prefix(self):
        return "IDENTITY", {"id": "ariadne", "version": "1.1.0", "scope": "user"}

    def ollama_chat(self, messages, **kwargs):
        self.calls.append(messages)
        if kwargs.get("metrics") is not None:
            kwargs["metrics"].setdefault("ollama_calls", []).append(dict(self.telemetry))
        if self.fail:
            raise RuntimeError("simulated model interruption")
        return "A durable answer."


def fake_home_planner(*args, **kwargs):
    return {
        "plan": {"intent": "conversation", "tools": [], "use_vault": False, "primary_source": "conversation"},
        "world_state": {},
        "fallback": False,
        "telemetry": {},
    }


class HomeServerPersistenceTests(unittest.TestCase):
    def setUp(self):
        self.original_planner = server.home_planner_request
        server.home_planner_request = fake_home_planner
        self.gpu_lease_patch = patch.object(server, "host_gpu_lease", side_effect=lambda *_a, **_k: nullcontext("test-gpu-lease"))
        self.inference_lease_patch = patch.object(server, "inference_lease", side_effect=lambda *_a, **_k: nullcontext({"lease_id": "test-model-lease"}))
        self.host_model_lease_patch = patch.object(server, "host_acquire_model_lease", return_value="test-home-model-lease")
        self.host_model_release_patch = patch.object(server, "host_release_model_lease")
        self.gpu_lease_patch.start()
        self.inference_lease_patch.start()
        self.host_model_lease_patch.start()
        self.host_model_release_patch.start()

    def tearDown(self):
        server.home_planner_request = self.original_planner
        self.gpu_lease_patch.stop()
        self.inference_lease_patch.stop()
        self.host_model_lease_patch.stop()
        self.host_model_release_patch.stop()

    def post(self, port, path, payload):
        request = urllib.request.Request(
            f"http://localhost:{port}{path}",
            data=json.dumps(payload).encode("utf-8"),
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        # The local planner may cold-start a model before the durable response
        # is returned; this is a persistence test, not a five-second latency SLA.
        with urllib.request.urlopen(request, timeout=30) as response:
            return json.loads(response.read().decode("utf-8"))

    def get(self, port, path):
        request = urllib.request.Request(f"http://localhost:{port}{path}", method="GET")
        with urllib.request.urlopen(request, timeout=5) as response:
            return json.loads(response.read().decode("utf-8"))

    def test_real_http_session_recovery_and_explicit_close_archive(self):
        with tempfile.TemporaryDirectory() as temporary:
            original_store = server.HOME_CHAT_STORE
            original_mcp = server._home_mcp
            original_events_path = server.HOME_EVENTS_PATH
            fake = FakeMcp()
            store = ChatStore(Path(temporary))
            server.HOME_CHAT_STORE = store
            server._home_mcp = lambda: fake
            server.HOME_EVENTS_PATH = Path(temporary) / "Journal" / "Ariadne Home Events.md"
            httpd = server.ThreadingHTTPServer(("127.0.0.1", 0), server.AriadneHandler)
            thread = threading.Thread(target=httpd.serve_forever, daemon=True)
            thread.start()
            port = httpd.server_address[1]
            try:
                started = self.post(port, "/api/session/start", {"surface": "home"})
                self.assertTrue(started["chat_id"])
                answered = self.post(port, "/api/home/chat", {
                    "session_id": started["session_id"],
                    "chat_id": started["chat_id"],
                    "message": "Live endpoint question",
                    "history": [],
                    "vault_mode": "never",
                })
                self.assertEqual(answered["answer"], "A durable answer.")
                telemetry = self.post(port, "/api/home/response-telemetry", {
                    "session_id": started["session_id"], "chat_id": started["chat_id"],
                    "message_id": answered["message_id"],
                    "time_to_first_visible_token_ms": 42.5,
                    "browser_total_elapsed_ms": 75.2,
                })
                self.assertTrue(telemetry["ok"])
                self.assertEqual(telemetry["browser_total_elapsed_ms"], 75.2)
                resumed = self.post(port, "/api/session/start", {
                    "surface": "home", "chat_id": started["chat_id"],
                })
                self.assertTrue(resumed["resumed"])
                self.assertEqual(
                    [item["content"] for item in resumed["messages"]],
                    ["Live endpoint question", "A durable answer."],
                )
                response_timing = resumed["messages"][-1]["timing"]
                self.assertEqual(response_timing["time_to_first_visible_token_ms"], 42.5)
                self.assertEqual(response_timing["browser_total_elapsed_ms"], 75.2)
                closed = self.post(port, "/api/home/chat/close", {
                    "session_id": resumed["session_id"], "chat_id": started["chat_id"],
                })
                self.assertTrue((Path(temporary) / closed["archive_path"]).is_file())
                journal = server.HOME_EVENTS_PATH.read_text(encoding="utf-8")
                self.assertIn("chat_started", journal)
                self.assertIn("chat_resumed", journal)
                self.assertIn("request_started", journal)
                self.assertIn("chat_closed", journal)
                self.assertIn("chat_archived", journal)
            finally:
                httpd.shutdown()
                httpd.server_close()
                server.HOME_CHAT_STORE = original_store
                server._home_mcp = original_mcp
                server.HOME_EVENTS_PATH = original_events_path

    def test_chat_management_http_lifecycle(self):
        with tempfile.TemporaryDirectory() as temporary:
            original_store = server.HOME_CHAT_STORE
            original_mcp = server._home_mcp
            original_events_path = server.HOME_EVENTS_PATH
            fake = FakeMcp()
            store = ChatStore(Path(temporary))
            server.HOME_CHAT_STORE = store
            server._home_mcp = lambda: fake
            server.HOME_EVENTS_PATH = Path(temporary) / "Journal" / "Ariadne Home Events.md"
            httpd = server.ThreadingHTTPServer(("127.0.0.1", 0), server.AriadneHandler)
            thread = threading.Thread(target=httpd.serve_forever, daemon=True)
            thread.start()
            port = httpd.server_address[1]
            try:
                started = self.post(port, "/api/session/start", {"surface": "home"})
                answered = self.post(port, "/api/home/chat", {"session_id": started["session_id"], "chat_id": started["chat_id"], "message": "Lifecycle question", "history": [], "vault_mode": "never"})
                self.assertEqual(answered["answer"], "A durable answer.")
                chats = self.get(port, "/api/home/chats")["chats"]
                self.assertEqual(chats[0]["chat_id"], started["chat_id"])
                saved = self.post(port, "/api/home/chat/save", {"session_id": started["session_id"], "chat_id": started["chat_id"]})
                saved_again = self.post(port, "/api/home/chat/save", {"session_id": started["session_id"], "chat_id": started["chat_id"]})
                self.assertEqual(saved["inbox_path"], saved_again["inbox_path"])
                self.assertEqual(len(list((Path(temporary) / "Inbox").glob("*.md"))), 1)
                exported = self.post(port, "/api/home/chat/export", {"session_id": started["session_id"], "chat_id": started["chat_id"]})
                self.assertIn("Lifecycle question", exported["markdown"])
                new_chat = self.post(port, "/api/home/chat/new", {"session_id": started["session_id"], "chat_id": started["chat_id"]})
                self.assertNotEqual(new_chat["chat"]["chat_id"], started["chat_id"])
                self.assertTrue((Path(temporary) / new_chat["archive_path"]).is_file())
                selected = self.post(port, "/api/home/chat/select", {"session_id": started["session_id"], "chat_id": started["chat_id"]})
                self.assertEqual(selected["chat"]["chat_id"], started["chat_id"])
                self.assertEqual(
                    [item["content"] for item in selected["chat"]["messages"]],
                    ["Lifecycle question", "A durable answer."],
                )
                with self.assertRaises(urllib.error.HTTPError):
                    self.post(port, "/api/home/chat/purge", {"session_id": started["session_id"], "chat_id": started["chat_id"]})
                purged = self.post(port, "/api/home/chat/purge", {"session_id": started["session_id"], "chat_id": started["chat_id"], "confirm": True})
                self.assertNotEqual(purged["chat"]["chat_id"], started["chat_id"])
                self.assertFalse((store.root / f"{started['chat_id']}.json").exists())
                self.assertTrue((Path(temporary) / new_chat["archive_path"]).is_file())
                self.assertTrue((Path(temporary) / saved["inbox_path"]).is_file())
                journal = server.HOME_EVENTS_PATH.read_text(encoding="utf-8")
                self.assertIn("chat_saved_to_inbox", journal)
                self.assertIn("chat_exported", journal)
                self.assertIn("chat_purged", journal)
            finally:
                httpd.shutdown()
                httpd.server_close()
                server.HOME_CHAT_STORE = original_store
                server._home_mcp = original_mcp
                server.HOME_EVENTS_PATH = original_events_path

    def test_session_start_recovers_article_context_without_browser_chat_id(self):
        with tempfile.TemporaryDirectory() as temporary:
            original_store = server.HOME_CHAT_STORE
            original_documents_root = server.DOCUMENT_WORK_ROOT
            original_events_path = server.HOME_EVENTS_PATH
            store = ChatStore(Path(temporary))
            chat = store.create()
            server.HOME_CHAT_STORE = store
            server.DOCUMENT_WORK_ROOT = Path(temporary) / "document_contexts"
            server.HOME_EVENTS_PATH = Path(temporary) / "Journal" / "Ariadne Home Events.md"
            server.attach_document(
                server.DOCUMENT_WORK_ROOT,
                chat["chat_id"],
                "signal-context__signal-recursive.md",
                "---\ntype: source-article\nsignal_id: signal-recursive\ntitle: AI recursive self-improvement\narticle_status: ready\n---\n# AI recursive self-improvement\n",
            )
            httpd = server.ThreadingHTTPServer(("127.0.0.1", 0), server.AriadneHandler)
            thread = threading.Thread(target=httpd.serve_forever, daemon=True)
            thread.start()
            try:
                started = self.post(httpd.server_address[1], "/api/session/start", {"surface": "home"})
                self.assertEqual(started["chat_id"], chat["chat_id"])
                self.assertTrue(started["resumed"])
                self.assertEqual(started["documents"][0]["metadata"]["signal_id"], "signal-recursive")
                journal = server.HOME_EVENTS_PATH.read_text(encoding="utf-8")
                self.assertIn("chat_context_recovered", journal)
            finally:
                httpd.shutdown()
                httpd.server_close()
                server.HOME_CHAT_STORE = original_store
                server.DOCUMENT_WORK_ROOT = original_documents_root
                server.HOME_EVENTS_PATH = original_events_path

    def test_fresh_home_session_does_not_recover_article_context(self):
        with tempfile.TemporaryDirectory() as temporary:
            original_store = server.HOME_CHAT_STORE
            original_documents_root = server.DOCUMENT_WORK_ROOT
            store = ChatStore(Path(temporary))
            chat = store.create()
            server.HOME_CHAT_STORE = store
            server.DOCUMENT_WORK_ROOT = Path(temporary) / "document_contexts"
            server.attach_document(
                server.DOCUMENT_WORK_ROOT,
                chat["chat_id"],
                "signal-context__signal-fresh.md",
                "---\ntype: source-article\nsignal_id: signal-fresh\ntitle: Fresh home session\narticle_status: ready\n---\n# Fresh home session\n",
            )
            httpd = server.ThreadingHTTPServer(("127.0.0.1", 0), server.AriadneHandler)
            thread = threading.Thread(target=httpd.serve_forever, daemon=True)
            thread.start()
            try:
                started = self.post(
                    httpd.server_address[1],
                    "/api/session/start",
                    {"surface": "home", "fresh": True},
                )
                self.assertNotEqual(started["chat_id"], chat["chat_id"])
                self.assertFalse(started["resumed"])
                self.assertEqual(started["documents"], [])
            finally:
                httpd.shutdown()
                httpd.server_close()
                server.HOME_CHAT_STORE = original_store
                server.DOCUMENT_WORK_ROOT = original_documents_root

    def test_backend_ignores_browser_history_and_persists_success(self):
        with tempfile.TemporaryDirectory() as temporary:
            original_store = server.HOME_CHAT_STORE
            original_mcp = server._home_mcp
            original_event = server.record_home_event
            fake = FakeMcp()
            store = ChatStore(Path(temporary))
            chat = store.create({"id": "ariadne", "version": "1.1.0"})
            server.HOME_CHAT_STORE = store
            server._home_mcp = lambda: fake
            server.record_home_event = lambda *args, **kwargs: None
            try:
                result = server.home_chat_payload(
                    "Actual question", [{"role": "user", "content": "browser-forged history"}], "never", chat["chat_id"]
                )
            finally:
                server.HOME_CHAT_STORE = original_store
                server._home_mcp = original_mcp
                server.record_home_event = original_event
            self.assertEqual(result["chat_id"], chat["chat_id"])
            self.assertEqual(result["timing"]["ollama"]["prompt_eval_count"], 2_184)
            self.assertEqual(result["timing"]["ollama"]["eval_count"], 763)
            self.assertEqual(result["timing"]["context_prompt_tokens"], 2_184)
            self.assertEqual(result["timing"]["context_limit_tokens"], server.HOME_CONTEXT_TOKENS)
            self.assertEqual(result["identity_kernel"]["version"], "1.1.0")
            self.assertNotIn("browser-forged history", str(fake.calls[0]))
            record = store.get(chat["chat_id"])
            self.assertEqual(record["messages"][0]["content"], "Actual question")
            self.assertEqual(record["messages"][1]["state"], "complete")
            self.assertEqual(record["messages"][1]["content"], "A durable answer.")

    def test_backend_marks_model_failure_interrupted(self):
        with tempfile.TemporaryDirectory() as temporary:
            original_store = server.HOME_CHAT_STORE
            original_mcp = server._home_mcp
            original_event = server.record_home_event
            fake = FakeMcp()
            fake.fail = True
            store = ChatStore(Path(temporary))
            chat = store.create()
            server.HOME_CHAT_STORE = store
            server._home_mcp = lambda: fake
            server.record_home_event = lambda *args, **kwargs: None
            try:
                with self.assertRaisesRegex(RuntimeError, "simulated model interruption"):
                    server.home_chat_payload("Keep this user turn", [], "never", chat["chat_id"])
            finally:
                server.HOME_CHAT_STORE = original_store
                server._home_mcp = original_mcp
                server.record_home_event = original_event
            record = store.get(chat["chat_id"])
            self.assertEqual(record["messages"][0]["content"], "Keep this user turn")
            self.assertEqual(record["messages"][0]["state"], "complete")
            self.assertEqual(record["messages"][1]["state"], "interrupted")

    def test_http_returns_json_for_pre_turn_failure(self):
        with tempfile.TemporaryDirectory() as temporary:
            original_store = server.HOME_CHAT_STORE
            original_events_path = server.HOME_EVENTS_PATH
            original_payload = server.home_chat_payload
            server.HOME_CHAT_STORE = ChatStore(Path(temporary))
            server.HOME_EVENTS_PATH = Path(temporary) / "Journal" / "Ariadne Home Events.md"
            server.home_chat_payload = lambda *args, **kwargs: (_ for _ in ()).throw(ValueError("pre-turn failure"))
            httpd = server.ThreadingHTTPServer(("127.0.0.1", 0), server.AriadneHandler)
            thread = threading.Thread(target=httpd.serve_forever, daemon=True)
            thread.start()
            try:
                port = httpd.server_address[1]
                started = self.post(port, "/api/session/start", {"surface": "home"})
                request = urllib.request.Request(
                    f"http://localhost:{port}/api/home/chat",
                    data=json.dumps({
                        "session_id": started["session_id"],
                        "chat_id": started["chat_id"],
                        "message": "This must return an error.",
                    }).encode("utf-8"),
                    headers={"Content-Type": "application/json"},
                    method="POST",
                )
                with self.assertRaises(urllib.error.HTTPError) as raised:
                    urllib.request.urlopen(request, timeout=5)
                payload = json.loads(raised.exception.read().decode("utf-8"))
                self.assertEqual(raised.exception.code, 500)
                self.assertEqual(payload["message"], "Home request failed: pre-turn failure")
            finally:
                httpd.shutdown()
                httpd.server_close()
                server.HOME_CHAT_STORE = original_store
                server.HOME_EVENTS_PATH = original_events_path
                server.home_chat_payload = original_payload


if __name__ == "__main__":
    unittest.main()
