"""Arabic/English place and multi-city matching tests (no database needed)."""

import os
import sys
import unittest
from pathlib import Path
from unittest.mock import patch

BACKEND_DIR = Path(__file__).resolve().parents[3]
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

os.environ.setdefault("DATABASE_URL", "sqlite://")

from agent.tools.places_tools import (
    match_place_name,
    normalize_name,
    resolve_city_names,
)


PLACES = [
    {
        "id": "1",
        "name": "Cairo Tower",
        "name_ar": "برج القاهرة",
    },
    {
        "id": "2",
        "name": "Giza Pyramids",
        "name_ar": "أهرامات الجيزة",
    },
]


class ArabicNameMatchingTests(unittest.TestCase):
    def test_arabic_name_matches_with_taa_marbuta_variant(self):
        result = match_place_name("برج القاهره", PLACES)
        self.assertEqual(result["status"], "exact_match")
        self.assertEqual(result["place"]["id"], "1")

    def test_arabic_name_matches_ignoring_hamza_variants(self):
        result = match_place_name("اهرامات الجيزة", PLACES)
        self.assertEqual(result["status"], "exact_match")
        self.assertEqual(result["place"]["id"], "2")

    def test_arabic_diacritics_are_ignored(self):
        self.assertEqual(normalize_name("بَرْج القَاهِرَة"), normalize_name("برج القاهرة"))

    def test_english_name_still_matches(self):
        result = match_place_name("cairo tower", PLACES)
        self.assertEqual(result["status"], "exact_match")
        self.assertEqual(result["place"]["id"], "1")


class MuseumDisambiguationTests(unittest.TestCase):
    MUSEUMS = [
        {
            "id": "1",
            "name": "Egyptian Museum in Tahrir",
            "name_ar": "المتحف المصري بالتحرير",
        },
        {
            "id": "2",
            "name": "Grand Egyptian Museum",
            "name_ar": "المتحف المصري الكبير",
        },
        {
            "id": "3",
            "name": "National Museum of Egyptian Civilization (NMEC)",
            "name_ar": "المتحف القومي للحضارة المصرية",
        },
    ]

    def test_short_name_does_not_fuzzy_match_a_different_museum(self):
        result = match_place_name("المتحف المصري", self.MUSEUMS)
        ids = {place["id"] for place in result.get("candidates") or []}
        if "place" in result:
            ids.add(result["place"]["id"])
        self.assertTrue(ids)
        self.assertNotIn("3", ids)
        self.assertTrue(ids <= {"1", "2"})

    def test_full_name_picks_the_grand_museum(self):
        result = match_place_name("المتحف المصري الكبير", self.MUSEUMS)
        place = result.get("place") or (result.get("candidates") or [{}])[0]
        self.assertEqual(place.get("id"), "2")


class MultiCityResolutionTests(unittest.TestCase):
    CITIES = ["Cairo", "Giza", "Luxor", "Aswan"]

    def _resolve(self, destination):
        with patch(
            "agent.tools.places_tools._active_cities",
            return_value=self.CITIES,
        ):
            return resolve_city_names(object(), destination)

    def test_two_english_cities_are_both_resolved(self):
        self.assertEqual(
            self._resolve("Cairo and Giza"), ["Cairo", "Giza"]
        )

    def test_two_arabic_cities_are_both_resolved(self):
        self.assertEqual(
            self._resolve("القاهرة والجيزة"), ["Cairo", "Giza"]
        )

    def test_city_with_country_suffix_is_resolved(self):
        self.assertEqual(self._resolve("Cairo, Egypt"), ["Cairo"])

    def test_country_level_destination_spans_all_cities(self):
        self.assertEqual(self._resolve("Egypt"), self.CITIES)
        self.assertEqual(self._resolve("مصر"), self.CITIES)

    def test_unknown_city_returns_no_match(self):
        self.assertEqual(self._resolve("Atlantis"), [])


if __name__ == "__main__":
    unittest.main()
