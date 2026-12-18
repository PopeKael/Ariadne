"""Regression checks for shared shell coverage and the limited navigation pilot."""
import unittest
import threading
import urllib.request
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parent


class ApplicationShellTests(unittest.TestCase):
    def test_workspace_shell_coverage(self):
        for page in ("home", "chat", "knowledge-vault", "plugins", "configuration",
                     "camera-console", "news-service", "about"):
            with self.subTest(page=page):
                html = (ROOT / f"{page}.html").read_text(encoding="utf-8")
                self.assertIn('href="/page-shell.css"', html)
                self.assertEqual(html.count('src="/page-shell.js"'), 1)

    def test_focused_tools_and_vault_links(self):
        vault = (ROOT / "knowledge-vault.html").read_text(encoding="utf-8")
        config = (ROOT / "configuration.html").read_text(encoding="utf-8")
        config_js = (ROOT / "configuration.js").read_text(encoding="utf-8")
        self.assertIn('href="/chat?vault_mode=always"', vault)
        self.assertIn('id="return-to-tools"', config)
        self.assertIn('href="/plugins" hidden', config)
        self.assertIn("tools.hidden = !focused", config_js)
        self.assertIn('if (dirty && !window.confirm', config_js)

    def test_pilot_is_bounded_and_has_history_and_cleanup(self):
        shell = (ROOT / "page-shell.js").read_text(encoding="utf-8")
        plugin = (ROOT / "plugin.js").read_text(encoding="utf-8")
        for route in ('"/about"', '"/plugins"', '"/configuration"', '"/workshop"', '"/create"', '"/model-lab"'):
            self.assertIn(route + ': {name:', shell)
        self.assertIn('history.pushState', shell)
        self.assertIn('addEventListener("popstate"', shell)
        self.assertIn('current.lifecycle.suspend?.()', shell)
        self.assertIn('current.scope?.destroy()', shell)
        self.assertIn('location.assign(url.href)', shell)
        self.assertIn('window.ariadneWorkspaceRuntime.define("plugins"', plugin)
        self.assertIn('loadPlugins(signal)', plugin)
        self.assertIn('"/knowledge-vault": {name: "vault", scripts: ["/vault-workspace.js"]}', shell)
        self.assertIn('new AbortController()', shell)
        self.assertIn('instances.get(key)', shell)

    def test_shell_dimensions_and_gate_leave_navigation_available(self):
        css = (ROOT / "page-shell.css").read_text(encoding="utf-8")
        vault_css = (ROOT / "knowledge-vault.css").read_text(encoding="utf-8")
        self.assertIn("position:sticky", css)
        self.assertIn("--ariadne-shell-height", css)
        self.assertIn(".vault-local-nav{position:sticky", vault_css)
        self.assertNotIn("visibility:hidden!important", vault_css)
        self.assertIn("#vault-loading-gate:not([hidden])", vault_css)
        for selector in (".primary-button", ".secondary-button", ".active-vault-badge",
                         ".cleanup-run-summary", ".cleanup-report-record", ".cleanup-report-status"):
            self.assertIn(".vault-extra " + selector, vault_css)

    def test_shell_routes_and_assets_are_served(self):
        import server
        httpd = server.ThreadingHTTPServer(("127.0.0.1", 0), server.AriadneHandler)
        threading.Thread(target=httpd.serve_forever, daemon=True).start()
        try:
            with patch.object(server, "_expire_sessions"), patch.object(server, "LOCAL_HTTP_ONLY", True):
                for route in ("/knowledge-vault", "/camera-console", "/news-service",
                              "/about", "/plugins"):
                    with self.subTest(route=route):
                        with urllib.request.urlopen(
                            f"http://127.0.0.1:{httpd.server_port}{route}", timeout=5
                        ) as response:
                            self.assertIn(f"127.0.0.1:{httpd.server_port}", response.geturl())
                            self.assertIn(b"/page-shell.js", response.read())
                for asset in ("/page-shell.js", "/page-shell.css", "/plugin.js"):
                    with urllib.request.urlopen(
                        f"http://127.0.0.1:{httpd.server_port}{asset}", timeout=5
                    ) as response:
                        self.assertEqual(response.status, 200)
        finally:
            httpd.shutdown()
            httpd.server_close()


if __name__ == "__main__":
    unittest.main()
