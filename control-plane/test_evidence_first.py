import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT))

import server  # noqa: E402
from evidence_router import classify_request, decide, external_search_needed  # noqa: E402
from search_providers import SearchProvider, SearchProviderRegistry  # noqa: E402
from home_chat_store import ChatStore  # noqa: E402


class EvidenceFirstTests(unittest.TestCase):
    def test_dated_summary_drops_unsubstantiated_blanket_negative(self):
        retrieval = {"telemetry": {"window": {"start": "2026-12-14"}},
                     "results": [{"content": "The team tested the video pipeline."}]}
        answer = "We tested the pipeline.\n\nNo hardware was purchased."
        self.assertEqual(server._home_ground_dated_answer(answer, retrieval), "We tested the pipeline.")

    def test_historical_date_range_does_not_imply_live_research(self):
        decision = decide(
            "What did we work on from 2026-12-14 to 2026-12-19?",
            planner_result={"semantic": {"needs_personal_history": True,
                                         "needs_current_information": False}},
            vault_mode="always", vault_available=True, search_available=True,
        )
        self.assertTrue(decision.use_vault)
        self.assertFalse(decision.current_information)
        self.assertFalse(decision.external_search)

    def test_hornsby_question_is_automatically_verification_required(self):
        result = classify_request("Is the Hornsby Water Clock at Hornsby still there, and does it still work?")
        self.assertTrue(result["verification_required"])
        self.assertTrue(result["current_information"])
        self.assertTrue(result["named_or_obscure"])

    def test_simple_conversation_does_not_search(self):
        result = decide(
            "How are you today?",
            planner_result={"semantic": {"needs_personal_history": False, "confidence": 0.95}},
            vault_mode="auto", vault_available=True, search_available=True,
        )
        self.assertFalse(result.verification_required)
        self.assertFalse(result.use_vault)
        self.assertFalse(result.external_search)

    def test_direct_assistant_address_is_not_a_named_fact_to_verify(self):
        query = "Okay, Ariadne, what sort of things can you tell me about yourself? What can you do now?"
        classification = classify_request(query)
        self.assertFalse(classification["named_or_obscure"])
        self.assertFalse(classification["verification_required"])
        self.assertFalse(classification["personal_context"])
        decision = decide(query, planner_result={
            "plan": {"primary_source": "user_message", "tools": []},
            "semantic": {"needs_personal_history": False, "needs_current_information": False,
                          "confidence": 0.95},
        }, vault_mode="all", vault_available=True, search_available=True)
        self.assertFalse(decision.external_search)

    def test_all_sources_uses_web_for_current_information_when_available(self):
        result = decide(
            "Check the latest Bangkok Post coverage of flooding in Thailand.",
            planner_result={"semantic": {"needs_personal_history": False, "needs_current_information": True, "confidence": 0.95}},
            vault_mode="all", vault_available=True, search_available=True,
        )
        self.assertFalse(result.use_vault)
        self.assertTrue(result.external_search)
        self.assertTrue(external_search_needed(result, vault_source_count=5))

    def test_local_only_keeps_vault_and_blocks_live_search(self):
        result = decide(
            "Check the latest Bangkok Post coverage of flooding in Thailand.",
            planner_result={"semantic": {"needs_personal_history": False, "needs_current_information": True, "confidence": 0.95}},
            vault_mode="local", vault_available=True, search_available=True,
        )
        self.assertTrue(result.use_vault)
        self.assertFalse(result.external_search)

    def test_unattached_story_reference_does_not_fall_back_to_unrelated_vault(self):
        result = decide(
            "Lets break down this story",
            planner_result={
                "plan": {"intent": "analyze_story", "use_vault": False, "tools": []},
                "semantic": {
                    "intent": "analyze_story",
                    "needs_personal_history": False,
                    "needs_current_information": False,
                    "needs_attachment": False,
                    "ambiguity": "high",
                    "confidence": 0.95,
                },
            },
            vault_mode="auto", vault_available=True, search_available=True,
        )
        self.assertFalse(result.use_vault)
        self.assertFalse(result.external_search)
        self.assertTrue(result.verification_required)
        self.assertEqual(result.reason_codes, ("missing_attachment_context",))
        self.assertIn("attached", result.failure_message)

    def test_explicit_named_vault_document_is_not_mistaken_for_a_missing_attachment(self):
        query = (
            'Search the Knowledge Vault for the document titled "The Year AI Stopped Being a Toy and Became My Workshop Partner". '
            'Retrieve the section titled "The idea" and quote the supporting passage.'
        )
        decision = decide(
            query,
            planner_result={
                "plan": {"use_vault": True, "primary_source": "vault", "tools": []},
                "semantic": {"needs_personal_history": True, "confidence": 0.95},
            },
            vault_mode="all", vault_available=True, search_available=True,
        )
        self.assertTrue(decision.use_vault)
        self.assertNotIn("missing_attachment_context", decision.reason_codes)

    def test_casual_known_person_reference_is_quiet_context_not_verification(self):
        classification = classify_request("I bet Chanya would have a view on this.")
        self.assertTrue(classification["personal_context"])
        self.assertFalse(classification["personal_fact_verification"])
        self.assertFalse(classification["named_or_obscure"])
        self.assertFalse(classification["verification_required"])

        decision = decide(
            "I bet Chanya would have a view on this.",
            planner_result={"semantic": {"needs_personal_history": True, "confidence": 0.95}},
            vault_mode="auto", vault_available=True, search_available=True,
        )
        self.assertTrue(decision.use_vault)
        self.assertTrue(decision.quiet_personal_context)
        self.assertFalse(decision.external_search)

    def test_controller_self_contained_clarification_stays_out_of_vault(self):
        query = (
            "I'm trying to make Ariadne useful for everyday conversations. "
            "What is hardest, and what would you want to learn about how I use it?"
        )
        decision = decide(
            query,
            planner_result={
                "plan": {"use_vault": False, "primary_source": "user_message", "tools": []},
                "semantic": {"needs_personal_history": True, "needs_current_information": False,
                             "confidence": 0.95, "turn": {"types": ["clarification"]}},
                "policy": {"policy_overrides": ["self_contained_clarification"]},
            },
            vault_mode="all", vault_available=True, search_available=True,
        )
        self.assertFalse(decision.use_vault)
        self.assertFalse(decision.personal_context)
        self.assertFalse(decision.quiet_personal_context)

    def test_attachment_discussion_override_suppresses_planner_current_search(self):
        decision = decide(
            "How would this system deal with scientific information and physical real-world events?",
            planner_result={
                "plan": {"use_vault": False, "primary_source": "attachment", "tools": ["document-analysis"]},
                "semantic": {"needs_personal_history": False, "needs_current_information": True,
                             "needs_attachment": False, "confidence": 0.95,
                             "turn": {"search_query": "verify scientific grounding in generative video systems"}},
                "policy": {"policy_overrides": ["self_contained_attachment_discussion"]},
            },
            vault_mode="all", vault_available=True, search_available=True,
            attachments_present=True,
        )
        self.assertFalse(decision.external_search)
        self.assertFalse(decision.current_information)
        self.assertFalse(decision.verification_required)

    def test_personal_fact_check_is_vault_gated_without_live_search(self):
        decision = decide(
            "Has Chanya actually seen this?",
            planner_result={"semantic": {"needs_personal_history": True, "confidence": 0.95}},
            vault_mode="auto", vault_available=True, search_available=True,
        )
        self.assertTrue(decision.verification_required)
        self.assertTrue(decision.personal_fact_verification)
        self.assertFalse(decision.quiet_personal_context)
        self.assertFalse(decision.external_search)

    def test_planner_public_research_is_not_reclassified_as_personal_history(self):
        challenge = (
            "Ariadne, I'm challenging your last response. I didn't ask you to guess. I asked you to investigate how the PHP "
            "vulnerabilities could be exploited. Use your available research capabilities and explain the attack mechanisms "
            "using verifiable sources."
        )
        decision = decide(
            challenge,
            planner_result={
                "plan": {"primary_source": "external", "tools": ["external-research"], "use_vault": False},
                "semantic": {"needs_personal_history": False, "needs_current_information": False,
                    "turn": {"search_query": "PHP vulnerability exploit attack mechanisms"}},
            },
            vault_mode="all", vault_available=True, search_available=True,
        )
        self.assertTrue(decision.verification_required)
        self.assertTrue(decision.external_search)
        self.assertFalse(decision.personal_context)
        self.assertFalse(decision.personal_fact_verification)
        self.assertFalse(decision.use_vault)

    def test_personal_story_with_when_is_not_misclassified_as_a_precision_question(self):
        query = (
            "This must be a reflection of the changing world we live in. I remember coming to Australia in my final days. "
            "I had one month in an Airbnb and I wasn't asked to do anything. I was sharing a room in an occupied house. "
            "It was an Airbnb. It's what you did back there 10 years ago. And yeah, when I left there after the four weeks "
            "that I was spending there, I gave everything a wipe down and said goodbye. No questions asked."
        )
        classification = classify_request(query, {"semantic": {"needs_personal_history": True, "confidence": 0.95}})
        self.assertFalse(classification["precision_claim"])
        self.assertFalse(classification["verification_required"])

        decision = decide(
            query,
            planner_result={"semantic": {"needs_personal_history": True, "confidence": 0.95}},
            vault_mode="all", vault_available=True, search_available=True,
        )
        self.assertFalse(decision.verification_required)
        self.assertFalse(decision.external_search)

    def test_personal_reflection_generates_when_vault_has_no_matching_note(self):
        class EmptyPersonalMcp:
            def identity_system_prefix(self):
                return "IDENTITY", {"id": "ariadne", "version": "1.1.0", "scope": "user"}

            def retrieve_evidence(self, arguments):
                return {"results": [], "candidate_count": 0, "selected_count": 0, "match_count": 0}

            def ollama_chat(self, messages, **kwargs):
                return "It sounds like the Airbnb experience has changed a lot since your stay."

        query = (
            "This must be a reflection of the changing world we live in. I remember coming to Australia in my final days. "
            "I had one month in an Airbnb and I wasn't asked to do anything. I was sharing a room in an occupied house. "
            "It was an Airbnb. It's what you did back there 10 years ago. And yeah, when I left there after the four weeks "
            "that I was spending there, I gave everything a wipe down and said goodbye. No questions asked."
        )
        with tempfile.TemporaryDirectory() as temporary:
            original_store = server.HOME_CHAT_STORE
            original_mcp = server._home_mcp
            original_planner = server.home_planner_request
            original_search = server.SEARCH_PROVIDER_REGISTRY
            original_adaptive = server.home_adaptive_context_for_query
            original_event = server.record_home_event
            server.HOME_CHAT_STORE = ChatStore(Path(temporary))
            server._home_mcp = lambda: EmptyPersonalMcp()
            server.home_planner_request = lambda *args, **kwargs: {
                "plan": {"intent": "personal_reflection", "use_vault": True, "tools": [], "needs_current_information": False},
                "semantic": {"intent": "personal_reflection", "needs_personal_history": True,
                             "needs_current_information": False, "confidence": 0.95},
                "policy": {}, "world_state": {}, "fallback": False, "telemetry": {},
            }
            server.SEARCH_PROVIDER_REGISTRY = type("NoSearch", (), {"route": lambda self: None})()
            server.home_adaptive_context_for_query = lambda *args, **kwargs: {}
            server.record_home_event = lambda *args, **kwargs: None
            try:
                chat = server.HOME_CHAT_STORE.create()
                result = server.home_chat_payload(query, [], "all", chat["chat_id"])
            finally:
                server.HOME_CHAT_STORE = original_store
                server._home_mcp = original_mcp
                server.home_planner_request = original_planner
                server.SEARCH_PROVIDER_REGISTRY = original_search
                server.home_adaptive_context_for_query = original_adaptive
                server.record_home_event = original_event

        self.assertEqual(result["answer"], "It sounds like the Airbnb experience has changed a lot since your stay.")
        self.assertFalse(result["retrieval"]["evidence_policy"]["verification_required"])

    def test_when_question_still_requires_verification(self):
        classification = classify_request("When did Airbnb change its cleaning policy?")
        self.assertTrue(classification["precision_claim"])
        self.assertTrue(classification["verification_required"])

    def test_vault_and_attachment_evidence_precede_external_search_when_adequate(self):
        decision = decide(
            "What is the Hornsby Water Clock?",
            planner_result={"semantic": {"needs_personal_history": False, "confidence": 0.9}},
            vault_mode="auto", vault_available=True, search_available=True,
        )
        self.assertFalse(external_search_needed(decision, vault_source_count=1))
        self.assertFalse(external_search_needed(decision, attachment_source_count=2))
        self.assertTrue(external_search_needed(decision, vault_source_count=0, attachment_source_count=0))

    def test_configured_provider_is_routed_and_unique_sources_are_counted(self):
        provider = SearchProvider("test-search", "json", "https://search.test/api", "test config", ("search", "fetch"), "nas", True, 1)
        registry = SearchProviderRegistry([provider])
        with patch("search_providers._request", side_effect=[
            (b'{"results":[{"title":"Clock","url":"https://example.test/clock","content":"It remains."},{"title":"Clock duplicate","url":"https://example.test/clock#map","content":"Duplicate."}]}', "utf-8"),
            (b"<html><body><article><p>The clock remains in place.</p></article></body></html>", "utf-8"),
        ]):
            result = registry.search("Hornsby Water Clock", limit=5, fetch_limit=1)
        self.assertTrue(result["ok"])
        self.assertEqual(result["provider"], "test-search")
        self.assertEqual(len(result["results"]), 1)
        self.assertTrue(result["results"][0]["fetched"])
        self.assertEqual(registry.snapshot()["providers"][0]["health"], "healthy")

    def test_default_provider_prefers_local_searxng_over_public_fallbacks(self):
        with patch("search_providers._saved_search_providers", return_value=[]), patch.dict("search_providers.os.environ", {"ARIADNE_SEARCH_ENDPOINT": ""}):
            registry = SearchProviderRegistry()
        self.assertEqual(registry.route().provider_id, "searxng")
        self.assertEqual([item.provider_id for item in registry.compatible()[:3]], ["searxng", "wikipedia-api", "bing-html"])

    def test_searxng_html_search_results_are_parsed(self):
        provider = SearchProvider("searxng", "searxng", "http://search.test/search", "test config", ("search", "fetch"), "nas", True, 1)
        registry = SearchProviderRegistry([provider])
        search_html = b'''<article class="result result-default category-general"><h3><a href="https://www.bangkokpost.com/floods">Water levels still rising - Bangkok Post</a></h3><p class="content">Latest flood update in Thailand.</p></article>'''
        fetched_html = b"<html><title>Water levels</title><article><p>Flood waters remain elevated.</p></article></html>"
        with patch("search_providers._request", side_effect=[(search_html, "utf-8"), (fetched_html, "utf-8")]):
            result = registry.search("Bangkok Post flooding")
        self.assertTrue(result["ok"])
        self.assertEqual(result["provider"], "searxng")
        self.assertEqual(result["results"][0]["url"], "https://www.bangkokpost.com/floods")
        self.assertIn("Latest flood update", result["results"][0]["snippet"])

    def test_failed_verification_blocks_model_guess(self):
        class EmptyMcp:
            def __init__(self):
                self.chat_calls = 0

            def identity_system_prefix(self):
                return "IDENTITY", {"id": "ariadne", "version": "1.1.0", "scope": "user"}

            def retrieve_evidence(self, arguments):
                return {"results": [], "candidate_count": 0, "selected_count": 0, "match_count": 0}

            def ollama_chat(self, messages, **kwargs):
                self.chat_calls += 1
                return "I found current sources confirming the Hornsby Water Clock is still operating."

        class EmptySearch:
            def route(self):
                return object()

            def search(self, query, **kwargs):
                return {"ok": False, "results": [], "error": "test unavailable"}

        with tempfile.TemporaryDirectory() as temporary:
            original_store = server.HOME_CHAT_STORE
            original_mcp = server._home_mcp
            original_planner = server.home_planner_request
            original_search = server.SEARCH_PROVIDER_REGISTRY
            original_adaptive = server.home_adaptive_context_for_query
            server.HOME_CHAT_STORE = ChatStore(Path(temporary))
            empty_mcp = EmptyMcp()
            server._home_mcp = lambda: empty_mcp
            server.home_planner_request = lambda *args, **kwargs: {
                "plan": {"use_vault": False, "tools": [], "needs_current_information": False},
                "semantic": {"needs_personal_history": False, "needs_current_information": False, "confidence": 0.9},
                "world_state": {}, "fallback": False, "telemetry": {},
            }
            server.SEARCH_PROVIDER_REGISTRY = EmptySearch()
            server.home_adaptive_context_for_query = lambda *args, **kwargs: {}
            try:
                chat = server.HOME_CHAT_STORE.create()
                result = server.home_chat_payload("Is the Hornsby Water Clock still there?", [], "auto", chat["chat_id"])
            finally:
                server.HOME_CHAT_STORE = original_store
                server._home_mcp = original_mcp
                server.home_planner_request = original_planner
                server.SEARCH_PROVIDER_REGISTRY = original_search
                server.home_adaptive_context_for_query = original_adaptive
        self.assertIn("couldn't verify", result["answer"])
        self.assertEqual(empty_mcp.chat_calls, 1)
        self.assertEqual(result["sources"], [])

    def test_casual_personal_context_does_not_trigger_search_or_hard_fallback(self):
        class PersonalMcp:
            def __init__(self):
                self.search_context = []
                self.chat_calls = []

            def identity_system_prefix(self):
                return "IDENTITY", {"id": "ariadne", "version": "1.1.0", "scope": "user"}

            def retrieve_evidence(self, arguments):
                self.search_context.append(arguments)
                return {
                    "results": [{
                        "chunk_id": "person-1#chunk-0",
                        "document_id": "person-1",
                        "title": "Chanya relationship context",
                        "source_path": "People/Chanya.md",
                        "path": "People/Chanya.md",
                        "citation": {"title": "Chanya relationship context", "path": "People/Chanya.md"},
                        "citation_text": "Chanya relationship context - People/Chanya.md",
                        "combined_score": 0.91,
                        "content": "Chanya is Warren's long-term partner.",
                    }],
                    "candidate_count": 1,
                    "selected_count": 1,
                    "match_count": 1,
                    "telemetry": {},
                }

            def ollama_chat(self, messages, **kwargs):
                self.chat_calls.append(messages)
                return "That sounds like exactly the sort of thing Chanya might have an opinion about."

        class SearchMustNotRun:
            def route(self):
                return object()

            def search(self, query, **kwargs):
                raise AssertionError("Casual personal context must not launch live search.")

        with tempfile.TemporaryDirectory() as temporary:
            original_store = server.HOME_CHAT_STORE
            original_mcp = server._home_mcp
            original_planner = server.home_planner_request
            original_search = server.SEARCH_PROVIDER_REGISTRY
            original_adaptive = server.home_adaptive_context_for_query
            original_event = server.record_home_event
            fake = PersonalMcp()
            server.HOME_CHAT_STORE = ChatStore(Path(temporary))
            server._home_mcp = lambda: fake
            server.home_planner_request = lambda *args, **kwargs: {
                "plan": {"use_vault": True, "tools": [], "needs_current_information": False},
                "semantic": {"needs_personal_history": True, "needs_current_information": False, "confidence": 0.95},
                "world_state": {}, "fallback": False, "telemetry": {},
            }
            server.SEARCH_PROVIDER_REGISTRY = SearchMustNotRun()
            server.home_adaptive_context_for_query = lambda *args, **kwargs: {}
            server.record_home_event = lambda *args, **kwargs: None
            try:
                chat = server.HOME_CHAT_STORE.create()
                result = server.home_chat_payload("I bet Chanya would have a view on this.", [], "auto", chat["chat_id"])
            finally:
                server.HOME_CHAT_STORE = original_store
                server._home_mcp = original_mcp
                server.home_planner_request = original_planner
                server.SEARCH_PROVIDER_REGISTRY = original_search
                server.home_adaptive_context_for_query = original_adaptive
                server.record_home_event = original_event

        self.assertNotIn("couldn't verify", result["answer"])
        self.assertTrue(result["retrieval"]["evidence_policy"]["quiet_personal_context"])
        self.assertFalse(result["retrieval"]["evidence_policy"]["external_search"])
        self.assertIn("quiet personal/contextual-memory", fake.chat_calls[0][0]["content"])

    def test_interest_profile_is_not_injected_for_unrelated_query(self):
        with patch.object(server, "home_adaptive_context", return_value={
            "active_interests": ["AI hardware"],
            "learned_interests": [{"label": "Ollama", "score": 1}],
        }):
            result = server.home_adaptive_context_for_query("What is the Hornsby Water Clock status?", {"semantic": {"needs_personal_history": False}})
        self.assertEqual(result, {})


if __name__ == "__main__":
    unittest.main()
