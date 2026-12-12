"""A topic the guide has no records for must be named, not answered randomly.

The knowledge base has no visa/weather/safety records. Hybrid retrieval still
returns the nearest city overviews, so the extractive fallback used to print
unrelated cities. These tests pin the honest-gap check and make sure it does
not fire for topics the evidence does cover.
"""

from rag.relevance import unsupported_topic


def _city_doc(name, description, name_arabic=""):
    return {
        "doc_id": f"city_{name.lower()}::overview::0",
        "content": (
            f"City: {name}\nRegion: Egypt\n"
            f"Description: {description}"
        ),
        "metadata": {"title": name, "city": name, "name_arabic": name_arabic},
    }


CITY_DOCS = [
    _city_doc(
        "Cairo",
        "Egypt's capital with pharaonic, Coptic, Islamic and modern heritage.",
        "القاهرة",
    ),
    _city_doc(
        "Luxor",
        "Ancient Thebes with Karnak, Luxor Temple and the Valley of the Kings.",
        "الأقصر",
    ),
]


def test_visa_question_without_visa_evidence_is_named_as_a_gap():
    assert unsupported_topic("هل أحتاج فيزا لمصر؟", CITY_DOCS) == "visa"
    assert unsupported_topic("Do I need a visa for Egypt?", CITY_DOCS) == "visa"


def test_weather_and_safety_questions_are_named_as_gaps():
    assert unsupported_topic("إيه الطقس في الأقصر في ديسمبر؟", CITY_DOCS) == "weather"
    assert unsupported_topic("هل الأقصر آمنة للسياح؟", CITY_DOCS) == "safety"


def test_a_topic_the_evidence_mentions_is_not_a_gap():
    doc = _city_doc(
        "Cairo",
        "The city is generally safe for tourists; entry requires a visa on arrival.",
    )
    assert unsupported_topic("هل أحتاج فيزا لمصر؟", [doc]) is None
    assert unsupported_topic("هل القاهرة آمنة؟", [doc]) is None


def test_ordinary_place_questions_are_not_treated_as_gaps():
    for question in (
        "كم سعر تذكرة معبد الكرنك؟",
        "ما مواعيد زيارة متحف الأقصر؟",
        "إيه أفضل الأماكن في الأقصر؟",
        "اقترح أنشطة للأطفال في القاهرة",
    ):
        assert unsupported_topic(question, CITY_DOCS) is None, question
