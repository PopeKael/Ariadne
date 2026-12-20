"""Home must use the application adapter even with a separate MCP framework."""

import sys
import unittest
from contextlib import nullcontext
from pathlib import Path
from unittest.mock import MagicMock, patch

sys.path.insert(0, str(Path(__file__).resolve().parent))
import server


class HomeChatAdapterTests(unittest.TestCase):
    def test_home_uses_application_chat_contract_with_separate_framework(self):
        expected = server.PROJECT_ROOT / "00_System" / "ariadne_mcp.py"
        self.assertEqual(server.MCP_MODULE_PATH, expected)
        with patch.object(server, "VAULT_CODE_SYSTEM", Path("separate-framework") / "00_System"):
            mcp = server._home_mcp()
        self.assertEqual(Path(mcp.__file__).resolve(), expected.resolve())
        response = MagicMock()
        response.__enter__.return_value = response
        response.read.return_value = b'{"message":{"content":"answer"}}'
        timing = {}
        with patch.object(server.INFERENCE_REGISTRY, "route", return_value=None), \
             patch.object(server, "record_model_residency_event"), \
             patch.object(mcp, "host_inference_lease", return_value=nullcontext()), \
             patch.object(mcp.urllib.request, "urlopen", return_value=response) as request:
            answer = server._home_model_chat(mcp, [{"role": "user", "content": "Vault question"}], timing)
        self.assertEqual(answer, "answer")
        request.assert_called_once()
