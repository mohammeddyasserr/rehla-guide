"""Arabic city query expansion tests.

These are pure, fast tests: no model, no Chroma, no database.
"""

from rag.query_expansion import detect_query_cities, expand_query


def test_arabic_luxor_query_appends_canonical_city():
    query = "إيه أشهر المعالم السياحية في الأقصر؟"
    expanded = expand_query(query)
    assert expanded.startswith(query)
    assert "Luxor" in expanded


def test_arabic_variants_for_cairo_giza_aswan():
    assert "Cairo" in expand_query("أشهر الأماكن السياحية في القاهرة؟")
    assert "Giza" in expand_query("رشح لي أماكن سياحية في الجيزة.")
    assert "Aswan" in expand_query("إيه أفضل الأماكن السياحية في أسوان؟")


def test_alef_and_ta_marbuta_variants_are_recognised():
    # "الاقصر" (plain alef) and "اسوان" (alef without hamza) are common.
    assert "Luxor" in expand_query("أهم المعالم في الاقصر")
    assert "Aswan" in expand_query("أهم المعالم في اسوان")


def test_english_query_is_unchanged():
    query = "What are the most famous tourist attractions in Luxor?"
    assert expand_query(query) == query


def test_existing_english_city_name_is_not_duplicated():
    query = "أهم الأماكن في الأقصر Luxor"
    expanded = expand_query(query)
    assert expanded.startswith(query)
    assert expanded.count("Luxor") == 1


def test_non_city_arabic_query_keeps_text_and_adds_topic_terms():
    query = "إيه أفضل الأماكن التاريخية؟"
    expanded = expand_query(query)
    assert expanded.startswith(query)
    assert "attractions" in expanded


def test_detect_query_cities_returns_canonical_names_once():
    assert detect_query_cities("القاهرة والجيزة") == ["Cairo", "Giza"]
    assert detect_query_cities("Luxor and Aswan") == ["Luxor", "Aswan"]
    assert detect_query_cities("no city here") == []
