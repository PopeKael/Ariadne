"""Knowledge Vault control dispatch tests; no scripts or model calls execute."""
import time
import json
import os
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

import server


class VaultV2ControlTests(unittest.TestCase):
    def test_worker_process_receives_authoritative_control_plane_path(self):
        with patch.object(server.subprocess, "Popen") as popen, \
             patch.object(server, "VAULT_INGESTION_MODEL", "configured-ingest:latest"), \
             patch.object(server, "VAULT_INGESTION_CONTEXT_TOKENS", 32768), \
             patch.object(server, "VAULT_RUNTIME", {**server.VAULT_RUNTIME, "embedding_model": "configured-embed:latest", "embedding_context_tokens": 4096}):
            server._start_process(["worker"], Path(server.ROOT))

        child_environment = popen.call_args.kwargs["env"]
        self.assertEqual(Path(child_environment["ARIADNE_CONTROL_PLANE"]), Path(server.ROOT))
        self.assertTrue((Path(child_environment["ARIADNE_CONTROL_PLANE"]) / "ollama_runtime.py").is_file())
        self.assertEqual(child_environment["ARIADNE_VAULT_INGESTION_MODEL"], "configured-ingest:latest")
        self.assertEqual(child_environment["ARIADNE_VAULT_INGESTION_CONTEXT"], "32768")
        self.assertEqual(child_environment["ARIADNE_EMBEDDING_MODEL"], "configured-embed:latest")
        self.assertEqual(child_environment["ARIADNE_EMBEDDING_CONTEXT"], "4096")

    def test_vault_buttons_dispatch_external_vault_wrappers(self):
        system = server.VAULT_ROOT / "00_System"
        actions = {"ingest": ("Daily-Ingest.ps1", []), "audit_failures": ("Audit-Failed-Ingestion.ps1", []),
                   "embedding_rebuild": ("Build-Embeddings.ps1", ["-Rebuild"]),
                   "embedding_calibrate": ("Build-Embeddings.ps1", ["-Rebuild", "-CalibrateRuntimeProfile"]),
                   "full_rebuild": ("Full-Vault-Rebuild.ps1", []),
                   "regression_tests": ("Run-Rebuild-Tests.ps1", [])}
        page = (Path(__file__).parent / "knowledge-vault.html").read_text(encoding="utf-8")
        for action, (script, arguments) in actions.items():
            with self.subTest(action=action), tempfile.TemporaryDirectory() as temporary, \
                    patch.object(server, "VAULT_JOB_ROOT", Path(temporary)), \
                    patch.object(server.VAULT_STATUS_STORE, "write"), \
                    patch.object(server, "_vault_ingest_recovery", return_value=None), \
                    patch.object(server, "VAULT_SYSTEM", system), \
                    patch.object(server, "VAULT_CODE_SYSTEM", system), \
                    patch.object(server, "VAULT_ROOT", system.parent), \
                    patch.object(server, "JOBS", {}), \
                    patch.object(server, "SESSIONS", {"test": {"last_seen": time.monotonic(), "jobs": set()}}), \
                    patch.object(server.shutil, "which", return_value="powershell.exe"), \
                    patch.object(server, "vault_gpu_entry_preflight", return_value={
                        "ok": True, "ingestion_model": "gpt-oss:20b", "context_tokens": 8192,
                        "_host_model_lease_id": "model", "_host_gpu_lease_id": "gpu",
                        "_gpu_reservation_id": "reservation"}), \
                    patch.object(server, "_acquire_vault_ingestion_gpu", return_value=None), \
                    patch.object(server.threading, "Thread"), \
                    patch.object(server, "_start_process", return_value=Mock()) as start:
                self.assertIn(f'data-vault-action="{action}"', page)
                self.assertEqual(server.VAULT_ACTIONS[action], (script, arguments))
                job_id = server.start_vault_action("test", action)
                command, cwd = start.call_args.args
                self.assertEqual(command[command.index("-File") + 1], str(system / script))
                actual_arguments = command[command.index("-File") + 2:]
                if action in {"ingest", "full_rebuild"}:
                    self.assertEqual(actual_arguments[0], "-ControlFile")
                    self.assertNotIn("-Background", actual_arguments)
                else:
                    self.assertEqual(actual_arguments, arguments)
                self.assertEqual(cwd, system.parent)
                self.assertEqual(server.JOBS[job_id]["action"], action)

    def test_ui_and_wrappers_describe_current_implementations(self):
        page = (Path(__file__).parent / "knowledge-vault.html").read_text(encoding="utf-8")
        self.assertNotIn("rebuild-v1", page)
        system = server.VAULT_ROOT / "00_System"
        self.assertIn("audit_v2_failures.py", (system / "Audit-Failed-Ingestion.ps1").read_text(encoding="utf-8-sig"))
        self.assertIn("full_vault_rebuild.py", (system / "Full-Vault-Rebuild.ps1").read_text(encoding="utf-8-sig"))
        suite = (system / "Run-Rebuild-Tests.ps1").read_text(encoding="utf-8-sig")
        for test in ("test_full_vault_rebuild.py", "test_daily_v2_selection.py", "test_chronology_retrieval.py",
                     "test_embedding_publication.py", "test_vault_v2_operations.py"):
            self.assertIn(test, suite)

    def test_wrappers_forward_dry_run_to_current_implementations(self):
        system = server.VAULT_ROOT / "00_System"
        for script, implementation in (("Daily-Ingest.ps1", "daily_rebuild_ingest.py"),
                                         ("Audit-Failed-Ingestion.ps1", "audit_v2_failures.py"),
                                         ("Build-Embeddings.ps1", "build_embeddings.py"),
                                         ("Full-Vault-Rebuild.ps1", "full_vault_rebuild.py")):
            with self.subTest(script=script):
                source = (system / script).read_text(encoding="utf-8-sig")
                self.assertIn(implementation, source)
                self.assertIn("$DryRun", source)

    def test_compatibility_menu_exits_before_retained_historical_server(self):
        script = (Path(__file__).resolve().parents[1] / "00_System/Start-AriadneControl.ps1").read_text(encoding="utf-8-sig")
        self.assertLess(script.index("Invoke-VaultV2.ps1"), script.index("exit $LASTEXITCODE"))
        self.assertLess(script.index("exit $LASTEXITCODE"), script.index("$MenuPath"))

    def test_standalone_v2_menu_has_all_matching_dispatch_actions(self):
        system = server.VAULT_ROOT / "00_System"
        page = (system / "Ariadne-Control.html").read_text(encoding="utf-8")
        dispatch = (system / "Start-AriadneControl.ps1").read_text(encoding="utf-8-sig")
        self.assertIn("fetch('/run'", page)
        self.assertIn("$Path -ne '/run'", dispatch)
        self.assertNotIn("rebuild-v1", page)
        for action, script in (("ingest", "Daily-Ingest.ps1"), ("audit_failures", "Audit-Failed-Ingestion.ps1"),
                               ("embedding_calibrate", "Build-Embeddings.ps1"),
                               ("embedding_rebuild", "Build-Embeddings.ps1"), ("full_rebuild", "Full-Vault-Rebuild.ps1"),
                               ("regression_tests", "Run-Rebuild-Tests.ps1")):
            self.assertIn(f'data-action="{action}"', page)
            self.assertIn(f"{action} =", dispatch)
            self.assertIn(f"Script = '{script}'", dispatch)


if __name__ == "__main__":
    unittest.main()
