"""Validate the EN/AR retrieval comparison query set without touching Chroma."""

import unittest
from pathlib import Path

from rag.eval.compare import PLACE_HINTS, _doc_place_id, _match_rank, load_queries

QUERIES = Path(__file__).with_name("queries.json")


class RetrievalQuerySetTests(unittest.TestCase):
    def test_query_set_covers_both_languages_and_both_types(self):
        data = load_queries(QUERIES)
        queries = data["queries"]
        languages = {query["language"] for query in queries}
        types = {query["type"] for query in queries}
        self.assertEqual(languages, {"en", "ar"})
        self.assertEqual(types, {"place", "not_for_rag"})
        self.assertGreaterEqual(sum(1 for q in queries if q["type"] == "place"), 20)
        self.assertGreaterEqual(sum(1 for q in queries if q["type"] == "not_for_rag"), 2)

    def test_every_expected_place_has_a_hint(self):
        data = load_queries(QUERIES)
        expected = {
            place_id
            for query in data["queries"]
            for place_id in query.get("expected_place_ids", [])
        }
        self.assertTrue(expected)
        self.assertEqual(expected - set(PLACE_HINTS), set())

    def test_not_for_rag_queries_do_not_expect_places(self):
        data = load_queries(QUERIES)
        for query in data["queries"]:
            if query["type"] == "not_for_rag":
                self.assertEqual(query.get("expected_place_ids"), [])

    def test_dataset_doc_id_prefix_is_used_as_place_id(self):
        class Document:
            doc_id = "abu_simbel_001::overview::1"
            content = "A temple carved into the rock."

        self.assertEqual(_doc_place_id(Document()), "abu_simbel_001")
        rank, matched = _match_rank(
            {"expected_place_ids": ["abu_simbel_001"]}, [Document()]
        )
        self.assertEqual((rank, matched), (1, 1))

    def test_opaque_pdf_doc_id_does_not_fake_a_place_match(self):
        class Document:
            doc_id = "f" * 40
            content = "A generic document."

        self.assertIsNone(_doc_place_id(Document()))


if __name__ == "__main__":
    unittest.main()
