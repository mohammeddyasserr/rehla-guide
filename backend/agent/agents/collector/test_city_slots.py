"""Ordered city-slot merging (G3).

Later city mentions merge; only explicit replace/remove language changes the
list; unrelated questions never reset the slots.
"""

from __future__ import annotations

import os
import sys
import unittest
from pathlib import Path

BACKEND_DIR = Path(__file__).resolve().parents[3]
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

os.environ.setdefault("DATABASE_URL", "sqlite://")

from agent.agents.collector.city_slots import city_list, merge_city_slots  # noqa: E402
from agent.agents.collector.extraction import extract_trip_updates  # noqa: E402
from agent.tools.city_registry import (  # noqa: E402
    asks_for_all_places,
    asks_for_everything,
)


class MergeCitySlotsTests(unittest.TestCase):
    def test_later_city_mention_appends(self):
        merged = merge_city_slots(
            {"cities": ["Cairo"], "destination": "Cairo"},
            {"cities": ["Luxor"], "destination": "Luxor", "destination_op": "merge"},
        )
        self.assertEqual(merged["cities"], ["Cairo", "Luxor"])
        self.assertEqual(merged["destination"], "Cairo, Luxor")

    def test_repeated_city_is_deduplicated(self):
        merged = merge_city_slots(
            {"cities": ["Luxor"], "destination": "Luxor"},
            {"cities": ["Luxor", "Aswan"], "destination_op": "merge"},
        )
        self.assertEqual(merged["cities"], ["Luxor", "Aswan"])

    def test_explicit_replace_keeps_only_the_new_cities(self):
        merged = merge_city_slots(
            {"cities": ["Cairo"], "destination": "Cairo"},
            {"cities": ["Aswan"], "destination_op": "replace"},
        )
        self.assertEqual(merged["cities"], ["Aswan"])
        self.assertEqual(merged["destination"], "Aswan")

    def test_explicit_remove_drops_only_that_city(self):
        merged = merge_city_slots(
            {"cities": ["Cairo", "Luxor"], "destination": "Cairo, Luxor"},
            {"cities": ["Luxor"], "destination_op": "remove"},
        )
        self.assertEqual(merged["cities"], ["Cairo"])
        self.assertEqual(merged["destination"], "Cairo")

    def test_legacy_destination_is_merged_too(self):
        merged = merge_city_slots(
            {"cities": ["Cairo"], "destination": "Cairo"},
            {"destination": "Luxor"},
        )
        self.assertEqual(merged["cities"], ["Cairo", "Luxor"])

    def test_country_scope_replaces_the_city_list(self):
        merged = merge_city_slots(
            {"cities": ["Cairo"], "destination": "Cairo"},
            {"destination_scope": "country", "destination_op": "replace"},
        )
        self.assertEqual(merged["cities"], [])
        self.assertEqual(merged["destination"], "Egypt")
        self.assertEqual(merged["destination_scope"], "country")

    def test_city_list_derives_from_legacy_destination(self):
        self.assertEqual(city_list({"destination": "Luxor, Aswan"}), ["Luxor", "Aswan"])
        self.assertEqual(city_list({"destination": "Egypt"}), [])


class AllScopeExtractionTests(unittest.TestCase):
    """G2: "everything"/"all cities" means every active DB city."""

    COUNTRY_PHRASES = (
        "كل حاجة في مصر",
        "كل المدن",
        "مصر كلها",
        "everything",
        "all cities",
        "all places",
        "عاوز اروح كل حاجة في مصر",
    )

    def test_all_city_words_mean_every_db_city(self):
        for text in self.COUNTRY_PHRASES:
            with self.subTest(text=text):
                updates = extract_trip_updates(text)
                self.assertEqual(updates.get("destination"), "Egypt")
                self.assertEqual(updates.get("destination_scope"), "country")
                self.assertEqual(updates.get("destination_op"), "replace")
                # The country resolves to the registry list downstream; the
                # extraction itself never hard-codes city names.
                self.assertNotIn("cities", updates)

    def test_all_places_without_a_city_is_still_country_scope(self):
        for text in ("كل الأماكن", "all places"):
            with self.subTest(text=text):
                self.assertTrue(asks_for_everything(text))
                self.assertTrue(asks_for_all_places(text))
                self.assertEqual(extract_trip_updates(text)["destination"], "Egypt")

    def test_all_places_with_cities_is_not_country_scope(self):
        for text in (
            "كل أماكن الأقصر وأسوان",
            "كل اماكن الاقصر و اسوان",
            "all places in Luxor and Aswan",
        ):
            with self.subTest(text=text):
                updates = extract_trip_updates(text)
                self.assertNotEqual(updates.get("destination"), "Egypt")
                self.assertEqual(updates.get("cities"), ["Luxor", "Aswan"])
                self.assertEqual(updates.get("destination"), "Luxor, Aswan")
                # "All places in X and Y" re-scopes rather than appending.
                self.assertEqual(updates.get("destination_op"), "replace")

    def test_sightseeing_words_are_not_an_interest_filter(self):
        for text in (
            "كل المعالم",
            "المعالم السياحية",
            "أماكن سياحية",
            "tourist attractions",
            "سياحة",
            "معالم",
        ):
            with self.subTest(text=text):
                updates = extract_trip_updates(text)
                self.assertEqual(updates.get("interests"), [])
                # A sightseeing answer is not a stored interest and must never
                # be echoed back as one.
                self.assertNotIn(text, updates.get("interests") or [])
                # "كل المعالم" means all places, not all cities.
                self.assertFalse(asks_for_everything(text))

    def test_all_places_is_an_all_places_signal_not_a_city_scope(self):
        self.assertFalse(asks_for_everything("كل المعالم"))
        self.assertTrue(asks_for_all_places("كل المعالم"))
        self.assertFalse(asks_for_everything("كل معالم الأقصر"))
        self.assertTrue(asks_for_all_places("كل معالم الأقصر"))


class MultiCityExtractionTests(unittest.TestCase):
    VARIANTS = (
        "الأقصر و أسوان",
        "Luxor and Aswan",
        "الاقصر + اسوان",
        "في الأقصر وأسوان",
    )

    def test_every_multi_city_spelling_yields_both(self):
        for text in self.VARIANTS:
            with self.subTest(text=text):
                updates = extract_trip_updates(text)
                self.assertEqual(updates["cities"], ["Luxor", "Aswan"])
                self.assertEqual(updates["destination"], "Luxor, Aswan")

    def test_unrelated_question_does_not_touch_the_slots(self):
        updates = extract_trip_updates("كم سعر تذكرة المتحف؟")
        self.assertNotIn("cities", updates)
        self.assertNotIn("destination", updates)

    def test_remove_signal_is_recorded(self):
        updates = extract_trip_updates("شيل الأقصر")
        self.assertEqual(updates["cities"], ["Luxor"])
        self.assertEqual(updates["destination_op"], "remove")
        self.assertNotIn("destination", updates)

    def test_replace_signal_is_recorded(self):
        updates = extract_trip_updates("بدل الوجهة إلى أسوان")
        self.assertEqual(updates["cities"], ["Aswan"])
        self.assertEqual(updates["destination_op"], "replace")

    def test_country_scope_is_recorded(self):
        updates = extract_trip_updates("عاوز خطة في مصر")
        self.assertEqual(updates["destination"], "Egypt")
        self.assertEqual(updates["destination_scope"], "country")

    def test_old_cairo_is_not_country_scope(self):
        updates = extract_trip_updates("عاوز خطة في مصر القديمة")
        self.assertNotEqual(updates.get("destination"), "Egypt")
        self.assertNotIn("destination_scope", updates)


if __name__ == "__main__":
    unittest.main()
