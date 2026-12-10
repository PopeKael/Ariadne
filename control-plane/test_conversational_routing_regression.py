import unittest
import server
from test_home_source_routing import HomeSourceRoutingTests

class ConversationalRoutingRegression(unittest.TestCase):
    setUp = HomeSourceRoutingTests.setUp
    tearDown = HomeSourceRoutingTests.tearDown

    def planner(self, objective="answer", attachment=False, current=False, text="Respond to the latest request."):
        return lambda *args, **kwargs: {
            "semantic": {"intent": "conversation", "needs_attachment": attachment,
                         "needs_current_information": current, "needs_personal_history": False,
                         "confidence": .95, "ambiguity": "low",
                         "turn": {"types": ["clarification"], "subject": "conversation", "objective": text,
                                  "response_objective": objective, "changes": []}},
            "plan": {"intent": "conversation", "use_vault": False,
                     "tools": ["document-analysis"] if attachment else [],
                     "primary_source": "attachment" if attachment else "user_message"},
            "policy": {}, "fallback": False, "world_state": {}, "telemetry": {}}

    def chat_with_article(self):
        chat = server.HOME_CHAT_STORE.create()["chat_id"]
        server.attach_document(server.DOCUMENT_WORK_ROOT, chat, "report.md",
                               "# Report\n\nThe reported bonus was two dollars.")
        turn, _ = server.HOME_CHAT_STORE.begin_turn(chat, "Summarise the article.", "test", {})
        server.HOME_CHAT_STORE.complete_turn(chat, turn, "The bonus was two dollars.", model="test",
            used_vault=False, sources=[], retrieval={}, timing={}, identity_kernel={})
        return chat

    def test_incidental_observations(self):
        for query in ("What do they call it, prefill tokens?", "He's still making more than my channel."):
            with self.subTest(query=query):
                chat = self.chat_with_article()
                server.home_planner_request = self.planner(objective="acknowledge_update")
                result = server.home_chat_payload(query, [], "all", chat)
                self.assertFalse(result["used_documents"])
                self.assertFalse(result["runtime_source_state"]["web_search_attempted"])
                self.assertFalse(result["runtime_source_state"]["vault_searched"])
                self.assertNotIn("Evidence discipline: state what a source", self.mcp.chat_calls[-1][0]["content"])

    def test_completed_summary_planner_misread_is_reconciled(self):
        chat = self.chat_with_article()
        original = self.planner(attachment=True, text="Summarize the attached article.")
        def planner(*args, **kwargs):
            result = original(*args, **kwargs)
            result["semantic"]["intent"] = "summarize article with personal comparison"
            result["semantic"]["needs_personal_history"] = True
            return result
        server.home_planner_request = planner
        result = server.home_chat_payload("He's still making more than my channel.", [], "all", chat)
        self.assertFalse(result["used_documents"])
        self.assertFalse(result["runtime_source_state"]["vault_searched"])
        self.assertFalse(result["runtime_source_state"]["web_search_attempted"])
        self.assertEqual(result["timing"]["context_recipe"]["response_objective"], "social_acknowledgement")
        self.assertEqual(result["timing"]["context_recipe"]["semantic_intent"], "conversation")
        self.assertIn("completed_summary_not_renewed", result["timing"]["context_recipe"]["policy_overrides"])

    def test_self_contained_update_does_not_reactivate_document(self):
        chat = self.chat_with_article()
        original = self.planner(objective="acknowledge_update", attachment=True)
        def planner(*args, **kwargs):
            result = original(*args, **kwargs)
            result["policy"] = {"conversation_update_sufficient": True}
            return result
        server.home_planner_request = planner
        result = server.home_chat_payload("We're using this conversation as data for tuning.", [], "all", chat)
        self.assertFalse(result["used_documents"])
        result = server.home_chat_payload("No, it says the bonus was two dollars.", [], "all", chat)
        self.assertTrue(result["used_documents"])

    def test_article_followup_summary_and_explicit_selection(self):
        for query, tools, attachment in [
            ("What does this article say about bonuses?", [], False),
            ("Discuss the attached material.", ["document-analysis"], False),
            ("Summarise the article in 200 words.", [], True)]:
            with self.subTest(query=query):
                chat = self.chat_with_article()
                server.home_planner_request = self.planner(attachment=attachment)
                result = server.home_chat_payload(query, [], "all", chat, tools)
                self.assertTrue(result["used_documents"])
                self.assertIn("Evidence discipline: state what a source", self.mcp.chat_calls[-1][0]["content"])

    def test_current_search(self):
        chat = self.chat_with_article()
        server.home_planner_request = self.planner(current=True)
        result = server.home_chat_payload("Is the price still current?", [], "all", chat)
        self.assertTrue(result["runtime_source_state"]["web_search_attempted"])

    def test_current_request_without_question_mark(self):
        chat = server.HOME_CHAT_STORE.create()["chat_id"]
        server.home_planner_request = self.planner()
        result = server.home_chat_payload("Tell me the latest price", [], "all", chat)
        self.assertTrue(result["runtime_source_state"]["web_search_attempted"])

    def test_explicit_vault_mode_is_preserved(self):
        chat = server.HOME_CHAT_STORE.create()["chat_id"]
        server.home_planner_request = self.planner(objective="acknowledge_update")
        result = server.home_chat_payload("The backup finished.", [], "always", chat)
        self.assertTrue(result["runtime_source_state"]["vault_searched"])

    def test_explicit_vault_recall_is_preserved(self):
        chat = server.HOME_CHAT_STORE.create()["chat_id"]
        server.home_planner_request = self.planner(objective="acknowledge_update")
        result = server.home_chat_payload("Remember what we decided? Check the Vault.", [], "all", chat)
        self.assertTrue(result["runtime_source_state"]["vault_searched"])
        self.assertFalse(result["runtime_source_state"]["web_search_attempted"])

    def test_stale_objective_and_preserved_history(self):
        chat = server.HOME_CHAT_STORE.create()["chat_id"]
        stale = "Explain the earlier article in detail."
        server.home_planner_request = self.planner(text=stale)
        server.home_chat_payload("Explain the article.", [], "never", chat)
        before = server.HOME_CHAT_STORE.get(chat)["messages"][:2]
        server.home_planner_request = self.planner(objective="acknowledge_update", text=stale)
        result = server.home_chat_payload("No, I meant the other one.", [], "never", chat)
        record = server.HOME_CHAT_STORE.get(chat)
        self.assertEqual(record["messages"][:2], before)
        self.assertIn("stale_conversation_objective", result["timing"]["context_recipe"]["fallback_paths"])
        self.assertEqual(record["messages"][-1]["turn_assembly"]["objective"], "")
