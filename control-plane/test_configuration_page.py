import json
import os
import shutil
import subprocess
import tempfile
import threading
import urllib.request
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import server
from ariadne_config import save_configuration
from inference import InferenceRegistry
from plugin_registry import PluginRecord


class ConfigurationPageTests(unittest.TestCase):
    def test_vault_evidence_does_not_discover_or_load_models(self):
        with tempfile.TemporaryDirectory() as temporary:
            snapshot = self.snapshot(Path(temporary))
            counts = {"catalogue_records": 12, "embedding_documents": 10, "embedding_chunks": 20}
            with patch.object(server, "vault_counts_snapshot", return_value=counts), \
                 patch.object(server, "vault_activity_status", return_value={"last_known_ingest_rebuild": "2026-12-18"}), \
                 patch.object(server, "ollama_catalog", side_effect=AssertionError("model discovery")), \
                 patch.object(server, "ollama_status", side_effect=AssertionError("model status")), \
                 patch.object(server, "model_memory_snapshot", side_effect=AssertionError("GPU discovery")):
                evidence = server.vault_evidence_payload(snapshot)
            self.assertEqual(evidence["vault"]["counts"], counts)
            self.assertEqual(evidence["vault"]["last_known_ingest_rebuild"], "2026-12-18")

    def snapshot(self, root: Path, plugins: dict[str, object] | None = None) -> dict[str, object]:
        vault = root / "Vault"
        (vault / "00_System").mkdir(parents=True)
        storage = {
            "knowledge_vault": str(vault),
            "documents": str(root / "Documents"),
            "images": str(root / "Images"),
            "music": str(root / "Music"),
            "videos": str(root / "Videos"),
            "screenshots": str(root / "Screenshots"),
            "intake_root": str(root / "Downloads"),
        }
        return {
            "path": str(root / "configuration.json"),
            "version": 2,
            "precedence": [],
            "storage": storage,
            "sources": {key: "test" for key in storage},
            "avatar": {"enabled": True, "asset_directory": str(root / "Avatar"), "state_assets": {}},
            "avatar_sources": {},
            "plugins": plugins or {},
        }

    @staticmethod
    def settings_record(plugin_id: str, *, enabled: bool = True) -> PluginRecord:
        manifest = {
            "manifest_version": 1,
            "plugin_id": plugin_id,
            "name": plugin_id.title(),
            "version": "1.0.0",
            "description": "Test plugin",
            "enabled": enabled,
            "capabilities": [],
            "settings": {"available": True, "route": "/configuration", "label": "Configure"},
        }
        return PluginRecord(manifest, "test", f"{plugin_id}/plugin.json", "healthy")

    def test_configuration_payload_is_config_first_and_registry_driven(self):
        with tempfile.TemporaryDirectory() as temporary:
            snapshot = self.snapshot(Path(temporary))
            records = [self.settings_record("disabled-plugin", enabled=False), self.settings_record("enabled-plugin")]
            with patch.object(server.PLUGIN_REGISTRY, "discover", return_value=records), \
                patch.object(server, "vault_counts_snapshot", side_effect=AssertionError("health ran during config load")), \
                patch.object(server, "vault_activity_status", side_effect=AssertionError("health ran during config load")), \
                patch.object(server, "ollama_catalog", side_effect=AssertionError("health ran during config load")), \
                patch.object(server, "ollama_status", side_effect=AssertionError("health ran during config load")), \
                patch.object(server, "model_memory_snapshot", side_effect=AssertionError("health ran during config load")):
                payload = server.configuration_payload(snapshot)

            self.assertEqual(list(payload["plugins"]), ["disabled-plugin", "enabled-plugin"])
            self.assertFalse(payload["plugins"]["disabled-plugin"]["enabled"])
            self.assertIsNone(payload["runtime"])
            self.assertIsNone(payload["vault"])

            with patch.object(server.PLUGIN_REGISTRY, "discover", return_value=[]):
                self.assertEqual(server.configuration_payload(snapshot)["plugins"], {})

    def test_configuration_routes_are_separate_and_helper_asset_is_served(self):
        config_payload = {"ok": True, "config": {}, "plugins": []}
        health_payload = {"ok": True, "runtime": {}, "vault": {}}
        httpd = None
        try:
            httpd = server.ThreadingHTTPServer(("127.0.0.1", 0), server.AriadneHandler)
            threading.Thread(target=httpd.serve_forever, daemon=True).start()
            base = f"http://localhost:{httpd.server_port}"

            def get(path: str):
                with urllib.request.urlopen(base + path, timeout=5) as response:
                    return response.status, response.headers["Content-Type"], response.read()

            with patch.object(server, "_expire_sessions"), \
                patch.object(server, "configuration_payload", return_value=config_payload) as cheap, \
                patch.object(server, "configuration_health_payload", side_effect=AssertionError("health endpoint called by config endpoint")):
                status, content_type, body = get("/api/configuration")
                self.assertEqual(status, 200)
                self.assertIn("application/json", content_type)
                self.assertEqual(json.loads(body), config_payload)
                cheap.assert_called_once_with()

            with patch.object(server, "_expire_sessions"), patch.object(server, "configuration_health_payload", return_value=health_payload):
                status, _, body = get("/api/configuration/health")
                self.assertEqual(status, 200)
                self.assertEqual(json.loads(body), health_payload)

            model_catalogue = {"ok": True, "providers": {"ollama-embedding": {"state": "available", "models": [{"id": "nomic-embed-text", "capabilities": ["embeddings"]}]}}}
            with patch.object(server, "_expire_sessions"), patch.object(server, "inference_model_catalogue", return_value=model_catalogue):
                status, _, body = get("/api/inference/models")
                self.assertEqual(status, 200)
                self.assertEqual(json.loads(body), model_catalogue)

            with patch.object(server, "_expire_sessions"):
                status, content_type, body = get("/configuration-state.js")
                self.assertEqual(status, 200)
                self.assertIn("text/javascript", content_type)
                self.assertIn(b"AriadneCleanupState", body)
        finally:
            if httpd is not None:
                httpd.shutdown()
                httpd.server_close()

    def test_knowledge_vault_plugin_has_a_scoped_configuration_save_route(self):
        httpd = None
        runtime = {"ingestion_model": "gpt-oss:20b", "ingestion_context_tokens": 8192,
                   "ingestion_output_tokens": 2048, "embedding_model": "nomic-embed-text",
                   "embedding_context_tokens": 2048, "temperature": 0}
        try:
            httpd = server.ThreadingHTTPServer(("127.0.0.1", 0), server.AriadneHandler)
            threading.Thread(target=httpd.serve_forever, daemon=True).start()
            url = f"http://127.0.0.1:{httpd.server_port}/api/plugins/knowledge-vault/configuration"
            request = urllib.request.Request(url, data=json.dumps({"vault_runtime": runtime}).encode(),
                                             headers={"Content-Type": "application/json"}, method="POST")
            snapshot = {"path": "test-configuration.json", "revision": "rev-1"}
            with patch.object(server, "save_configuration", return_value={"updated_at": "now"}) as save, \
                 patch.object(server, "apply_runtime_configuration") as apply, \
                 patch.object(server, "configuration_snapshot", return_value=snapshot), \
                 patch.object(server, "configuration_payload", return_value={"config": {}, "plugins": [], "vault_runtime": runtime}):
                with urllib.request.urlopen(request, timeout=5) as response:
                    payload = json.loads(response.read())
            self.assertTrue(payload["persistence"]["verified"])
            self.assertEqual(payload["vault_runtime"], runtime)
            save.assert_called_once_with(vault_runtime=runtime)
            apply.assert_called_once_with()
        finally:
            if httpd is not None:
                httpd.shutdown()
                httpd.server_close()

    def test_configuration_page_uses_dynamic_plugin_mount_and_focused_mode(self):
        html = Path(__file__).with_name("configuration.html").read_text(encoding="utf-8")
        javascript = Path(__file__).with_name("configuration.js").read_text(encoding="utf-8")
        self.assertIn('id="plugin-configuration-sections"', html)
        self.assertIn('id="vault-runtime-settings"', html)
        self.assertIn('id="vault-ingestion-context" type="number" min="8192" max="8192"', html)
        self.assertIn('href="/knowledge-vault">Open Knowledge Vault management', javascript)
        self.assertIn("Local GPT-OSS 20B uses a fixed 8,192-token total context budget", html)
        self.assertNotIn('id="cleanup-enabled"', html)
        self.assertIn("requestedPluginId", javascript)
        self.assertIn("unavailablePluginMarkup", javascript)
        self.assertIn('data-plugin-id="cleanup"', javascript)
        self.assertIn("configuration/health", javascript)
        self.assertIn("/api/plugins/knowledge-vault/configuration", javascript)
        self.assertIn('if (!requestedPluginId)', javascript)
        self.assertIn('id="configuration-dialog"', html)
        vault_html = Path(__file__).with_name("knowledge-vault.html").read_text(encoding="utf-8")
        vault_js = Path(__file__).with_name("vault-workspace.js").read_text(encoding="utf-8")
        self.assertIn('/knowledge-vault#filing-assistant', javascript)
        self.assertNotIn('id="cleanup-preview-run"', javascript)
        for control in ("cleanup-preview-run", "cleanup-apply-run", "cleanup-filing-report"):
            self.assertIn(f'id="{control}"', vault_html)
        self.assertIn("Technical details", vault_html)
        self.assertIn("Array.isArray(payload.results)", vault_js)
        self.assertNotIn("What if", javascript)
        self.assertIn("/api/plugins/cleanup/run", vault_js)
        self.assertIn('trigger: "manual"', vault_js)
        self.assertIn('window.confirm("Run Filing Assistant?', vault_js)
        self.assertIn('id="live-vault-evidence"', vault_html)
        self.assertNotIn('id="core-knowledge"', html)
        self.assertIn("showConfigurationDialog", javascript)
        self.assertIn("pluginSettingsRoute", Path(__file__).with_name("plugin.js").read_text(encoding="utf-8"))
        self.assertIn('class="field-label">Interest name', html)
        self.assertIn('class="field-label">What does this interest mean to Ariadne?', html)
        self.assertIn('id="interest-form-status"', html)
        self.assertIn('id="add-provider-button"', html)
        self.assertIn('id="add-provider-dialog"', html)
        self.assertIn("openai-compatible", javascript)
        self.assertIn("addExternalProvider", javascript)
        self.assertIn("inferenceModelIdentity", javascript)
        self.assertIn('</form>\n      <section class="configuration-card adaptive-management-card">', html)
        self.assertIn("Describe the subject naturally", html)
        self.assertIn('if (!payload.ok || !saved)', javascript)
        self.assertIn('form.reset()', javascript)
        self.assertIn('Interest saved.', javascript)
        self.assertIn('Interest could not be saved:', javascript)
        self.assertIn('button.disabled = true', javascript)
        self.assertIn('ensureInterestVisible', javascript)
        self.assertIn("Core Identity", html)
        self.assertIn("Base Personality / Temperament", html)
        self.assertIn("Voice Preferences", html)

    def test_invalid_configuration_save_leaves_existing_file_unchanged(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            snapshot = self.snapshot(root)
            target = root / "configuration.json"
            save_configuration(storage=snapshot["storage"], path=target)
            before = target.read_bytes()
            with self.assertRaises(ValueError):
                save_configuration(storage={**snapshot["storage"], "knowledge_vault": "relative"}, path=target)
            self.assertEqual(target.read_bytes(), before)

    def test_home_adaptive_uses_persisted_interest_collection(self):
        interest = {"interest_id": "interest-local-ai", "name": "Local AI hardware", "description": "Local inference hardware", "enabled": True}
        fake_client = SimpleNamespace(
            health=lambda: {"ok": True, "state": "healthy", "active_interests": [], "learned_preferences": {}, "semantic": {}, "inference": {}},
            interests=lambda: {"ok": True, "interests": [interest]},
            sources=lambda: {"ok": True, "sources": []},
        )
        with patch.object(server, "SIGNAL_SERVICE_CLIENT", fake_client), \
            patch.object(server, "ollama_status", return_value={"state": "offline"}), \
            patch.object(server, "configuration_snapshot", return_value={"personality": {}}), \
            patch.object(server, "home_identity_kernel_status", return_value={}):
            payload = server.home_adaptive_payload()
        self.assertEqual(payload["interests"], [interest])

    def test_interest_post_route_returns_confirmed_service_record(self):
        interest = {"interest_id": "interest-local-ai", "name": "Local AI hardware", "description": "Local inference hardware", "enabled": True}
        fake_client = SimpleNamespace(upsert_interest=lambda body: {"ok": True, "interest": interest})
        httpd = None
        try:
            httpd = server.ThreadingHTTPServer(("127.0.0.1", 0), server.AriadneHandler)
            threading.Thread(target=httpd.serve_forever, daemon=True).start()
            request = urllib.request.Request(
                f"http://localhost:{httpd.server_port}/api/signals/interests",
                data=json.dumps({"name": interest["name"], "description": interest["description"]}).encode("utf-8"),
                headers={"Content-Type": "application/json"},
                method="POST",
            )
            with patch.object(server, "SIGNAL_SERVICE_CLIENT", fake_client), patch.object(server, "_expire_sessions"):
                with urllib.request.urlopen(request, timeout=5) as response:
                    payload = json.loads(response.read())
            self.assertEqual(payload, {"ok": True, "interest": interest})
        finally:
            if httpd is not None:
                httpd.shutdown()
                httpd.server_close()

    def test_inference_models_endpoint_returns_compatible_coding_models_and_checked_contexts(self):
        tags = {"models": [
            {"name": "qwen2.5-coder:14b", "digest": "d1", "size": 100, "details": {"family": "qwen2"}},
            {"name": "qwen3.5:9b-q4_K_M", "digest": "d2", "size": 200, "details": {"family": "qwen35"}},
            {"name": "phi4:14b", "digest": "d3", "size": 300, "details": {"family": "phi3"}},
            {"name": "gpt-oss:20b", "digest": "d4", "size": 400, "details": {"family": "gptoss"}},
            {"name": "nomic-embed-text:latest", "digest": "d5", "size": 50, "details": {"family": "nomic-bert"}},
        ]}
        shows = {
            "qwen2.5-coder:14b": {"capabilities": ["completion", "tools", "insert"], "model_info": {"qwen2.context_length": 32768}},
            "qwen3.5:9b-q4_K_M": {"capabilities": ["completion", "vision", "tools", "thinking"], "model_info": {"qwen35.context_length": 262144}},
            "phi4:14b": {"capabilities": ["completion"], "model_info": {"phi3.context_length": 16384}},
            "gpt-oss:20b": {"capabilities": ["completion", "tools", "thinking"], "model_info": {"gptoss.context_length": 131072}},
            "nomic-embed-text:latest": {"capabilities": ["embedding"], "model_info": {"nomic-bert.context_length": 2048}},
        }

        class FakeResponse:
            def __init__(self, payload: dict[str, object]):
                self._raw = json.dumps(payload).encode("utf-8")

            def __enter__(self):
                return self

            def __exit__(self, *args):
                return False

            def read(self):
                return self._raw

        real_urlopen = urllib.request.urlopen

        def fake_urlopen(req, timeout=8.0, context=None):
            url = req.full_url if hasattr(req, "full_url") else str(req)
            if url.endswith("/api/tags"):
                return FakeResponse(tags)
            if url.endswith("/api/show"):
                model_name = json.loads(req.data.decode("utf-8"))["model"]
                return FakeResponse(shows[model_name])
            return real_urlopen(req, timeout=timeout)

        httpd = None
        try:
            httpd = server.ThreadingHTTPServer(("127.0.0.1", 0), server.AriadneHandler)
            threading.Thread(target=httpd.serve_forever, daemon=True).start()
            with patch.object(server, "_expire_sessions"), \
                 patch.object(server.urllib.request, "urlopen", side_effect=fake_urlopen), \
                 patch.object(server, "post_json", side_effect=lambda url, payload, timeout=8.0: shows[payload["model"]]), \
                 patch.object(server, "MODEL_INDEX_CACHE_SIGNATURE", None), \
                 patch.object(server, "MODEL_INDEX_CACHE_ROWS", []), \
                 patch.object(server.credential_store, "get_credential", return_value=""):
                with real_urlopen(f"http://127.0.0.1:{httpd.server_port}/api/inference/models", timeout=5) as response:
                    payload = json.loads(response.read().decode("utf-8"))
        finally:
            if httpd is not None:
                httpd.shutdown()
                httpd.server_close()

        self.assertTrue(payload["ok"])
        coding_models = payload["providers"]["ollama-coding"]["models"]
        by_id = {item["id"]: item for item in coding_models}
        self.assertIn("coding", by_id["qwen3.5:9b-q4_K_M"]["capabilities"])
        self.assertIn("coding", by_id["qwen2.5-coder:14b"]["capabilities"])
        self.assertNotIn("coding", by_id["phi4:14b"]["capabilities"])
        self.assertNotIn("coding", by_id["gpt-oss:20b"]["capabilities"])
        self.assertNotIn("coding", by_id["nomic-embed-text"]["capabilities"])
        self.assertEqual([item["context_tokens"] for item in by_id["qwen3.5:9b-q4_K_M"]["checked_contexts"]], [16384, 32768])

    def test_configuration_save_updates_coding_route_and_reloads_registry(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            snapshot = self.snapshot(root)
            target = root / "configuration.json"
            save_configuration(storage=snapshot["storage"], path=target)
            old_values = (
                server.VAULT_ROOT, server.VAULT_SYSTEM, server.VAULT_JOB_ROOT,
                server.HOME_CHAT_STORE, server.INFERENCE_REGISTRY,
            )
            httpd = None
            try:
                with patch.dict(os.environ, {"ARIADNE_CONFIG_PATH": str(target)}, clear=False), \
                     patch.object(server, "_expire_sessions"), \
                     patch.object(server, "ollama_model_capability_details", return_value={"available": False, "capabilities": []}):
                    os.environ.pop("ARIADNE_VAULT_ROOT", None)
                    server.INFERENCE_REGISTRY = InferenceRegistry(target)
                    httpd = server.ThreadingHTTPServer(("127.0.0.1", 0), server.AriadneHandler)
                    threading.Thread(target=httpd.serve_forever, daemon=True).start()
                    base = f"http://127.0.0.1:{httpd.server_port}"
                    body = {
                        "storage": snapshot["storage"],
                        "inference": {
                            "routes": {"coding": "ollama-coding::qwen3.5%3A9b-q4_K_M"},
                            "providers": [item.as_dict() for item in server.INFERENCE_REGISTRY.providers],
                        },
                    }
                    req = urllib.request.Request(
                        base + "/api/configuration",
                        data=json.dumps(body).encode("utf-8"),
                        headers={"Content-Type": "application/json"},
                        method="POST",
                    )
                    with urllib.request.urlopen(req, timeout=5) as response:
                        saved_payload = json.loads(response.read().decode("utf-8"))
                    self.assertTrue(saved_payload["persistence"]["verified"])
                    self.assertEqual(saved_payload["inference"]["routes"]["coding"]["model_id"], "qwen3.5:9b-q4_K_M")
                    self.assertEqual(server.INFERENCE_REGISTRY.route("coding").model_id, "qwen3.5:9b-q4_K_M")
                    persisted = json.loads(target.read_text(encoding="utf-8"))
                    self.assertEqual(persisted["inference"]["routes"]["coding"], "ollama-coding::qwen3.5%3A9b-q4_K_M")
            finally:
                if httpd is not None:
                    httpd.shutdown()
                    httpd.server_close()
                (
                    server.VAULT_ROOT, server.VAULT_SYSTEM, server.VAULT_JOB_ROOT,
                    server.HOME_CHAT_STORE, server.INFERENCE_REGISTRY,
                ) = old_values

    def test_configuration_js_renders_coding_alternatives_and_honours_selection(self):
        node = shutil.which("node") or shutil.which("node.exe")
        if not node:
            self.skipTest("Node.js runtime not found")
        js_path = Path(__file__).with_name("configuration.js")
        # Exercise the workspace factory's implementation without mounting a browser.
        source = js_path.read_text(encoding="utf-8").split("\n", 2)[2].rsplit("\nrefresh();\nreturn {", 1)[0]
        script = f"""
const assert = require('node:assert/strict');
const fs = require('node:fs');
const vm = require('node:vm');
const makeNode = () => ({{
  innerHTML: '', textContent: '', value: '', className: '', hidden: false,
  dataset: {{}}, style: {{}},
  addEventListener() {{}},
  querySelector() {{ return null; }},
  querySelectorAll() {{ return []; }},
  closest() {{ return null; }},
}});
const routesEl = makeNode();
const modelLibraryEl = makeNode();
const sandbox = {{
  scope: {{peek: () => null, remember() {{}}, invalidate() {{}}}},
  window: {{ location: {{ search: '' }}, addEventListener() {{}}, AriadneCleanupState: {{}} }},
  document: {{
    activeElement: null,
    getElementById: () => null,
    querySelector: (sel) => sel === '#inference-routes' ? routesEl : sel === '#model-library' ? modelLibraryEl : null,
    querySelectorAll: () => [],
    addEventListener() {{}},
  }},
  URLSearchParams,
  CSS: {{ escape: (s) => s }},
  fetch: async () => ({{ ok: true, json: async () => ({{ ok: true }}) }}),
  console,
}};
const source = {json.dumps(source)};
vm.runInNewContext(source + `
const providers = [
  {{ provider_id: 'ollama-coding', provider_type: 'ollama', model_id: 'qwen2.5-coder:14b', capabilities: ['coding', 'structured_output'], location: 'desktop', enabled: true, priority: 40 }},
];
const routes = {{
  coding: {{ provider_id: 'ollama-coding', provider_type: 'ollama', model_id: 'qwen2.5-coder:14b', location: 'desktop', route_selection: 'ollama-coding::qwen2.5-coder%3A14b', state: 'Configured' }},
}};
const cataloguePayload = {{
  ok: true,
  providers: {{
    'ollama-coding': {{
      state: 'available',
      models: [
        {{ id: 'qwen2.5-coder:14b', canonical_name: 'qwen2.5-coder:14b', roles: ['Coding', 'Chat'], capabilities: ['chat', 'coding', 'structured_output'], context_max: 32768 }},
        {{ id: 'qwen3.5:9b-q4_K_M', canonical_name: 'qwen3.5:9b-q4_K_M', roles: ['Vision', 'Chat'], capabilities: ['chat', 'coding', 'structured_output', 'vision'], context_max: 262144 }},
        {{ id: 'phi4:14b', canonical_name: 'phi4:14b', roles: ['Chat'], capabilities: ['chat', 'structured_output'], context_max: 16384 }},
      ],
    }},
  }},
  task_contexts: {{ coding: {{ requested_tokens: 32768 }} }},
}};
globalThis.__testRun = async () => {{
  renderInference({{ inference: {{ providers, routes }} }});
  fetch = async (url) => ({{
    ok: true,
    json: async () => url === '/api/inference/models' ? cataloguePayload : {{ ok: true }},
  }});
  await loadInferenceModelCatalogue();
  return {{
    rendered: document.querySelector('#inference-routes').innerHTML,
    unencoded: inferenceModelOptions('coding', {{
      ...routes.coding,
      model_id: 'qwen3.5:9b-q4_K_M',
      route_selection: 'ollama-coding::qwen3.5:9b-q4_K_M',
    }}, ''),
  }};
}};
`, sandbox);
sandbox.__testRun().then(({{ rendered, unencoded }}) => {{
  assert.match(rendered, /value="ollama-coding::qwen2\\.5-coder%3A14b"[^>]*selected/);
  assert.match(rendered, /value="ollama-coding::qwen3\\.5%3A9b-q4_K_M"/);
  assert.doesNotMatch(rendered, /phi4:14b/);
  assert.doesNotMatch(rendered, /not in discovered list/);
  assert.match(unencoded, /value="ollama-coding::qwen3\\.5%3A9b-q4_K_M"[^>]*selected/);
  assert.doesNotMatch(unencoded, /not in discovered list/);
}}).catch(err => {{ console.error(err); process.exit(1); }});
"""
        proc = subprocess.run([str(node)], input=script, capture_output=True, text=True, timeout=15, check=False)
        self.assertEqual(proc.returncode, 0, f"stdout={proc.stdout}\nstderr={proc.stderr}")


if __name__ == "__main__":
    unittest.main()
