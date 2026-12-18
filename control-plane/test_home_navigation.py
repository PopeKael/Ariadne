from __future__ import annotations

import unittest
from pathlib import Path


class HomeNavigationTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.source = Path(__file__).with_name("home.js").read_text(encoding="utf-8")

    def test_response_feedback_renders_seven_persistent_independent_toggles(self):
        start = self.source.index("function buildResponseFeedback")
        end = self.source.index("function escapeHtml", start)
        feedback = self.source[start:end]
        for tag in ("like", "insightful", "clear", "engaging", "dry", "repetitive", "overreaching"):
            self.assertIn(f'["{tag}"', feedback)
        self.assertIn('"👍 Like"', feedback)
        self.assertIn('action: "set_tags", ratings', self.source)
        self.assertIn('action: "save_comment"', self.source)
        self.assertIn('"Written feedback or reusable lesson (optional)"', feedback)
        self.assertIn("button.setAttribute(\"aria-pressed\", active ? \"true\" : \"false\")", self.source)
        self.assertNotIn('["needs_work",', feedback)
        self.assertNotIn('["wrong",', feedback)

    def test_tldr_and_think_use_current_tab_with_article_context(self):
        source = self.source
        self.assertNotIn('window.open(', source)
        self.assertNotIn('newTabWindow', source)
        tldr = source.split("async function openSignalTldr", 1)[1].split("async function promoteSignalToVault", 1)[0]
        news = source.split("async function openNewsArticle", 1)[1].split("async function submitSignalFeedback", 1)[0]
        think = source.split("async function promoteSignalToVault", 1)[1].split("function watchSignalArticle", 1)[0]
        self.assertIn('openFreshChat({signalId, prompt: TLDR_PROMPT, tldrStartedAt})', tldr)
        self.assertIn('openFreshChat({articleId, articleAction: action, articleStartedAt, prompt})', news)
        self.assertIn('openFreshChat({signalId})', think)
        self.assertIn('"/api/home/signals/interaction"', tldr)

    def test_chat_creation_precedes_same_tab_navigation(self):
        function = self.source.split("async function openFreshChat", 1)[1].split("function el(", 1)[0]
        self.assertIn('"/api/home/chat/new"', function)
        self.assertIn('chatUrl({chatId, prompt, signalId, tldrStartedAt, articleId, articleAction, articleStartedAt, vaultMode, toolIds})', function)
        self.assertLess(function.index('await postWithSessionRecovery'), function.index('closeSession();'))
        self.assertLess(function.index('closeSession();'), function.index('window.location.assign(destination)'))

    def test_shell_keeps_internal_links_in_current_tab(self):
        shell = Path(__file__).with_name("page-shell.js").read_text(encoding="utf-8")
        self.assertIn('isAriadneDestination', shell)
        self.assertIn('link.removeAttribute("target")', shell)
        self.assertIn('link.hasAttribute("download")', shell)
        self.assertIn('window.location.assign("/workspaces/video/")', Path(__file__).with_name("app.js").read_text(encoding="utf-8"))
        self.assertIn('href="/chat?vault_mode=always"', Path(__file__).with_name("knowledge-vault.html").read_text(encoding="utf-8"))

    def test_new_chat_recovers_when_session_points_to_missing_durable_chat(self):
        start = self.source.index("async function postWithSessionRecovery")
        end = self.source.index("async function startSession", start)
        function = self.source[start:end]

        self.assertIn('url === "/api/home/chat/new"', function)
        self.assertIn('"Durable Home chat not found."', function)
        self.assertIn("if (!(await startSession())) throw error;", function)
        self.assertIn("return postJson(url, {...payload, session_id: state.sessionId});", function)

    def test_home_and_canonical_chat_default_to_all_sources_and_send_current_selection(self):
        home = Path(__file__).with_name("home.html").read_text(encoding="utf-8")
        self.assertIn('href="/chat"', home)
        markup = Path(__file__).with_name("chat.html").read_text(encoding="utf-8")
        self.assertIn('<option value="all">All Sources</option>', markup)
        self.assertIn('<option value="local">Local only</option>', markup)
        shell = Path(__file__).with_name("page-shell.js").read_text(encoding="utf-8")
        self.assertIn('["Chat","/chat",["/chat"]]', shell)
        self.assertIn('vault_mode: document.querySelector("#knowledge-mode").value || "all"', self.source)
        self.assertIn('tool_ids: Array.from(state.selectedToolIds)', self.source)
        self.assertIn('mode === "auto" ? "all" : mode', self.source)
        self.assertIn('button.textContent = "Local only"', self.source)
        self.assertIn('sourceMode.value = sourceMode.value === "local" ? "all" : "local"', self.source)
        self.assertIn('if (sourceMode.value === "local") state.selectedToolIds.delete("external-research")', self.source)
        self.assertIn('title="All Sources is the default. Turn on Local only to restrict this chat to Vault and attachments."', Path(__file__).with_name("chat.html").read_text(encoding="utf-8"))
        self.assertIn('await openFreshChat({signalId, prompt: TLDR_PROMPT', self.source)
        self.assertIn('await openFreshChat({prompt: message})', self.source)
        self.assertIn('window.location.assign(chatUrl({chatId}));', self.source)
        start = self.source.index("async function startNewChat")
        end = self.source.index("async function saveCurrentChat", start)
        fresh_chat = self.source[start:end]
        self.assertIn('if (sourceMode) sourceMode.value = "all";', fresh_chat)
        self.assertIn("state.selectedToolIds.clear();", fresh_chat)
        self.assertIn("syncChatLaunchStateToUrl();", fresh_chat)

    def test_chat_presentation_uses_one_activity_snapshot_and_unicode_citations(self):
        source = self.source
        self.assertIn('pushChatActivity(event.activity)', source)
        self.assertIn('applyChatActivity(payload.activity, {record: true})', source)
        self.assertIn('#chat-log .message.assistant.activity-placeholder .message-body', source)
        self.assertIn('pendingBody.textContent = label', source)
        self.assertNotIn('Response pending…', source)
        self.assertIn('function superscriptNumber(value)', source)
        self.assertIn('return superscriptNumber(citationNumbers.get(key) || number)', source)
        self.assertIn('text.replace(/\\[(\\d+)\\](?!\\()/g', source)
        self.assertIn('metadata.sources.entries()', source)
        self.assertNotIn('metadata.sources.slice(0, 8)', source)
        select_start = source.index("async function selectRecentChat")
        select_end = source.index("async function startNewChat", select_start)
        self.assertIn("await refreshChatActivity();", source[select_start:select_end])
        session_start = source.index("async function startSession")
        session_end = source.index("async function ask", session_start)
        self.assertIn("await refreshChatActivity();", source[session_start:session_end])
        start = source.index("async function readAnswer")
        end = source.index("function finiteMetric", start)
        self.assertIn("messageBody.textContent", source[start:end])

        stylesheet = Path(__file__).with_name("chat.css").read_text(encoding="utf-8")
        self.assertIn("body.chat-page { height:auto; min-height:100%; overflow-x:clip; overflow-y:visible; }", stylesheet)
        self.assertIn(".chat-log {", stylesheet)
        self.assertIn("overflow:visible; scroll-behavior:smooth", stylesheet)
        self.assertIn(".recent-chat-list { min-height:0; flex:1; overflow:auto", stylesheet)


if __name__ == "__main__":
    unittest.main()
