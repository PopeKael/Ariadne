import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT))

import server
from home_chat_store import ChatStore
from librarian_events import LibrarianEventStream


class FakeRetrievalMcp:
    def __init__(self):
        self.retrieve_calls = []
        self.chat_calls = []

    def identity_system_prefix(self):
        return "IDENTITY", {"id": "ariadne", "version": "1.1.0", "scope": "user"}

    def retrieve_evidence(self, arguments):
        self.retrieve_calls.append(arguments)
        return {
            "query": arguments["query"],
            "candidate_count": 2,
            "selected_count": 1,
            "match_count": 1,
            "results": [{
                "chunk_id": "doc-1#chunk-0",
                "document_id": "doc-1",
                "title": "Vault note",
                "source_path": "Processed/vault-note.md",
                "path": "Processed/vault-note.md",
                "citation": {"title": "Vault note", "path": "Processed/vault-note.md"},
                "citation_text": "Vault note - Document; vault:Processed/vault-note.md",
                "combined_score": 0.91,
                "retrieval_method": "lexical+semantic",
                "content": "Bounded Vault evidence.",
                "excerpt": "Bounded Vault evidence.",
            }],
            "telemetry": {
                "pipeline": "bounded_hybrid_v1",
                "candidate_count": 2,
                "selected_count": 1,
                "evidence_chars": 24,
                "evidence_tokens_estimate": 6,
                "methods": ["lexical", "semantic"],
                "total_ms": 12.0,
            },
        }

    def ollama_chat(self, messages, **kwargs):
        self.chat_calls.append(messages)
        if kwargs.get("metrics") is not None:
            kwargs["metrics"].setdefault("ollama_calls", []).append({
                "total_duration": 1_000_000,
                "prompt_eval_count": 10,
                "eval_count": 4,
                "eval_duration": 1_000_000,
            })
        return "Vault-grounded answer."


class AnchoredRetrievalMcp:
    def __init__(self, root, records, initial_results=None):
        self.ROOT = Path(root)
        self.records = records
        self.initial_results = list(initial_results or [])
        self.retrieve_calls = []
        self.library = server._home_mcp()

    def load_library(self):
        return self.records

    def processed_path(self, record):
        return self.ROOT / record["processed_path"]

    def markdown_chunks(self, content):
        return self.library.markdown_chunks(content)

    def retrieval_passage_score(self, text, query):
        return self.library.retrieval_passage_score(text, query)

    def build_citation(self, *args, **kwargs):
        return self.library.build_citation(*args, **kwargs)

    def format_citation(self, *args, **kwargs):
        return self.library.format_citation(*args, **kwargs)

    def meaningful_tokens(self, value):
        return self.library.meaningful_tokens(value)

    def retrieve_evidence(self, arguments):
        self.retrieve_calls.append(arguments)
        return {
            "query": arguments["query"],
            "candidate_count": 6,
            "selected_count": len(self.initial_results),
            "match_count": len(self.initial_results),
            "results": list(self.initial_results),
            "telemetry": {"pipeline": "bounded_hybrid_v1", "selected_count": len(self.initial_results)},
        }


class QuietEvents:
    def emit(self, *args, **kwargs):
        return None


class HomeRetrievalPathTests(unittest.TestCase):
    def test_personal_subject_context_resolves_channel_reference_from_catalogue(self):
        original_mcp = server._home_mcp
        fake = SimpleNamespace(
            meaningful_tokens=lambda value: {
                item.casefold() for item in str(value).replace(".", " ").split()
                if len(item) > 2
            },
            load_library=lambda: [{
                "page_title": "C&W Channel - Thumbnail Redesign Process",
                "summary": "Main YouTube Channel. Weekly Sunday public videos with our bigger story-style Thailand content.",
                "entities": ["Chanya & Wazza's Thailand"],
                "people": [],
            }],
        )
        server._home_mcp = lambda: fake
        try:
            retrieval_query = server._home_retrieval_query(
                "Give me new ideas for our video channel.",
                [{"role": "user", "content": "What should we make for the main channel?"}],
            )
        finally:
            server._home_mcp = original_mcp
        self.assertIn("C&W Channel - Thumbnail Redesign Process", retrieval_query)
        self.assertIn("Main YouTube Channel", retrieval_query)

    def test_world_state_subjects_prevent_generic_catalogue_contamination(self):
        world_state = {
            "self": {
                "channels": [{
                    "title": "C&W Channel - Living in Thailand Challenges",
                    "summary": "Authentic Thailand life and long-term expat reality.",
                }],
                "projects": [{
                    "title": "Ariadne, the librarian",
                    "summary": "The provider-independent personal Knowledge Vault and MCP project.",
                }],
            },
            "request_context": {
                "matched_subjects": ["C&W Channel - Living in Thailand Challenges", "Ariadne, the librarian"],
            },
        }
        retrieval_query = server._home_retrieval_query(
            "Who am I, what are we working on, and what matters now?", [], world_state,
        )
        self.assertIn("C&W Channel - Living in Thailand Challenges", retrieval_query)
        self.assertIn("Ariadne, the librarian", retrieval_query)
        self.assertNotIn("Is it working now?", retrieval_query)

    def test_final_world_state_context_contains_self_now_and_request_fields(self):
        context = server._home_world_state_context({
            "world_state_version": "1.0.0",
            "derived": True,
            "self": {
                "owner": "Warren Gerdes",
                "known_handles": [],
                "people_labels": [],
                "entity_labels": [],
                "channels": [{"title": "C&W Channel", "summary": "Thailand life."}],
                "projects": [{"title": "Ariadne", "summary": "Knowledge Vault."}],
            },
            "now": {"local_date": "2026-08-24", "timezone": "SE Asia Standard Time"},
            "request_context": {"matched_subjects": ["Ariadne"]},
        })
        self.assertIn('"owner":"Warren Gerdes"', context)
        self.assertIn('"title":"C&W Channel"', context)
        self.assertIn('"title":"Ariadne"', context)
        self.assertIn('"matched_subjects":["Ariadne"]', context)

    def test_vault_route_uses_evidence_set_and_disabled_route_skips_it(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            original_store = server.HOME_CHAT_STORE
            original_mcp = server._home_mcp
            original_planner = server.home_planner_request
            original_events = server.LIBRARIAN_EVENT_STREAM
            original_event = server.record_home_event
            fake = FakeRetrievalMcp()
            server.HOME_CHAT_STORE = ChatStore(root)
            server._home_mcp = lambda: fake
            server.record_home_event = lambda *args, **kwargs: None
            server.LIBRARIAN_EVENT_STREAM = LibrarianEventStream(root / "events.jsonl")
            planner = {
                "plan": {"use_vault": True, "tools": [], "needs_current_information": False},
                "semantic": {"intent": "personal_history", "needs_personal_history": True, "reasoning_complexity": "medium", "ambiguity": "low", "confidence": 0.9},
                "fallback": False,
                "telemetry": {},
            }
            server.home_planner_request = lambda *args, **kwargs: planner
            try:
                chat = server.HOME_CHAT_STORE.create()
                enabled = server.home_chat_payload("What is in my Vault?", [], "auto", chat["chat_id"])
                self.assertTrue(enabled["used_vault"])
                self.assertEqual(len(fake.retrieve_calls), 1)
                self.assertEqual(enabled["retrieval"]["candidate_count"], 2)
                trace = enabled["retrieval"]["telemetry"]["home_retrieval"]
                self.assertEqual(trace["original_query"], "What is in my Vault?")
                self.assertEqual(trace["selected_evidence"][0]["chunk_id"], "doc-1#chunk-0")
                self.assertIn("Bounded Vault evidence.", trace["final_context_supplied"])
                event_types = {item["event_type"] for item in server.LIBRARIAN_EVENT_STREAM.read_recent()}
                self.assertIn("RETRIEVAL_STARTED", event_types)
                self.assertIn("RETRIEVAL_RESULT", event_types)

                disabled_chat = server.HOME_CHAT_STORE.create()
                disabled = server.home_chat_payload("What is in my Vault?", [], "never", disabled_chat["chat_id"])
                self.assertFalse(disabled["used_vault"])
                self.assertEqual(len(fake.retrieve_calls), 1)
            finally:
                server.HOME_CHAT_STORE = original_store
                server._home_mcp = original_mcp
                server.home_planner_request = original_planner
                server.LIBRARIAN_EVENT_STREAM = original_events
                server.record_home_event = original_event

    def _anchored_fixture(self, initial_results=None):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        root = Path(temporary.name)
        document = root / "Processed" / "GA_The_Year_AI_Became_My_Workshop_Partner.md"
        document.parent.mkdir(parents=True)
        document.write_text(
            "# The Year AI Stopped Being a Toy and Became My Workshop Partner\n\n"
            "**Project:** Garage Alchemy\n"
            "**Status:** Episode idea / talking-point seed\n"
            "**Possible recording:** Saturday, 31 October 2026\n"
            "**Format:** Personal retrospective\n\n"
            "## The idea\n\n"
            "Around November 2025, with GPT-5.1 arriving, AI conversations began to feel noticeably more useful. "
            "Not that the technology suddenly became perfect, but it started to make sense as something I could "
            "*work with* rather than just play with.\n\n"
            "Over the following year, the real change was learning **how to collaborate with AI**: when to delegate, "
            "when to challenge it, and how to verify the result.\n\n"
            "## Other notes\n\nThe rest of the episode outline.",
            encoding="utf-8",
        )
        record = {
            "document_id": "doc-workshop",
            "page_title": "The Year AI Stopped Being a Toy and Became My Workshop Partner",
            "source_name": document.name,
            "summary": "Local model conversations and knowledge vault history.",
            "processed_path": "Processed/GA_The_Year_AI_Became_My_Workshop_Partner.md",
        }
        unrelated = {
            "chunk_id": "other#chunk-0", "document_id": "other", "title": "Unrelated note",
            "path": "Processed/unrelated.md", "source_path": "Processed/unrelated.md",
            "heading": "Document", "combined_score": 1.9, "content": "Unrelated evidence.",
            "citation_text": "Unrelated note — Document",
        }
        return AnchoredRetrievalMcp(root, [record], [unrelated] if initial_results is None else initial_results), record

    def _run_retrieval(self, mcp, query, world_state={}):
        original_events = server.LIBRARIAN_EVENT_STREAM
        server.LIBRARIAN_EVENT_STREAM = QuietEvents()
        try:
            return server._home_vault_retrieval(
                mcp, query, {"semantic": {}, "world_state": world_state}, history=[],
                limit=5, request_id="test-request", session_id="test-session",
            )
        finally:
            server.LIBRARIAN_EVENT_STREAM = original_events

    def test_original_gpt_5_1_reproduction_recovers_the_idea_section(self):
        mcp, record = self._anchored_fixture(initial_results=[])
        mcp.initial_results = [{
            "chunk_id": "doc-workshop#chunk-0", "document_id": "doc-workshop",
            "title": record["page_title"], "path": record["processed_path"],
            "source_path": record["processed_path"], "heading": record["page_title"],
            "combined_score": 0.9, "content": "The target document header, without the requested section.",
            "citation_text": "The Year AI Stopped Being a Toy and Became My Workshop Partner — title",
        }]
        query = (
            'Search the Knowledge Vault for the document titled "The Year AI Stopped Being a Toy and Became My Workshop Partner". '
            'Retrieve the section titled "The idea". Identify the AI model and the approximate date that marked a turning point '
            'in my AI journey. Quote the supporting passage and provide the source document path. Do not rely on general knowledge.'
        )
        result = self._run_retrieval(mcp, query)
        self.assertEqual(len(result["results"]), 1)
        passage = result["results"][0]
        self.assertEqual(passage["heading"], "The idea")
        self.assertEqual(passage["path"], "Processed/GA_The_Year_AI_Became_My_Workshop_Partner.md")
        self.assertEqual([passage["citation"]["line_start"], passage["citation"]["line_end"]], [8, 12])
        self.assertIn("GPT-5.1", passage["content"])
        self.assertIn("November 2025", passage["content"])
        trace = result["telemetry"]["home_retrieval"]
        self.assertEqual(trace["original_query"], query)
        self.assertEqual(trace["transformed_query"], query)
        self.assertTrue(trace["follow_up"]["attempted"])
        self.assertEqual(trace["selected_evidence"][0]["heading"], "The idea")

    def test_explicit_document_title_and_section_anchors_evidence(self):
        mcp, _ = self._anchored_fixture()
        query = 'Find the document titled "The Year AI Stopped Being a Toy and Became My Workshop Partner" and section titled "The idea".'
        result = self._run_retrieval(mcp, query, world_state=None)
        self.assertEqual([item["heading"] for item in result["results"]], ["The idea"])
        self.assertEqual(result["telemetry"]["home_retrieval"]["explicit_document"], "The Year AI Stopped Being a Toy and Became My Workshop Partner")
        self.assertIsNone(mcp.retrieve_calls[0].get("retrieval_query"))

    def test_explicit_document_without_section_returns_only_that_document(self):
        mcp, _ = self._anchored_fixture(initial_results=[])
        query = 'Retrieve the document titled "The Year AI Stopped Being a Toy and Became My Workshop Partner".'
        result = self._run_retrieval(mcp, query)
        self.assertTrue(result["results"])
        self.assertLessEqual(len(result["results"]), 5)
        self.assertTrue(all(item["path"].endswith("GA_The_Year_AI_Became_My_Workshop_Partner.md") for item in result["results"]))
        self.assertTrue(result["telemetry"]["home_retrieval"]["follow_up"]["attempted"])

    def test_explicit_filename_anchors_document_specific_passages(self):
        mcp, _ = self._anchored_fixture(initial_results=[])
        query = "Retrieve Processed/GA_The_Year_AI_Became_My_Workshop_Partner.md."
        result = self._run_retrieval(mcp, query)
        self.assertTrue(result["results"])
        self.assertTrue(all(item["path"].endswith("GA_The_Year_AI_Became_My_Workshop_Partner.md") for item in result["results"]))

    def test_nonexistent_explicit_document_does_not_substitute_other_evidence(self):
        mcp, _ = self._anchored_fixture()
        query = 'Retrieve the document titled "Imaginary AI Turning Point Notes".'
        result = self._run_retrieval(mcp, query)
        self.assertEqual(result["results"], [])
        self.assertEqual(mcp.retrieve_calls, [])
        self.assertEqual(result["telemetry"]["home_retrieval"]["selected_evidence"], [])

    def test_exploratory_query_keeps_bounded_hybrid_and_subject_hints(self):
        mcp, _ = self._anchored_fixture(initial_results=[])
        query = "What have we discussed about local AI?"
        original_mcp = server._home_mcp
        server._home_mcp = lambda: mcp
        try:
            result = self._run_retrieval(mcp, query, world_state=None)
        finally:
            server._home_mcp = original_mcp
        self.assertEqual(len(mcp.retrieve_calls), 1)
        transformed = mcp.retrieve_calls[0]["retrieval_query"]
        self.assertIn("The Year AI Stopped Being a Toy and Became My Workshop Partner", transformed)
        self.assertFalse(result["telemetry"]["home_retrieval"]["follow_up"]["attempted"])
        self.assertEqual(result["results"], [])


if __name__ == "__main__":
    unittest.main()
