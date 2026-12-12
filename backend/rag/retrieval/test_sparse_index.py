"""Sparse index must find a place's chunks by its Arabic name."""

import os
import sys
from pathlib import Path

BACKEND_DIR = Path(__file__).resolve().parents[2]
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

os.environ.setdefault("DATABASE_URL", "sqlite://")

from rag.retrieval.sparse import SparseIndex  # noqa: E402


class _Store:
    def __init__(self, docs):
        self._docs = docs

    def get_all_documents(self):
        return self._docs


def test_arabic_place_name_in_metadata_finds_the_practical_chunk():
    def doc(doc_id, place_name, name_arabic):
        return {
            "doc_id": doc_id,
            "content": '{"opening_hours": {"daily_hours": "07:00-17:00"}}',
            "metadata": {
                "place_name": place_name,
                "name_arabic": name_arabic,
                "title": place_name,
            },
        }

    store = _Store([
        doc("karnak_001::practical::0", "Karnak Temple Complex", "معبد الكرنك"),
        doc("giza_pyramids_001::practical::0", "Giza Pyramids and Sphinx", "أهرامات الجيزة وأبو الهول"),
        # Filler documents keep the BM25 idf positive for a term that is rare
        # in the corpus, as it is in the real 263-chunk index.
        doc("a_001::practical::0", "A", "مكان"),
        doc("b_001::practical::0", "B", "مكان"),
        doc("c_001::practical::0", "C", "مكان"),
        doc("d_001::practical::0", "D", "مكان"),
    ])
    index = SparseIndex(store=store)
    hits = index.search("كم سعر تذكرة الكرنك؟", top_k=5)
    assert hits, "the Karnak prices chunk should be retrieved"
    assert hits[0]["doc_id"] == "karnak_001::practical::0"
