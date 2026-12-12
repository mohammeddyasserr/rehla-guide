"""D10: "what is in city X?" is answered from the database, not retrieval.

A live reply listed only one of three Sharm El-Sheikh places and leaked
retrieval internals (English names, raw interest keys). The list must be
complete, use the user's language, put must-see places first, and never be a
free-form model summary. These tests stub the data layer, so they are
deterministic and need no database.

Satisfies invariants I16 (complete city list) and I17 (no retrieval internals).
"""

from __future__ import annotations

from types import SimpleNamespace

from agent.tools import place_overview


def _place(place_id, name, name_ar, *, must_see=False, importance=3):
    return {
        "id": place_id,
        "name": name,
        "name_ar": name_ar,
        "must_see": must_see,
        "importance": importance,
        "city": "Sharm El-Sheikh",
    }


PLACES = [
    _place("naama", "Naama Bay", "خليج نعمة", importance=3),
    _place("ras", "Ras Mohammed", "محمية رأس محمد", must_see=True, importance=5),
    _place("market", "Old Market", "السوق القديم", importance=2),
]


def _activity(name_en, name_ar):
    return SimpleNamespace(display_name=lambda lang: name_ar if lang == "ar" else name_en)


def _stub(monkeypatch):
    monkeypatch.setattr(place_overview, "find_city_names", lambda text: ["Sharm El-Sheikh"])
    monkeypatch.setattr(
        place_overview,
        "get_places",
        lambda city=None: list(PLACES),
    )
    monkeypatch.setattr(
        place_overview,
        "activities_for_cities",
        lambda cities: [_activity("Evening walk", "تمشية مسائية")],
    )


def test_every_place_and_activity_is_listed_in_arabic_with_must_sees_first(monkeypatch):
    _stub(monkeypatch)

    text = place_overview.build_places_overview(
        "عاوز اعرف الاماكن السياحيه الي في شرم الشيخ و ايه الانشطه الي هناك", "ar"
    )

    assert text is not None
    # All three places, with Arabic names, not just the first retrieval hit.
    assert "محمية رأس محمد" in text
    assert "خليج نعمة" in text
    assert "السوق القديم" in text
    assert "تمشية مسائية" in text
    # Must-see comes first.
    assert text.index("محمية رأس محمد") < text.index("خليج نعمة")
    # No English place names or retrieval internals leak.
    for leaked in ("Ras Mohammed", "Naama Bay", "Interests:", "Suggested days", "city_cairo"):
        assert leaked not in text


def test_english_question_uses_english_names(monkeypatch):
    _stub(monkeypatch)

    text = place_overview.build_places_overview("places in Sharm El-Sheikh", "en")

    assert text is not None
    assert "Ras Mohammed" in text
    assert "Naama Bay" in text
    assert "خليج نعمة" not in text


def test_natural_list_phrasings_use_the_database(monkeypatch):
    _stub(monkeypatch)

    for question in (
        "What can I see in Sharm El-Sheikh?",
        "What should I do in Sharm El-Sheikh?",
        "What is there to see in Sharm El-Sheikh?",
        "Must-see sights in Sharm El-Sheikh",
    ):
        text = place_overview.build_places_overview(question, "en")
        assert text is not None, question
        assert "Ras Mohammed" in text, question


def test_non_list_question_is_not_hijacked(monkeypatch):
    _stub(monkeypatch)

    assert place_overview.build_places_overview("ما أفضل وقت لزيارة شرم الشيخ؟", "ar") is None


def test_unknown_city_is_not_answered(monkeypatch):
    _stub(monkeypatch)
    monkeypatch.setattr(place_overview, "find_city_names", lambda text: [])

    assert place_overview.build_places_overview("places in Atlantis", "en") is None


def test_database_error_falls_through_instead_of_breaking_the_turn(monkeypatch):
    def explode(*args, **kwargs):
        raise RuntimeError("no such table: places")

    monkeypatch.setattr(place_overview, "find_city_names", lambda text: ["Cairo"])
    monkeypatch.setattr(place_overview, "get_places", explode)

    assert place_overview.build_places_overview("places in Cairo", "en") is None
