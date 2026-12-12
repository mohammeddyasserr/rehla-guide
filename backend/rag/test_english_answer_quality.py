"""English answers must not leak Arabic script or Arabic punctuation.

Live English probing found bilingual names copied into headings
(``Cairo (القاهرة)``), Arabic-only chunks presented as English evidence, and
the Arabic semicolon ``؛`` joining practical fields in English replies. These
tests pin the language-aware cleaning at the retrieval and prompt boundary.
"""

from __future__ import annotations

import os
import sys
from pathlib import Path

BACKEND_DIR = Path(__file__).resolve().parents[1]
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

os.environ.setdefault("DATABASE_URL", "sqlite://")

from rag.relevance import (  # noqa: E402
    document_label,
    english_text,
    readable_content,
    unsupported_topic,
)
from agent.agents.rag import rag as rag_module  # noqa: E402

ARABIC = "\u0627\u0644\u0642\u0627\u0647\u0631\u0629"


def _practical(content: str) -> dict:
    return {
        "doc_id": "place_cairo::practical::0",
        "content": content,
        "metadata": {"place_name": f"Cairo ({ARABIC})", "city": "Cairo"},
    }


def test_practical_content_uses_english_separator_and_drops_arabic_name():
    document = _practical(
        '{"opening_hours": {"daily_hours": "07:00-17:00"},'
        ' "prices": {"currency": "EGP", "tickets": ['
        '{"name": "\u062a\u0630\u0643\u0631\u0629", "foreigner_adult": 450}]}}'
    )

    text = readable_content(document, "en")

    assert "؛" not in text
    assert "; " in text
    assert "07:00-17:00" in text
    assert "450" in text
    assert not any("\u0600" <= char <= "\u06ff" for char in text)


def test_practical_content_keeps_arabic_separator_for_arabic():
    document = _practical(
        '{"opening_hours": {"daily_hours": "07:00-17:00"},'
        ' "prices": {"currency": "EGP", "tickets": ['
        '{"name": "\u062a\u0630\u0643\u0631\u0629", "foreigner_adult": 450}]}}'
    )

    text = readable_content(document, "ar")

    assert "؛ " in text
    assert "\u062a\u0630\u0643\u0631\u0629" in text


def test_english_text_strips_bilingual_parentheticals_and_arabic_lines():
    value = (
        f"Cairo ({ARABIC})\n"
        "Description: Egypt's capital.\n"
        f"{ARABIC} عاصمة مصر\n"
        f"Giza Pyramids and Sphinx ({ARABIC})"
    )

    text = english_text(value)

    assert text.splitlines()[0] == "Cairo"
    assert "Giza Pyramids and Sphinx" in text
    assert not any("\u0600" <= char <= "\u06ff" for char in text)


def test_document_label_removes_arabic_from_english_heading():
    document = {
        "doc_id": "place_cairo::overview::0",
        "content": "Description: Egypt's capital.",
        "metadata": {"place_name": f"Cairo ({ARABIC})", "title": f"Cairo ({ARABIC})"},
    }

    label = document_label(document, "en")

    assert label.startswith("Cairo")
    assert not any("\u0600" <= char <= "\u06ff" for char in label)


def test_format_evidence_gives_the_model_english_only_content():
    practical = _practical(
        '{"opening_hours": {"daily_hours": "07:00-17:00"},'
        ' "prices": {"currency": "EGP", "tickets": ['
        '{"name": "\u062a\u0630\u0643\u0631\u0629", "foreigner_adult": 450}]}}'
    )
    arabic_only = {
        "doc_id": "place_sphinx::overview::0",
        "content": f"{ARABIC} وصف عربي بالكامل",
        "metadata": {"place_name": f"Sphinx ({ARABIC})"},
    }
    compact = {"documents": [practical, arabic_only]}

    evidence = rag_module._format_evidence(compact, "en")

    assert "Opening hours" in evidence
    assert "450" in evidence
    assert "؛" not in evidence
    # A document that becomes empty in English is omitted entirely.
    assert f"Sphinx ({ARABIC})" not in evidence
    assert not any("\u0600" <= char <= "\u06ff" for char in evidence)


def _city_doc(name: str) -> dict:
    return {
        "doc_id": f"city_{name.lower()}::overview::0",
        "content": f"City: {name}\nDescription: Egypt.",
        "metadata": {"title": name, "city": name},
    }


def test_restaurant_hotel_and_transport_questions_name_the_gap():
    docs = [_city_doc("Cairo"), _city_doc("Luxor")]

    assert unsupported_topic("What is the best restaurant in Cairo?", docs) == "restaurant"
    assert unsupported_topic("Can you book a hotel for me in Cairo?", docs) == "hotel"
    assert unsupported_topic("How do I get from Cairo to Giza?", docs) == "transport"


def test_transport_evidence_with_a_taxi_detail_covers_the_topic():
    docs = [
        {
            "doc_id": "place_cairo::practical::0",
            "content": '{"transport": "Take a taxi or the metro"}',
            "metadata": {"place_name": "Cairo"},
        }
    ]

    assert unsupported_topic("How do I get from Cairo to Giza?", docs) is None


def test_uncovered_entity_is_named_before_answering():
    docs = [_city_doc("Cairo")]

    assert rag_module._uncovered_entity("What is the capital of France?", docs).casefold() == "france"
    assert rag_module._uncovered_entity("What is the capital of Egypt?", docs) is None
