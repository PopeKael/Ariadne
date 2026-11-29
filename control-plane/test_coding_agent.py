import http.client
import json
import os
import subprocess
import sys
import tempfile
import threading
import unittest
from contextlib import nullcontext
from http.server import ThreadingHTTPServer
from pathlib import Path
from unittest.mock import patch

if not os.environ.get("ARIADNE_SPEECH_PRIVATE_ROOT"):
    os.environ["ARIADNE_SPEECH_PRIVATE_ROOT"] = str(Path(tempfile.gettempdir()) / f"ariadne-test-speech-{os.getpid()}")

import coding_agent
import server
from activity_state import ActivityStateStream
from coding_agent import (WORKSPACE_ROOT, _extract_test_receipts, _parse_transcript, _qwen_attempt_diagnostics, _shell_execution_receipts,
                          _qwen_process_environment, _resolve_qwen_node, _task_evidence_errors,
                          _within_root, create_context_model_profile, is_coding_intent, run_qwen_code_task)
from home_chat_store import ChatStore
from librarian_events import LibrarianEventStream
from plugin_activity import PluginActivityStream


GUARD_SCRIPT = Path(__file__).resolve().parent / "plugins" / "qwen-code" / "ariadne-qwen-pretool-guard.cjs"


class CodingAgentTests(unittest.TestCase):
    def test_ollama_openai_context_alias_is_derived_and_confirmed(self):
        import io
        responses = [
            {"parameters": "temperature 1"},
            {"models": []},
            {"status": "success"},
            {"parameters": "num_ctx 32768"},
        ]
        requests = []

        def fake_urlopen(request, timeout):
            requests.append(request)
            return io.BytesIO(json.dumps(responses.pop(0)).encode("utf-8"))

        with patch("coding_agent.urlopen", side_effect=fake_urlopen):
            alias, created = create_context_model_profile(
                "configured-coder-model", 32_768, "http://127.0.0.1:11434"
            )
        self.assertTrue(created)
        self.assertIn("-ctx32768", alias)
        create_body = json.loads(requests[2].data)
        self.assertEqual(create_body["from"], "configured-coder-model")
        self.assertEqual(create_body["parameters"]["num_ctx"], 32_768)
        self.assertEqual(requests[1].method, "GET")

    def test_qwen_runtime_resolves_pinned_node_and_adds_it_to_child_path(self):
        with patch("coding_agent.shutil.which", return_value=None):
            node = _resolve_qwen_node()
            environment = _qwen_process_environment()
        self.assertTrue(node.is_file())
        self.assertIn(str(node.parent), environment["PATH"].split(";"))

    def test_qwen_child_does_not_inherit_codex_session_or_cloud_credentials(self):
        with patch("coding_agent.shutil.which", return_value=None), patch.dict(
            "coding_agent.os.environ",
            {"CODEX_THREAD_ID": "parent-thread", "CODEX_APP_TOOLS_PIPE_PATH": "parent-pipe",
             "OPENAI_API_KEY": "parent-secret", "PATH": "C:\\Windows\\System32"},
            clear=True,
        ):
            environment = _qwen_process_environment()
        self.assertFalse(any(name.upper().startswith(("CODEX_", "OPENAI_")) for name in environment))

    def test_chat_intent_detects_code_work_without_tool_name(self):
        self.assertTrue(is_coding_intent("Please fix the broken Python program and run its tests."))
        self.assertTrue(is_coding_intent("Can you write a Python script to rename these files?"))
        self.assertTrue(is_coding_intent("Add validation to invoice.py."))
        self.assertFalse(is_coding_intent("What does a Python program do?"))
        self.assertFalse(is_coding_intent("Okay, Ariadne. They tell me you can write code now."))
        self.assertFalse(is_coding_intent("Can you write code now?"))
        self.assertFalse(is_coding_intent("So what did you write?"))

    def test_workspace_must_remain_inside_configured_lab_root(self):
        child = WORKSPACE_ROOT / "coding-agent-test"
        self.assertTrue(_within_root(child, WORKSPACE_ROOT))
        self.assertFalse(_within_root(WORKSPACE_ROOT.parent / "outside", WORKSPACE_ROOT))

    def test_qwen_json_transcript_returns_tool_and_test_evidence(self):
        transcript = [
            {"type": "assistant", "message": {"content": [
                {"type": "text", "text": "I added the function and am checking it."},
                {"type": "tool_use", "id": "tool-1", "name": "run_shell_command",
                 "input": {"command": "python -m unittest"}},
            ]}},
            {"type": "user", "message": {"content": [
                {"type": "tool_result", "tool_use_id": "tool-1", "is_error": False,
                 "content": "Ran 2 tests in 0.01s\nOK\nExit code: 0"},
            ]}},
            {"type": "result", "is_error": False, "result": "Both tests passed.",
             "usage": {"input_tokens": 120, "output_tokens": 25},
             "modelUsage": {"ariadne-qwen-code:9b-32k": {"inputTokens": 120, "outputTokens": 25}}},
        ]
        summary, calls, tests, errors, model_calls, usage, model_usage, final_error = _parse_transcript(
            json.dumps(transcript), "", 0
        )
        self.assertEqual(summary, "I added the function and am checking it.\nBoth tests passed.")
        self.assertEqual(model_calls, 1)
        self.assertEqual(calls[0]["name"], "run_shell_command")
        self.assertEqual(tests[0]["result"], "passed")
        self.assertEqual(errors, [])
        self.assertFalse(final_error)
        self.assertEqual(usage["input_tokens"], 120)
        self.assertIn("ariadne-qwen-code:9b-32k", model_usage)

    def test_shell_receipt_captures_program_output_and_exit_status(self):
        receipt = _shell_execution_receipts([{
            "name": "run_shell_command",
            "input": {"command": "python hello.py"},
            "result": "Hello from Ariadne\nExit code: 0",
            "is_error": False,
        }])[0]
        self.assertEqual(receipt["result"], "passed")
        self.assertEqual(receipt["exit_code"], 0)
        self.assertIn("Hello from Ariadne", receipt["output"])

    def test_change_and_verification_requests_fail_without_receipts(self):
        errors = _task_evidence_errors("Create hello.py and run it to verify output", [], [], [])
        self.assertEqual(len(errors), 2)
        errors = _task_evidence_errors(
            "Create hello.py and run it to verify output", ["hello.py"], [],
            [{"command": "python hello.py", "result": "passed", "exit_code": 0}],
        )
        self.assertEqual(errors, [])

    def test_self_corrected_failing_test_passes_while_unresolved_failure_fails(self):
        ws = r"C:\ws\proj"
        resolved_errors = _task_evidence_errors(
            "Fix calc.py and run tests",
            ["calc.py"],
            [
                {"command": "python.exe verify.py", "result": "failed", "exit_code": None, "output": "Directory must be an absolute path."},
                {"command": r'"python.exe" "C:\ws\proj\verify.py"', "result": "passed", "exit_code": 0, "output": "PASS"},
                {"command": "node --check test_timer.js && node test_timer.js", "result": "failed", "exit_code": 1, "output": "fail"},
                {"command": r'"C:\Program Files\nodejs\node.exe" --check test_timer.js && "C:\Program Files\nodejs\node.exe" test_timer.js', "result": "passed", "exit_code": 0, "output": "ok"},
            ],
            [{"command": r'"C:\Program Files\nodejs\node.exe" test_timer.js', "result": "passed", "exit_code": 0}],
            workspace=ws,
        )
        self.assertEqual(resolved_errors, [])
        unresolved_errors = _task_evidence_errors(
            "Fix calc.py and run tests",
            ["calc.py"],
            [
                {"command": "node test_a.js", "result": "failed", "exit_code": 1, "output": "AssertionError"},
                {"command": "node test_b.js", "result": "passed", "exit_code": 0, "output": "OK"},
            ],
            [{"command": "node test_b.js", "result": "passed", "exit_code": 0}],
            workspace=ws,
        )
        self.assertEqual(unresolved_errors, ["One or more verification test commands failed."])
        read_verify_errors = _task_evidence_errors(
            "Create a file named greeting.txt containing exactly 'Hello' and inspect it with read_file to verify its contents.",
            ["greeting.txt"],
            [],
            [],
            tool_calls=[{"name": "read_file", "input": {"file_path": r"C:\ws\proj\greeting.txt"}, "is_error": False, "result": "Hello"}],
            workspace=ws,
        )
        self.assertEqual(read_verify_errors, [])
        missing_read_errors = _task_evidence_errors(
            "Create a file named greeting.txt containing exactly 'Hello' and inspect it with read_file to verify its contents.",
            ["greeting.txt"],
            [],
            [],
            tool_calls=[],
            workspace=ws,
        )
        self.assertEqual(len(missing_read_errors), 1)

    def test_repeated_unrecovered_guard_rejections_are_verification_gaps(self):
        rejection = "Qwen Code tool rejected: use the absolute workspace path."
        repeated = [
            {"name": "read_file", "input": {"file_path": "src/app.js"}, "result": rejection, "is_error": True},
            {"name": "read_file", "input": {"file_path": "src/app.js"}, "result": rejection, "is_error": True},
        ]
        errors = coding_agent._unresolved_tool_rejection_errors(repeated)
        self.assertEqual(len(errors), 1)
        self.assertIn("repeated read_file tool rejections", errors[0])
        self.assertEqual(coding_agent._unresolved_tool_rejection_errors(repeated + [
            {"name": "read_file", "input": {"file_path": r"C:\\workspace\\src\\app.js"}, "result": "file contents", "is_error": False},
        ]), [])
        self.assertEqual(coding_agent._unresolved_tool_rejection_errors([repeated[0]]), [])

    def test_qwen_attempt_diagnostics_record_shapes_and_outcomes_without_content(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            runtime = Path(tmpdir)
            (runtime / "ollama-api-boundary.jsonl").write_text("\n".join([
                json.dumps({"event": "request", "request_id": "r1", "max_tokens": 4000, "tool_count": 6, "message_count": 2}),
                json.dumps({"event": "response", "request_id": "r1", "status": 200}),
            ]) + "\n", encoding="utf-8")
            stdout = "\n".join([
                json.dumps({"type": "system", "subtype": "retry", "data": {"discardedToolCalls": 0}}),
                json.dumps({"type": "assistant", "message": {"content": [{"type": "tool_use", "name": "glob"}]}}),
                json.dumps({"type": "result", "is_error": False}),
            ])
            diag = _qwen_attempt_diagnostics(runtime, stdout, "")
            self.assertEqual(diag["ollama_requests"], 1)
            self.assertEqual(diag["http_status_counts"], {"200": 1})
            self.assertEqual(diag["qwen_retry_events"], 1)
            self.assertEqual(diag["native_tool_calls"], 1)
            saved = json.loads((runtime / "ariadne-harness-diagnostics.jsonl").read_text(encoding="utf-8"))
            self.assertNotIn("prompt", saved)
            self.assertNotIn("response", saved)

    def test_expire_sessions_preserves_active_processing_session(self):
        with server.SESSION_LOCK:
            old_sessions = dict(server.SESSIONS)
            server.SESSIONS.clear()
            server.SESSIONS["busy-s"] = {"last_seen": 0.0, "processing": True, "jobs": set(), "used_ollama": True}
            server.SESSIONS["idle-s"] = {"last_seen": 0.0, "processing": False, "jobs": set(), "used_ollama": False}
        try:
            with patch.object(server, "_close_session") as close_mock:
                server._expire_sessions()
            close_mock.assert_called_once_with("idle-s")
        finally:
            with server.SESSION_LOCK:
                server.SESSIONS.clear()
                server.SESSIONS.update(old_sessions)

    def test_stream_client_disconnected_detects_peer_close(self):
        import socket
        left, right = socket.socketpair()
        try:
            self.assertFalse(server._stream_client_disconnected(left))
            right.close()
            self.assertTrue(server._stream_client_disconnected(left))
        finally:
            left.close()

    def test_cli_result_error_is_not_reported_as_success(self):
        transcript = [{"type": "result", "is_error": True, "error": "model stopped early"}]
        _, _, _, errors, _, _, _, final_error = _parse_transcript(json.dumps(transcript), "", 0)
        self.assertTrue(final_error)
        self.assertIn("model stopped early", errors[0])

    def test_non_json_cli_output_returns_consistent_failure_evidence(self):
        summary, calls, tests, errors, model_calls, usage, model_usage, final_error = _parse_transcript(
            "plain CLI failure", "diagnostic", 1
        )
        self.assertEqual(summary, "plain CLI failure")
        self.assertEqual((calls, tests, model_calls, usage, model_usage, final_error), ([], [], 0, {}, {}, False))
        self.assertIn("diagnostic", errors[0])

    def test_zero_exit_without_final_result_event_is_not_success_evidence(self):
        _, _, _, errors, _, _, _, final_error = _parse_transcript(
            json.dumps([{"type": "assistant", "message": {"content": [
                {"type": "text", "text": "I will inspect the workspace."}
            ]}}]), "", 0
        )
        self.assertTrue(final_error)
        self.assertIn("without emitting its final result event", errors[-1])

    def test_chat_intent_detects_markdown_headings_and_multi_line_specs(self):
        prompt = (
            "# Coding Challenge: Little Wanderers\n\n"
            "Build a complete, playable browser-based puzzle game inspired by Lemmings in a local project directory.\n"
            "- Design cleanly\n"
            "- Verify level solvability\n"
        )
        self.assertTrue(is_coding_intent(prompt))
        self.assertTrue(is_coding_intent("## Web App\nCreate a standalone calculator with HTML, CSS, and JavaScript."))
        self.assertFalse(is_coding_intent("# Coding Challenge Discussion\nWhat is a coding challenge good for?"))

    def test_shell_exit_code_in_result_display_classifies_failed_and_passed_tests(self):
        receipts = _extract_test_receipts([
            {
                "name": "run_shell_command",
                "input": {"command": "node test_solver.js"},
                "result": "Ran simulation check",
                "resultDisplay": {"exitCode": 1, "output": "AssertionError: exit not reached"},
                "is_error": False,
            },
            {
                "name": "run_shell_command",
                "input": {"command": "node test_solver.js"},
                "result": "Ran simulation check",
                "resultDisplay": {"exitCode": 0, "output": "All levels solved"},
                "is_error": False,
            },
        ])
        self.assertEqual([item["result"] for item in receipts], ["failed", "passed"])
        self.assertEqual([item["exit_code"] for item in receipts], [1, 0])

    def test_pretool_guard_allows_workspace_tools_and_blocks_escapes(self):
        node = str(_resolve_qwen_node())
        with tempfile.TemporaryDirectory() as tmp:
            workspace = Path(tmp) / "ws"
            workspace.mkdir()
            (workspace / "package.json").write_text('{"name":"demo","scripts":{"test":"node t.js"}}', encoding="utf-8")

            def check(tool_name, tool_input, cwd=None):
                payload = {"tool_name": tool_name, "tool_input": tool_input, "cwd": str(cwd or workspace)}
                completed = subprocess.run(
                    [node, str(GUARD_SCRIPT), str(workspace)],
                    input=json.dumps(payload), text=True, capture_output=True, check=True,
                )
                return json.loads(completed.stdout)["hookSpecificOutput"]["permissionDecision"]

            self.assertEqual(check("write_file", {"file_path": str(workspace / "app.py"), "content": "x=1"}), "allow")
            self.assertEqual(check("edit", {"file_path": str(workspace / "src" / "a.js")}), "allow")
            self.assertEqual(check("list_directory", {"dir_path": "."}), "allow")
            self.assertEqual(check("run_shell_command", {"command": "python -m unittest discover -v"}), "allow")
            self.assertEqual(check("run_shell_command", {"command": "node --check game.js && node test.js"}), "allow")
            self.assertEqual(check("run_shell_command", {"command": "npm test"}), "allow")

            self.assertEqual(check("read_file", {"file_path": str(Path(tmp) / "secret.txt")}), "deny")
            self.assertEqual(check("list_directory", {"path": ".."}), "deny")
            self.assertEqual(check("run_shell_command", {"command": "python -c \"print(1)\""}), "deny")
            self.assertEqual(check("run_shell_command", {"command": "node -e \"console.log(1)\""}), "deny")
            self.assertEqual(check("run_shell_command", {"command": "node test.js > ../out.txt"}), "deny")
            self.assertEqual(check("run_shell_command", {"command": "powershell -Command Get-Process"}), "deny")

    def test_run_qwen_code_task_writes_running_state_and_enforces_idle_watchdog(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            ws_root = root / "workspaces"
            res_root = ws_root / ".ariadne-results"
            ev_root = root / "runs"
            sess_root = root / "sessions"
            launcher = root / "launcher.ps1"
            launcher.write_text("# stub", encoding="utf-8")

            seen_running = []

            class FakeProc:
                def __init__(self, stdout_text):
                    import io
                    self.pid = 4242
                    self.stdout = io.StringIO(stdout_text)
                    self.stderr = io.StringIO("")
                def poll(self):
                    return 0
                def wait(self):
                    return 0

            def fake_popen(cmd, **kwargs):
                run_id = cmd[cmd.index("-RunId") + 1]
                running = json.loads((res_root / f"{run_id}.json").read_text(encoding="utf-8"))
                seen_running.append(running["status"])
                ws = Path(running["workspace"])
                (ws / "hello.py").write_text("print('hi')\n", encoding="utf-8")
                transcript = [
                    {"type": "assistant", "message": {"content": [
                        {"type": "tool_use", "id": "t1", "name": "run_shell_command", "input": {"command": "python hello.py"}},
                    ]}},
                    {"type": "user", "message": {"content": [
                        {"type": "tool_result", "tool_use_id": "t1", "is_error": False, "content": "hi\nExit code: 0"},
                    ]}},
                    {"type": "result", "is_error": False, "result": "Created and ran hello.py."},
                ]
                return FakeProc(json.dumps(transcript))

            with patch.multiple(
                coding_agent,
                WORKSPACE_ROOT=ws_root,
                RESULT_ROOT=res_root,
                EVIDENCE_ROOT=ev_root,
                QWEN_SESSION_ROOT=sess_root,
                LAUNCHER=launcher,
            ), patch.object(
                coding_agent, "_resolve_qwen_node",
                return_value=Path(r"F:\AI\Ariadne-Agent-Worker\extensions\hermes-agent-pilot-profile\tools\node-v24.14.1-win-x64\node.exe"),
            ), patch("coding_agent.subprocess.Popen", side_effect=fake_popen):
                result = run_qwen_code_task(
                    "Write hello.py and run it",
                    resource_admission=lambda: nullcontext(),
                    chat_id="chat-1", turn_id="turn-1",
                )
            self.assertEqual(seen_running, ["RUNNING"])
            self.assertEqual(
                result["status"],
                "SUCCESS",
                f"errors={result.get('errors')} exit={result.get('exit_code')} summary={result.get('summary')}",
            )
            self.assertEqual(result["chat_id"], "chat-1")
            self.assertEqual(result["turn_id"], "turn-1")
            self.assertEqual(result["changed_files"], ["hello.py"])
            saved = json.loads((ev_root / f"{result['run_id']}.json").read_text(encoding="utf-8"))
            self.assertEqual(saved["status"], "SUCCESS")

            class HungProc:
                def __init__(self):
                    import io
                    self.pid = 4343
                    self.stdout = io.StringIO("")
                    self.stderr = io.StringIO("")
                    self.killed = False
                def poll(self):
                    return 1 if self.killed else None
                def wait(self):
                    return 1

            hung = HungProc()
            with patch.multiple(
                coding_agent,
                WORKSPACE_ROOT=ws_root,
                RESULT_ROOT=res_root,
                EVIDENCE_ROOT=ev_root,
                QWEN_SESSION_ROOT=sess_root,
                LAUNCHER=launcher,
                DEFAULT_IDLE_WATCHDOG_SECONDS=0.05,
                PROCESS_POLL_INTERVAL_SECONDS=0.02,
            ), patch.object(
                coding_agent, "_resolve_qwen_node",
                return_value=Path(r"F:\AI\Ariadne-Agent-Worker\extensions\hermes-agent-pilot-profile\tools\node-v24.14.1-win-x64\node.exe"),
            ), patch("coding_agent.subprocess.Popen", return_value=hung), \
               patch.object(coding_agent, "_stop_child_tree", side_effect=lambda proc: setattr(proc, "killed", True)):
                timed_out = run_qwen_code_task(
                    "Hang until idle watchdog fires",
                    resource_admission=lambda: nullcontext(),
                )
                cancelled_run = run_qwen_code_task(
                    "Create maze.py and test it",
                    resource_admission=lambda: nullcontext(),
                    cancel_requested=lambda: True,
                )
            self.assertEqual(timed_out["status"], "FAILED")
            self.assertTrue(hung.killed)
            self.assertIn("IDLE_WATCHDOG", timed_out["child_diagnostics"]["stderr_tail"])
            self.assertEqual(cancelled_run["status"], "CANCELLED")
            self.assertTrue(cancelled_run["cancelled"])

    def test_coding_context_workspace_reuses_chat_workspace_unless_reset(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            store = ChatStore(root)
            ws = root / "chat-ws"
            ws.mkdir()
            chat = store.create()
            turn_id, _ = store.begin_turn(chat["chat_id"], "Create app.py", "Qwen Code", {})
            store.complete_turn(
                chat["chat_id"], turn_id, "Done.", model="Qwen Code", used_vault=False,
                sources=[], retrieval={"route": "coding-agent", "workspace": str(ws)},
                timing={}, identity_kernel={},
            )
            with patch.object(server, "HOME_CHAT_STORE", store):
                self.assertEqual(server._coding_context_workspace(chat["chat_id"], "Fix the bug in app.py", {}), str(ws))
                self.assertIsNone(server._coding_context_workspace(chat["chat_id"], "Create a new project from scratch", {}))

    def test_home_chat_payload_routes_explicit_coding_agent_tool_selection(self):
        captured = {}
        def fake_coding_payload(query, chat_id, on_event, options):
            captured["query"] = query
            captured["chat_id"] = chat_id
            return {"ok": True, "answer": "Routed to coding agent"}

        with patch.object(server, "is_coding_intent", return_value=False), \
             patch.object(server.hermes_pilot, "enabled", return_value=False), \
             patch.object(server, "_home_coding_chat_payload", side_effect=fake_coding_payload):
            result = server.home_chat_payload("Help with this.", [], "all", chat_id="c1", tool_ids=["coding-agent"])
        self.assertEqual(result["answer"], "Routed to coding agent")
        self.assertEqual(captured, {"query": "Help with this.", "chat_id": "c1"})

    def test_resolve_default_coding_model_prefers_fitted_local_model_and_honors_overrides(self):
        home_route = type("R", (), {"model_id": "qwen3.5:9b-q4_K_M", "provider_type": "ollama", "location": "desktop"})()
        with patch.dict(server.INFERENCE_REGISTRY.routes, {}, clear=True), \
             patch.dict("os.environ", {"ARIADNE_CODING_MODEL": ""}, clear=False), \
             patch.object(server, "ollama_catalog", return_value={"models": [{"name": "gemma4:12b"}, {"name": "qwen3.5:9b-q4_K_M"}]}):
            self.assertEqual(server._resolve_default_coding_model(home_route, True), "qwen3.5:9b-q4_K_M")
        with patch.dict(server.INFERENCE_REGISTRY.routes, {}, clear=True), \
             patch.dict("os.environ", {"ARIADNE_CODING_MODEL": ""}, clear=False), \
             patch.object(server, "ollama_catalog", return_value={"models": [{"name": "qwen3.5:9b-q4_K_M"}]}):
            self.assertEqual(server._resolve_default_coding_model(home_route, False), "qwen3.5:9b-q4_K_M")
        with patch.dict(server.INFERENCE_REGISTRY.routes, {}, clear=True), \
             patch.dict("os.environ", {"ARIADNE_CODING_MODEL": "gemma4:12b"}, clear=False):
            self.assertEqual(server._resolve_default_coding_model(home_route, True), "gemma4:12b")

    def test_coding_execution_paths_honour_saved_coding_route_and_aliases(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            cfg_path = root / "configuration.json"
            from inference import InferenceRegistry, default_providers
            cfg_path.write_text(json.dumps({"inference": {
                "routes": {"coding": "ollama-coding::qwen3.5%3A9b-q4_K_M", "home_chat": "ollama-desktop"},
                "providers": [item.as_dict() for item in default_providers()],
            }}), encoding="utf-8")
            registry = InferenceRegistry(cfg_path)
            captured = []

            def fake_qwen_run(task, *, workspace=None, model="", context_tokens=32768,
                              constraints=None, resource_admission=None, progress=None,
                              cancel_requested=None, chat_id=None, turn_id=None):
                captured.append({"model": model, "context_tokens": context_tokens})
                return {
                    "run_id": "11111111111111111111111111111111", "status": "SUCCESS",
                    "workspace": str(root / "ws"), "model": model, "context_tokens": context_tokens,
                    "changed_files": ["app.py"], "tests": [], "executions": [{"result": "passed", "exit_code": 0}],
                    "errors": [], "summary": "Done.", "exit_code": 0, "cancelled": False,
                }

            httpd = ThreadingHTTPServer(("127.0.0.1", 0), server.AriadneHandler)
            threading.Thread(target=httpd.serve_forever, daemon=True).start()
            try:
                with patch.object(server, "INFERENCE_REGISTRY", registry), \
                     patch.object(server, "ollama_catalog", return_value={"available": True, "models": [{"name": "qwen3.5:9b-q4_K_M"}]}), \
                     patch.object(server, "_ollama_model_index", return_value=[]), \
                     patch.object(server, "ollama_model_capability_details", return_value={"available": True, "context_max": 262144}), \
                     patch.object(server, "create_context_model_profile", side_effect=lambda m, c, u: (m, False)), \
                     patch.object(server, "_coding_resource_admission", return_value=nullcontext()), \
                     patch.object(server, "host_acquire_model_lease", return_value="session-lease"), \
                     patch.object(server, "host_release_model_lease"), \
                     patch.object(server, "run_qwen_code_task", side_effect=fake_qwen_run):
                    self.assertEqual(server._resolve_default_coding_model(registry.route("home_chat"), True), "qwen3.5:9b-q4_K_M")
                    conn = http.client.HTTPConnection("127.0.0.1", httpd.server_port, timeout=10)
                    conn.request("POST", "/api/session/start", body=json.dumps({}), headers={"Content-Type": "application/json"})
                    session_payload = json.loads(conn.getresponse().read().decode("utf-8"))
                    conn.request("POST", "/api/coding-agent/run", body=json.dumps({"session_id": session_payload["session_id"], "task": "Create app.py"}), headers={"Content-Type": "application/json"})
                    resp = conn.getresponse()
                    payload = json.loads(resp.read().decode("utf-8"))
                    conn.close()
                    self.assertEqual(resp.status, 200, payload)
                    self.assertEqual(payload["result"]["model"], "qwen3.5:9b-q4_K_M")
                    self.assertEqual(captured[-1]["model"], "qwen3.5:9b-q4_K_M")
            finally:
                httpd.shutdown()
                httpd.server_close()

        # Verify canonical alias resolution for multi-tag Ollama models.
        index = [{"canonical_name": "qwen3.8-27b-ud-iq3-xxs", "runtime_model": "qwen3.8-27b-ud-iq3-xxs:ctx32k",
                  "installed_names": ["qwen3.8-27b-ud-iq3-xxs:ctx32k", "qwen3.8-27b-ud-iq3-xxs:latest"], "aliases": []}]
        with patch.object(server, "ollama_catalog", return_value={"available": True, "models": [{"name": "qwen3.8-27b-ud-iq3-xxs:ctx32k"}, {"name": "qwen3.8-27b-ud-iq3-xxs:latest"}]}), \
             patch.object(server, "_ollama_model_index", return_value=index):
            self.assertEqual(server._resolve_coding_runtime_model("qwen3.8-27b-ud-iq3-xxs"), "qwen3.8-27b-ud-iq3-xxs:ctx32k")

    def test_http_chat_stream_preview_csp_workspace_and_multiturn_reuse(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            ws_root = root / "workspaces"
            res_root = ws_root / ".ariadne-results"
            ev_root = root / "runs"
            sess_root = root / "sessions"
            launcher = root / "launcher.ps1"
            launcher.write_text("# stub", encoding="utf-8")

            store = ChatStore(root)
            events = LibrarianEventStream(root / "librarian-events.jsonl")
            plugin_activity = PluginActivityStream(root / "plugin-activity.jsonl")
            activity_stream = ActivityStateStream(emit_avatar_state=lambda *args: None)

            class NoopStream:
                def emit(self, *args, **kwargs):
                    return None

            seen_workspaces = []
            lease_events = []

            def fake_release_idle(*, force=False):
                lease_events.append(("release_idle", force))
                return {"unloaded": [], "available": True, "detail": "ok"}

            from contextlib import contextmanager

            @contextmanager
            def fake_ai_gpu_admission():
                lease_events.append(("enter_ai_gpu_admission", None))
                try:
                    yield
                finally:
                    lease_events.append(("exit_ai_gpu_admission", None))

            def fake_qwen_run(task, *, workspace=None, model="", context_tokens=32768,
                              constraints=None, resource_admission=None, progress=None,
                              cancel_requested=None, chat_id=None, turn_id=None):
                run_id = "11111111111111111111111111111111" if not seen_workspaces else "22222222222222222222222222222222"
                ws = Path(workspace) if workspace else (ws_root / f"chat-{run_id}")
                ws.mkdir(parents=True, exist_ok=True)
                seen_workspaces.append(str(ws))
                if progress:
                    progress("started", json.dumps({"run_id": run_id, "workspace": str(ws), "model": model, "context_tokens": context_tokens}))
                    progress("running", f"Working in {ws.name}")
                    progress("output", json.dumps({"stream": "stdout", "line": "{\"type\":\"assistant\"}"}))
                with resource_admission():
                    (ws / "index.html").write_text(
                        '<!doctype html><html><head><link rel="stylesheet" href="styles.css"></head>'
                        '<body><canvas id="c"></canvas><script src="game.js"></script></body></html>',
                        encoding="utf-8",
                    )
                    (ws / "styles.css").write_text("body { background: #111; }\n", encoding="utf-8")
                    (ws / "game.js").write_text("window.__gameLoaded = true;\n", encoding="utf-8")
                record = {
                    "run_id": run_id, "chat_id": chat_id or "", "turn_id": turn_id or "",
                    "status": "SUCCESS", "workspace": str(ws), "model": model, "context_tokens": context_tokens,
                    "changed_files": ["game.js", "index.html", "styles.css"],
                    "tests": [{"command": "node --check game.js", "result": "passed", "exit_code": 0, "output": "OK"}],
                    "executions": [{"command": "node verify.cjs", "result": "passed", "exit_code": 0, "output": "OK"}],
                    "elapsed_time_seconds": 0.25, "tool_call_count": 4,
                    "model_calls": 2, "errors": [], "summary": "Built and verified game.",
                    "exit_code": 0, "cancelled": False, "host_admission": "Rust Host lease",
                }
                coding_agent._write_json_record(res_root / f"{run_id}.json", record)
                coding_agent._write_json_record(ev_root / f"{run_id}.json", record)
                with coding_agent._RUN_LOCK:
                    coding_agent._RUN_WORKSPACES[run_id] = ws
                    coding_agent._RUN_RESULTS[run_id] = record
                return record

            httpd = ThreadingHTTPServer(("127.0.0.1", 0), server.AriadneHandler)
            worker = threading.Thread(target=httpd.serve_forever, daemon=True)
            worker.start()
            try:
                with patch.multiple(
                    coding_agent, WORKSPACE_ROOT=ws_root, RESULT_ROOT=res_root,
                    EVIDENCE_ROOT=ev_root, QWEN_SESSION_ROOT=sess_root, LAUNCHER=launcher,
                ), patch.multiple(
                    server,
                    HOME_CHAT_STORE=store,
                    DOCUMENT_WORK_ROOT=root / "docs",
                    LIBRARIAN_EVENT_STREAM=events,
                    PLUGIN_ACTIVITY_STREAM=plugin_activity,
                    HOME_ACTIVITY_STREAM=activity_stream,
                    CORE_INTERACTION_STREAM=NoopStream(),
                ), patch.object(server, "record_home_event"), \
                   patch.object(server, "ai_gpu_admission", side_effect=fake_ai_gpu_admission), \
                   patch.object(server, "release_idle_ollama_models", side_effect=fake_release_idle), \
                   patch.object(server, "host_gpu_lease", return_value=nullcontext("gpu-lease")), \
                   patch.object(server, "inference_lease", return_value=nullcontext()), \
                   patch.object(server, "host_acquire_model_lease", return_value="session-lease"), \
                   patch.object(server, "host_release_model_lease"), \
                   patch.object(server, "_context_for_model", return_value=32_768), \
                   patch.object(server, "create_context_model_profile", return_value=("ariadne-agent-test-ctx32768", False)), \
                   patch.object(server, "host_unload_model", return_value={"ok": True}) as unload_mock, \
                   patch.object(server, "run_qwen_code_task", side_effect=fake_qwen_run), \
                   patch.object(server.hermes_pilot, "enabled", return_value=False):

                    def post_json(path, payload):
                        conn = http.client.HTTPConnection("127.0.0.1", httpd.server_port, timeout=10)
                        body = json.dumps(payload).encode("utf-8")
                        conn.request("POST", path, body=body, headers={"Content-Type": "application/json", "Content-Length": str(len(body))})
                        resp = conn.getresponse()
                        raw = resp.read().decode("utf-8")
                        conn.close()
                        return resp.status, json.loads(raw)

                    def post_sse(path, payload):
                        conn = http.client.HTTPConnection("127.0.0.1", httpd.server_port, timeout=10)
                        body = json.dumps(payload).encode("utf-8")
                        conn.request("POST", path, body=body, headers={"Content-Type": "application/json", "Content-Length": str(len(body))})
                        resp = conn.getresponse()
                        raw = resp.read().decode("utf-8")
                        conn.close()
                        parsed = [json.loads(line[6:]) for line in raw.splitlines() if line.startswith("data: ")]
                        return resp.status, parsed

                    status, start = post_json("/api/session/start", {"surface": "home"})
                    self.assertEqual(status, 200)
                    session_id = start["session_id"]
                    chat_id = start["chat_id"]

                    prompt = "# Coding Challenge: Little Wanderers\n\nBuild a complete, playable browser-based puzzle game."
                    status, sse_events = post_sse("/api/home/chat/stream", {"session_id": session_id, "chat_id": chat_id, "message": prompt})
                    self.assertEqual(status, 200)
                    event_types = [ev.get("type") for ev in sse_events]
                    for expected in ("activity", "coding_started", "coding_output", "coding_result", "delta", "final"):
                        self.assertIn(expected, event_types, f"SSE events: {sse_events}")
                    final_ev = sse_events[-1]
                    self.assertEqual(final_ev["coding_result"]["status"], "SUCCESS")
                    self.assertEqual(final_ev["coding_result"]["executions"][0]["command"], "node verify.cjs")
                    self.assertIn("release_idle", [ev[0] for ev in lease_events])
                    self.assertEqual(lease_events, [
                        ("release_idle", True),
                        ("enter_ai_gpu_admission", None),
                        ("exit_ai_gpu_admission", None),
                    ])
                    self.assertEqual(server.SESSIONS[session_id]["host_model_lease_id"], "session-lease")

                    conn = http.client.HTTPConnection("127.0.0.1", httpd.server_port, timeout=10)
                    conn.request("GET", "/coding-preview/11111111111111111111111111111111")
                    redir = conn.getresponse()
                    redir.read()
                    self.assertEqual(redir.status, 302)
                    self.assertEqual(redir.getheader("Location"), "/coding-preview/11111111111111111111111111111111/index.html")
                    conn.close()

                    conn = http.client.HTTPConnection("127.0.0.1", httpd.server_port, timeout=10)
                    conn.request("GET", "/coding-preview/11111111111111111111111111111111/index.html")
                    html_resp = conn.getresponse()
                    html_body = html_resp.read().decode("utf-8")
                    csp = html_resp.getheader("Content-Security-Policy")
                    conn.close()
                    self.assertEqual(html_resp.status, 200)
                    self.assertIn(f"http://127.0.0.1:{httpd.server_port}/coding-preview/11111111111111111111111111111111/", csp)
                    self.assertIn("sandbox allow-scripts", csp)
                    self.assertIn("__ariadneCodingPreview", html_body)

                    for req_headers, expected_prefix in (
                        ({"X-Forwarded-Proto": "https", "X-Forwarded-Host": "ariadne.dia.net.au"},
                         "https://ariadne.dia.net.au/coding-preview/11111111111111111111111111111111/"),
                        ({"X-Forwarded-Proto": "https"},
                         f"{server.PUBLIC_ORIGIN}/coding-preview/11111111111111111111111111111111/"),
                        ({"X-Forwarded-Proto": "https", "X-Forwarded-Host": "evil.test; script-src *"},
                         f"{server.PUBLIC_ORIGIN}/coding-preview/11111111111111111111111111111111/"),
                    ):
                        conn = http.client.HTTPConnection("127.0.0.1", httpd.server_port, timeout=10)
                        conn.request("GET", "/coding-preview/11111111111111111111111111111111/index.html", headers=req_headers)
                        proxied_resp = conn.getresponse()
                        proxied_resp.read()
                        proxied_csp = proxied_resp.getheader("Content-Security-Policy")
                        conn.close()
                        self.assertEqual(proxied_resp.status, 200)
                        self.assertIn(expected_prefix, proxied_csp)
                        self.assertNotIn("127.0.0.1", proxied_csp)
                        self.assertNotIn("evil.test", proxied_csp)

                    conn = http.client.HTTPConnection("127.0.0.1", httpd.server_port, timeout=10)
                    conn.request("GET", "/api/coding-agent/workspace?action=read&run_id=11111111111111111111111111111111&path=game.js")
                    ws_resp = conn.getresponse()
                    ws_json = json.loads(ws_resp.read().decode("utf-8"))
                    conn.close()
                    self.assertEqual(ws_resp.status, 200)
                    self.assertIn("__gameLoaded", ws_json["content"])

                    status2, sse_events2 = post_sse("/api/home/chat/stream", {
                        "session_id": session_id, "chat_id": chat_id,
                        "message": "Fix the level solver bug in game.js",
                    })
                    self.assertEqual(status2, 200)
                    self.assertEqual(seen_workspaces[0], seen_workspaces[1])
                    self.assertTrue(unload_mock.called)
                    unload_mock.assert_any_call("ariadne-agent-test-ctx32768", server.OLLAMA_URL)
            finally:
                with server.SESSION_LOCK:
                    server.SESSIONS.clear()
                httpd.shutdown()
                httpd.server_close()
                worker.join(timeout=5)

    def test_run_qwen_code_task_runs_bounded_verification_followup_passes(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            workspaces_root = root / "workspaces"
            results_root = root / "results"
            evidence_root = root / "evidence"
            sessions_root = root / "sessions"
            launcher = root / "Start-AriadneQwenCode.ps1"
            launcher.write_text("# mock launcher\n", encoding="utf-8")

            seen_prompts = []
            seen_runtime_dirs = []

            def fake_pass_success(**kwargs):
                seen_prompts.append(kwargs["prompt"])
                seen_runtime_dirs.append(kwargs["pass_runtime_dir"])
                ws = kwargs["workspace_path"]
                if len(seen_prompts) == 1:
                    (ws / "app.js").write_text("export const value = 42;\n", encoding="utf-8")
                    return {
                        "runtime_dir": kwargs["pass_runtime_dir"],
                        "summary": "Implemented app.js",
                        "tool_calls": [{"name": "write_file", "is_error": False, "input": {"file_path": str(ws / "app.js")}}],
                        "tests": [],
                        "executions": [],
                        "errors": [],
                        "model_calls": 4,
                        "usage": {"input_tokens": 500, "output_tokens": 200, "total_tokens": 700},
                        "model_usage": {},
                        "final_result_error": False,
                        "exit_code": 0,
                        "cancelled": False,
                        "stdout": "{}",
                        "stderr": "",
                        "node_runtime": "node.exe",
                        "child_pid": 111,
                        "child_started_at": "2026-11-29T00:00:00Z",
                        "relay_pid": None,
                        "node_started": {},
                        "node_exited": {},
                    }
                (ws / "test_app.mjs").write_text("import { value } from './app.js';\n", encoding="utf-8")
                return {
                    "runtime_dir": kwargs["pass_runtime_dir"],
                    "summary": "All verification tests passed.",
                    "tool_calls": [
                        {"name": "read_file", "is_error": False, "input": {"file_path": str(ws / "app.js")}},
                        {"name": "run_shell_command", "is_error": False, "input": {"command": "node test_app.mjs"}},
                    ],
                    "tests": [{"command": "node test_app.mjs", "result": "passed", "exit_code": 0, "output": "ok"}],
                    "executions": [{"command": "node test_app.mjs", "exit_code": 0, "result": "passed", "output": "ok"}],
                    "errors": [],
                    "model_calls": 2,
                    "usage": {"input_tokens": 300, "output_tokens": 100, "total_tokens": 400},
                    "model_usage": {},
                    "final_result_error": False,
                    "exit_code": 0,
                    "cancelled": False,
                    "stdout": "{}",
                    "stderr": "",
                    "node_runtime": "node.exe",
                    "child_pid": 112,
                    "child_started_at": "2026-11-29T00:01:00Z",
                    "relay_pid": None,
                    "node_started": {},
                    "node_exited": {},
                }

            def fake_pass_always_untested(**kwargs):
                seen_prompts.append(kwargs["prompt"])
                ws = kwargs["workspace_path"]
                (ws / "app.js").write_text("export const value = 1;\n", encoding="utf-8")
                return {
                    "runtime_dir": kwargs["pass_runtime_dir"],
                    "summary": "Wrote app.js without tests.",
                    "tool_calls": [{"name": "write_file", "is_error": False, "input": {"file_path": str(ws / "app.js")}}],
                    "tests": [],
                    "executions": [],
                    "errors": [],
                    "model_calls": 1,
                    "usage": {"input_tokens": 100, "output_tokens": 50, "total_tokens": 150},
                    "model_usage": {},
                    "final_result_error": False,
                    "exit_code": 0,
                    "cancelled": False,
                    "stdout": "{}",
                    "stderr": "",
                    "node_runtime": "node.exe",
                    "child_pid": 113,
                    "child_started_at": "2026-11-29T00:02:00Z",
                    "relay_pid": None,
                    "node_started": {},
                    "node_exited": {},
                }

            with (
                patch.object(coding_agent, "WORKSPACE_ROOT", workspaces_root),
                patch.object(coding_agent, "RESULT_ROOT", results_root),
                patch.object(coding_agent, "EVIDENCE_ROOT", evidence_root),
                patch.object(coding_agent, "QWEN_SESSION_ROOT", sessions_root),
                patch.object(coding_agent, "LAUNCHER", launcher),
                patch.object(coding_agent, "_execute_qwen_pass", side_effect=fake_pass_success),
            ):
                result = coding_agent.run_qwen_code_task(
                    "Build app.js and write automated tests.",
                    resource_admission=nullcontext,
                    max_verification_passes=3,
                )
            self.assertEqual(
                result["status"],
                "SUCCESS",
                f"errors={result.get('errors')} exit={result.get('exit_code')} summary={result.get('summary')}",
            )
            self.assertEqual(len(seen_prompts), 2)
            self.assertIn("app.js", seen_prompts[1])
            self.assertIn("Remaining verification gaps", seen_prompts[1])
            self.assertTrue(str(seen_runtime_dirs[1]).endswith("pass-2"))
            self.assertEqual(result["child_diagnostics"]["verification_passes"], 2)
            self.assertEqual(result["model_calls"], 6)
            self.assertEqual(result["usage"]["total_tokens"], 1100)
            self.assertEqual(result["changed_files"], ["app.js", "test_app.mjs"])

            seen_prompts.clear()
            with (
                patch.object(coding_agent, "WORKSPACE_ROOT", workspaces_root),
                patch.object(coding_agent, "RESULT_ROOT", results_root),
                patch.object(coding_agent, "EVIDENCE_ROOT", evidence_root),
                patch.object(coding_agent, "QWEN_SESSION_ROOT", sessions_root),
                patch.object(coding_agent, "LAUNCHER", launcher),
                patch.object(coding_agent, "_execute_qwen_pass", side_effect=fake_pass_always_untested),
            ):
                failed = coding_agent.run_qwen_code_task(
                    "Build app.js and run tests.",
                    resource_admission=nullcontext,
                    max_verification_passes=2,
                )
            self.assertEqual(failed["status"], "FAILED")
            self.assertEqual(len(seen_prompts), 2)
            self.assertEqual(failed["child_diagnostics"]["verification_passes"], 2)
            self.assertTrue(any("no passing test command" in err for err in failed["errors"]))

    def test_detect_text_repetition_flags_verbatim_loop_without_false_positives(self):
        loop_chunk = "Wait, I'll also need to add the defense button. Actually, I'll use write_file for index.html.\n"
        self.assertTrue(coding_agent._detect_text_repetition(loop_chunk * 120))
        normal_text = "\n".join(f"Line {idx}: implementing unique module behavior for step {idx * 17}." for idx in range(250))
        self.assertFalse(coding_agent._detect_text_repetition(normal_text))

    def test_syntax_only_check_does_not_satisfy_test_request(self):
        errors = _task_evidence_errors(
            "Build game modules, write automated tests, and verify completion.",
            ["main.js"],
            [{"command": r'"C:\Program Files\nodejs\node.exe" --check main.js', "result": "passed", "exit_code": 0}],
            [{"command": r'"C:\Program Files\nodejs\node.exe" --check main.js', "result": "passed", "exit_code": 0}],
        )
        self.assertTrue(any("no passing test command" in err for err in errors), errors)
        ok_errors = _task_evidence_errors(
            "Build game modules, write automated tests, and verify completion.",
            ["main.js", "test_main.mjs"],
            [{"command": "node --check main.js && node test_main.mjs", "result": "passed", "exit_code": 0}],
            [{"command": "node --check main.js && node test_main.mjs", "result": "passed", "exit_code": 0}],
        )
        self.assertEqual(ok_errors, [])

    def test_no_progress_summary_after_passing_tests_recovers_as_success(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            launcher = root / "Start-AriadneQwenCode.ps1"
            launcher.write_text("# mock launcher\n", encoding="utf-8")

            def fake_pass_no_progress_after_tests(**kwargs):
                ws = kwargs["workspace_path"]
                (ws / "app.js").write_text("export const ok = true;\n", encoding="utf-8")
                return {
                    "runtime_dir": kwargs["pass_runtime_dir"],
                    "summary": "[API Error: Model stream ended after a tool result without visible progress.]",
                    "tool_calls": [
                        {"name": "write_file", "is_error": False, "input": {"file_path": str(ws / "app.js")}},
                        {"name": "run_shell_command", "is_error": False, "input": {"command": "node test_app.mjs"}},
                    ],
                    "tests": [{"command": "node test_app.mjs", "result": "passed", "exit_code": 0, "output": "ok"}],
                    "executions": [{"command": "node test_app.mjs", "exit_code": 0, "result": "passed", "output": "ok"}],
                    "errors": ["[API Error: Model stream ended after a tool result without visible progress.]"],
                    "model_calls": 3,
                    "usage": {"input_tokens": 400, "output_tokens": 120, "total_tokens": 520},
                    "model_usage": {},
                    "final_result_error": True,
                    "no_progress_error": True,
                    "exit_code": 1,
                    "cancelled": False,
                    "repetition_loop": False,
                    "stdout": "{}",
                    "stderr": "",
                    "node_runtime": "node.exe",
                    "child_pid": 201,
                    "child_started_at": "2026-11-29T00:00:00Z",
                    "relay_pid": None,
                    "node_started": {},
                    "node_exited": {},
                }

            with (
                patch.object(coding_agent, "WORKSPACE_ROOT", root / "ws"),
                patch.object(coding_agent, "RESULT_ROOT", root / "res"),
                patch.object(coding_agent, "EVIDENCE_ROOT", root / "ev"),
                patch.object(coding_agent, "QWEN_SESSION_ROOT", root / "sess"),
                patch.object(coding_agent, "LAUNCHER", launcher),
                patch.object(coding_agent, "_execute_qwen_pass", side_effect=fake_pass_no_progress_after_tests),
            ):
                result = coding_agent.run_qwen_code_task(
                    "Build app.js and run tests.",
                    resource_admission=nullcontext,
                )
            self.assertEqual(result["status"], "SUCCESS")
            self.assertIn("app.js", result["summary"])

    def test_workspace_path_test_substring_and_trailing_guard_rejection_do_not_false_fail(self):
        ws = Path(r"C:\scratch\isolated-test-env\workspaces\chat-abc123")
        with tempfile.TemporaryDirectory() as tmpdir:
            tmp_ws = Path(tmpdir)
            (tmp_ws / "app.js").write_text("function add(a, b) { return a + b; }\nmodule.exports = { add };\n", encoding="utf-8")
            (tmp_ws / "run_tests.mjs").write_text("import { createRequire } from 'node:module';\nconst { add } = createRequire(import.meta.url)('./app.js');\n", encoding="utf-8")
            receipts = _extract_test_receipts([
                {
                    "name": "run_shell_command",
                    "is_error": True,
                    "input": {"command": f'cd "{ws}" && dir'},
                    "result": "Qwen Code tool rejected: Command 'cd' is not permitted.",
                    "result_display": {"exitCode": None},
                },
                {
                    "name": "run_shell_command",
                    "is_error": False,
                    "input": {"command": "node run_tests.mjs"},
                    "result": "All tests passed",
                    "result_display": {"exitCode": 0},
                },
                {
                    "name": "run_shell_command",
                    "is_error": True,
                    "input": {"command": "npm list vitest || echo missing"},
                    "result": "Qwen Code tool rejected: unsupported shell redirection, pipe, or command chain.",
                    "result_display": {"exitCode": None},
                },
            ], workspace=ws)
            self.assertEqual(len(receipts), 2)
            self.assertEqual(receipts[0]["command"], "node run_tests.mjs")
            self.assertEqual(
                _task_evidence_errors(
                    "Build app and run tests.",
                    ["app.js", "run_tests.mjs"],
                    receipts,
                    [{"command": "node run_tests.mjs", "result": "passed", "exit_code": 0}],
                    workspace=tmp_ws,
                ),
                [],
            )
            (tmp_ws / "fake_test.mjs").write_text("import fs from 'node:fs';\nconsole.log(fs.readFileSync('./app.js', 'utf8').includes('add'));\n", encoding="utf-8")
            fake_errors = _task_evidence_errors(
                "Build app and run tests.",
                ["app.js", "fake_test.mjs"],
                receipts,
                [{"command": "node run_tests.mjs", "result": "passed", "exit_code": 0}],
                workspace=tmp_ws,
            )
            self.assertTrue(any("does not import/require any workspace JS module" in err for err in fake_errors), fake_errors)
            summary_fail = _extract_test_receipts([
                {
                    "name": "run_shell_command",
                    "is_error": False,
                    "input": {"command": "node run_tests.mjs"},
                    "result": "Total Tests: 16\nPassed: 0\nFailed: 16\nSome tests failed",
                    "result_display": {"exitCode": 0},
                }
            ])
            self.assertEqual(summary_fail[0]["result"], "failed")
            long_output = ("ok line\n" * 120) + "AssertionError: expected 3 wanderers at game.js:281\nFailed: 1\n"
            followup = coding_agent._build_verification_followup_prompt(
                "Build game and run tests.",
                workspace_path=tmp_ws,
                python_path=Path("python.exe"),
                node_path=Path("node.exe"),
                model="qwen3.5:9b-q4_K_M",
                context_tokens=32768,
                workspace_files=["app.js", "run_tests.mjs"],
                evidence_errors=["One or more verification test commands failed."],
                failed_tests=[{"command": "node run_tests.mjs", "result": "failed", "output": long_output}],
                pass_num=2,
                max_passes=5,
            )
            self.assertIn("AssertionError: expected 3 wanderers at game.js:281", followup)

    def test_prompt_generalization_and_stream_idle_timeout(self):
        env = coding_agent._qwen_process_environment()
        self.assertEqual(env.get("QWEN_CODE_API_TIMEOUT_MS"), "300000")
        self.assertEqual(env.get("QWEN_STREAM_IDLE_TIMEOUT_MS"), "300000")
        ws = Path(r"F:\AriadneLab\agent-workspaces\chat-general")
        prompt = coding_agent._build_coding_prompt(
            "Build a CSV CLI parser with unit tests.",
            workspace_path=ws, python_path=Path("python.exe"), node_path=Path("node.exe"),
            model="qwen3.5:9b-q4_K_M", context_tokens=32768,
            has_existing_files=False, all_constraints=[],
        )
        followup = coding_agent._build_verification_followup_prompt(
            "Build a CSV CLI parser with unit tests.",
            workspace_path=ws, python_path=Path("python.exe"), node_path=Path("node.exe"),
            model="qwen3.5:9b-q4_K_M", context_tokens=32768,
            workspace_files=["parser.py"],
            evidence_errors=["Missing tests."], failed_tests=[], pass_num=2, max_passes=5,
        )
        for text in (prompt, followup):
            for forbidden in ("puzzles or games", "solvability", "Pause, Restart, Fast-Forward", "wanderer"):
                self.assertNotIn(forbidden, text)
        self.assertIn("Plan the file structure and key design invariants concisely", prompt)
        self.assertIn("Use glob, grep_search, read_file, write_file, edit, and run_shell_command", prompt)
        self.assertIn("CONTEXT BUDGET GUARDRAIL", followup)

    def test_coding_job_ui_renders_live_tests_executions_and_exit_codes(self):
        node = coding_agent._resolve_qwen_node()
        ui_path = Path(__file__).resolve().parent / "coding-job-ui.js"
        script = f"""
const fs = require('node:fs');
const vm = require('node:vm');
const assert = require('node:assert/strict');
function makeNode(tag) {{
  return {{
    tagName: String(tag || '').toUpperCase(),
    className: '',
    textContent: '',
    hidden: false,
    children: [],
    dataset: {{}},
    attributes: {{}},
    listeners: {{}},
    style: {{}},
    append(...nodes) {{ for (const n of nodes) if (n) this.children.push(n); }},
    replaceChildren(...nodes) {{ this.children = nodes.filter(Boolean); }},
    setAttribute(k, v) {{ this.attributes[k] = String(v); }},
    addEventListener(ev, fn) {{ this.listeners[ev] = fn; }},
    querySelector(sel) {{
      const match = (el) => {{
        if (!el || typeof el !== 'object') return false;
        if (sel === '[data-coding-tests]') return 'codingTests' in (el.dataset || {{}});
        if (sel === '[data-coding-tab="Tests"]') return (el.dataset || {{}}).codingTab === 'Tests';
        if (sel === '[data-coding-output]') return 'codingOutput' in (el.dataset || {{}});
        if (sel === '[data-coding-output-panel]') return 'codingOutputPanel' in (el.dataset || {{}});
        if (sel === '[data-coding-verification]') return 'codingVerification' in (el.dataset || {{}});
        return false;
      }};
      const walk = (el) => {{
        for (const ch of el.children || []) {{
          if (match(ch)) return ch;
          const nested = walk(ch);
          if (nested) return nested;
        }}
        return null;
      }};
      return walk(this);
    }},
    querySelectorAll() {{ return []; }},
  }};
}}
const root = makeNode('div');
const window = {{
  setWorkbenchOpen: () => {{}},
  setCodingWorkbenchAvailable: () => {{}},
}};
const sandbox = {{
  window,
  document: {{
    querySelector: (sel) => sel === '#workbench-content' ? root : null,
    createElement: (tag) => makeNode(tag),
  }},
  fetch: async () => ({{ ok: true, json: async () => ({{ ok: true, files: [] }}) }}),
  URLSearchParams,
  addEventListener: () => {{}},
  console,
}};
vm.runInNewContext(fs.readFileSync({json.dumps(str(ui_path))}, 'utf8'), sandbox);
const api = window.ariadneCodingJob;
api.begin({{ run_id: 'r1', workspace: 'C:/ws/r1' }});
api.output({{
  stream: 'stdout',
  line: JSON.stringify({{
    type: 'assistant',
    message: {{ content: [{{ type: 'tool_use', id: 'c1', name: 'run_shell_command', input: {{ command: 'python test_timer.py' }} }}] }},
  }}),
}});
api.output({{
  stream: 'stdout',
  line: JSON.stringify({{
    type: 'user',
    toolCallResult: {{ resultDisplay: {{ exitCode: 0 }} }},
    message: {{ content: [{{ type: 'tool_result', tool_use_id: 'c1', is_error: false, content: [{{ type: 'text', text: 'Ran 4 tests\\n0 errors, 0 failed\\nOK' }}] }}] }},
  }}),
}});
api.output({{
  stream: 'stdout',
  line: JSON.stringify({{
    type: 'assistant',
    message: {{ content: [{{ type: 'tool_use', id: 'c2', name: 'run_shell_command', input: {{ command: 'node verify.cjs' }} }}] }},
  }}),
}});
api.output({{
  stream: 'stdout',
  line: JSON.stringify({{
    type: 'user',
    message: {{ content: [{{ type: 'tool_result', tool_use_id: 'c2', is_error: false, content: 'Verification succeeded\\nExit code: 0' }}] }},
  }}),
}});
const testsTab = root.querySelector('[data-coding-tab="Tests"]');
assert.equal(testsTab.textContent, 'Tests (2/2)');
const testsPanel = root.querySelector('[data-coding-tests]');
const cards = testsPanel.children.filter(ch => ch.className === 'coding-job-test');
assert.equal(cards.length, 2);
assert.equal(cards[0].dataset.status, 'passed');
assert.equal(cards[1].dataset.status, 'passed');
assert.match(JSON.stringify(cards[0]), /exit 0/);
assert.match(JSON.stringify(cards[0]), /0 errors, 0 failed/);
api.complete({{
  run_id: 'r1',
  status: 'SUCCESS',
  workspace: 'C:/ws/r1',
  changed_files: ['app.js'],
  tests: [
    {{ command: 'node test.cjs', result: 'failed', exit_code: 1, output: 'AssertionError' }},
    {{ command: 'echo blocked', result: 'failed', exit_code: null, output: 'Qwen Code tool rejected: Command echo blocked.' }},
    {{ command: 'node test.cjs', result: 'passed', exit_code: 0, output: 'All tests passed' }},
    {{ command: 'node --check app.js', result: 'passed', exit_code: 0, output: 'OK' }},
  ],
  executions: [],
  summary: 'Done',
}});
assert.equal(root.querySelector('[data-coding-tab="Tests"]').textContent, 'Tests (2 passed)');
"""
        proc = subprocess.run(
            [str(node), "-e", script],
            capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=15, check=False,
        )
        self.assertEqual(proc.returncode, 0, f"stdout={proc.stdout}\nstderr={proc.stderr}")


if __name__ == "__main__":
    unittest.main()
