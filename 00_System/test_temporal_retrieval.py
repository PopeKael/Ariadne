import sys
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parent))
import ariadne_mcp as mcp
from temporal_retrieval import resolve_window, source_date


class TemporalRetrievalTests(unittest.TestCase):
    now = datetime(2026, 12, 20, 21, tzinfo=timezone(timedelta(hours=7)))

    def test_local_calendar_and_rolling_windows(self):
        cases = {
            "yesterday": ("2026-12-19", "2026-12-19"),
            "last week": ("2026-12-07", "2026-12-13"),
            "past seven days": ("2026-12-14", "2026-12-20"),
            "2026-12-14 to 2026-12-19": ("2026-12-14", "2026-12-19"),
            "December 14 to December 19, 2026": ("2026-12-14", "2026-12-19"),
        }
        for query, expected in cases.items():
            with self.subTest(query=query):
                window = resolve_window(query, self.now)
                self.assertEqual((window["start"], window["end"]), expected)
                self.assertEqual(window["timezone"], "UTC+07:00")

    def test_index_and_modified_dates_are_not_work_dates(self):
        record = {"chronology": {"modified": {"value": "2026-12-19"},
                                 "ingested": {"value": "2026-12-20"}}}
        self.assertEqual(source_date(record), (None, None))
        record["chronology"]["source_date"] = {"value": "2026-12-11", "provenance": "published"}
        self.assertEqual(source_date(record)[0].isoformat(), "2026-12-11")

    def test_filter_before_ranking_and_keep_provenance(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            records = []
            for name, day in [("Ariadne", "2026-12-11"), ("Other", "2026-12-19")]:
                path = root / (name + ".md")
                path.write_text(f"# {name}\n\nThe {name} project tested its deployment.", encoding="utf-8")
                records.append({"document_id": name, "page_title": name,
                                "source_type": "markdown", "processed_path": path.name,
                                "chronology": {"source_date": {"value": day, "provenance": "created"}}})
            with patch.object(mcp, "ROOT", root), \
                 patch.object(mcp, "load_library", return_value=records), \
                 patch.object(mcp, "processed_path", side_effect=lambda r: root / r["processed_path"]), \
                 patch.object(mcp, "resolve_window", side_effect=lambda q: resolve_window(q, self.now)), \
                 patch.object(mcp, "embedding_index", side_effect=AssertionError("index should not be loaded")):
                result = mcp.retrieve_evidence({"query": "What did we work on last week?"})
                self.assertEqual([r["document_id"] for r in result["results"]], ["Ariadne"])
                self.assertEqual(result["results"][0]["date_provenance"], "created")
                specific = mcp.retrieve_evidence({"query": "Ariadne yesterday"})
                self.assertEqual(specific["results"], [])


if __name__ == "__main__":
    unittest.main()
