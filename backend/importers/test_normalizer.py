"""Dry-run normalization tests against the 28-place source dataset.

No database or Chroma connection is made. If the dataset is not present, the
dataset-dependent tests are skipped rather than silently passing.
"""

import contextlib
import io
import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from importers.normalize import NormalizationResult, normalize_dataset
from importers.run import build_report, load_dataset, main

DATASET_PATH = Path(
    os.getenv(
        "REHLA_DATASET_PATH",
        r"D:\Egypt-AI-Tourism-Guide\data\rehlaai_rag_data_enhanced.json",
    )
)
DATASET_AVAILABLE = DATASET_PATH.exists()


@unittest.skipUnless(DATASET_AVAILABLE, f"Source dataset not found at {DATASET_PATH}")
class DatasetNormalizationTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.dataset, cls.sha256, _ = load_dataset(DATASET_PATH)
        cls.result = normalize_dataset(
            cls.dataset,
            source_file=str(DATASET_PATH),
            source_sha256=cls.sha256,
            batch_id="test-dry-run",
        )
        cls.by_id = {place["external_id"]: place for place in cls.result.places}

    def test_all_28_places_are_normalized_without_rejections(self):
        self.assertEqual(len(self.result.places), 28)
        self.assertEqual(self.result.errors, [])
        self.assertEqual(len(self.by_id), 28)
        self.assertEqual(
            {place["external_id"] for place in self.result.places},
            {place.get("place_id") or place.get("id") for place in self.dataset["places"]},
        )

    def test_every_import_stays_inactive_and_has_no_documents(self):
        for place in self.result.places:
            self.assertFalse(place["is_active"], place["external_id"])
            self.assertEqual(place["documents"], [], place["external_id"])

    def test_bilingual_names_and_descriptions_are_preserved(self):
        for place in self.result.places:
            self.assertTrue(place["name"], place["external_id"])
            self.assertTrue(place["name_ar"], place["external_id"])
            self.assertTrue(place["description"], place["external_id"])
            self.assertTrue(place["description_ar"], place["external_id"])

    def test_no_child_prices_are_invented(self):
        for place in self.result.places:
            self.assertEqual(
                [key for key in place["ticket_price"] if key.endswith("_child")],
                [],
                place["external_id"],
            )

    def test_no_ticket_rows_never_become_zero_prices(self):
        for place in self.result.places:
            if place["price_status"] in {"unavailable", "conflicting", "free_unconfirmed", "unknown"}:
                prices = place["place_metadata"]["raw"].get("prices")
                tickets = prices.get("tickets") if isinstance(prices, dict) else None
                if not tickets:
                    self.assertEqual(place["ticket_price"], {}, place["external_id"])

    def test_giza_keeps_conflicting_status_and_raw_ticket(self):
        place = self.by_id["giza_pyramids_001"]
        self.assertEqual(place["price_status"], "conflicting")
        self.assertEqual(place["ticket_price"]["foreigner_adult"]["amount"], 1000)
        self.assertEqual(place["ticket_price"]["egyptian_adult"]["amount"], 100)
        raw = place["place_metadata"]["raw"]["prices"]
        self.assertEqual(raw["confidence"], "conflicting")
        self.assertEqual(len(raw["tickets"]), 1)

    def test_saqqara_selects_area_entry_not_addons_or_inclusive_ticket(self):
        place = self.by_id["saqqara_001"]
        selection = place["place_metadata"]["normalization"]["price_selection"]
        self.assertEqual(selection["selected_ticket"], "Saqqara area")
        self.assertEqual(place["ticket_price"]["egyptian_adult"]["amount"], 30)
        self.assertEqual(place["ticket_price"]["foreigner_adult"]["amount"], 600)
        rejected_names = {item["name"] for item in selection["rejected_tickets"]}
        self.assertIn("Inclusive ticket", rejected_names)
        self.assertEqual(len(place["place_metadata"]["raw"]["prices"]["tickets"]), 7)

    def test_citadel_selects_area_entry_not_cart(self):
        place = self.by_id["citadel_001"]
        selection = place["place_metadata"]["normalization"]["price_selection"]
        self.assertEqual(selection["selected_ticket"], "Area entry")
        self.assertEqual(place["ticket_price"]["foreigner_adult"]["amount"], 550)

    def test_sultan_hassan_explicit_zero_is_preserved_but_not_treated_as_free(self):
        place = self.by_id["sultan_hassan_001"]
        self.assertEqual(place["price_status"], "known")
        self.assertEqual(place["ticket_price"]["egyptian_adult"]["amount"], 0)
        self.assertTrue(place["place_metadata"]["flags"]["egyptian_adult_zero"])
        self.assertNotEqual(place["price_status"], "free")

    def test_foreigner_only_prices_are_flagged(self):
        for place_id in ("gem_001", "egyptian_museum_001", "qaitbay_001", "kom_shoqafa_001"):
            place = self.by_id[place_id]
            self.assertEqual(place["price_status"], "foreigner_only", place_id)
            self.assertIn("foreigner_adult", place["ticket_price"], place_id)
            self.assertNotIn("egyptian_adult", place["ticket_price"], place_id)

    def test_bibliotheca_conflicting_prices_are_not_confident(self):
        place = self.by_id["bibliotheca_001"]
        self.assertEqual(place["price_status"], "conflicting")
        self.assertEqual(place["ticket_price"], {})

    def test_unknown_hours_are_not_treated_as_closed(self):
        for place_id in ("al_azhar_001", "colossi_memnon_001", "ras_mohammed_001", "st_catherine_001"):
            place = self.by_id[place_id]
            self.assertEqual(place["opening_hours"], {}, place_id)
            self.assertNotEqual(place["hours_status"], "derived", place_id)
            self.assertIn(
                place["hours_status"],
                {"conditional", "trip_based", "unknown", "conflicting"},
                place_id,
            )

    def test_simple_clock_range_becomes_weekday_map(self):
        place = self.by_id["giza_pyramids_001"]
        self.assertEqual(place["hours_status"], "derived")
        self.assertEqual(set(place["opening_hours"]), {
            "monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday"
        })
        self.assertEqual(place["opening_hours"]["monday"], {"open": "07:00", "close": "17:00"})

    def test_conditional_and_trip_hours_are_classified(self):
        expected = {
            "khan_khalili_001": "conditional",
            "moez_street_001": "conditional",
            "coptic_cairo_001": "conditional",
            "nubian_village_001": "conditional",
            "st_catherine_001": "conditional",
            "colossi_memnon_001": "unknown",
            "ras_mohammed_001": "trip_based",
            "giftun_001": "trip_based",
            "bibliotheca_001": "conflicting",
        }
        for place_id, status in expected.items():
            self.assertEqual(self.by_id[place_id]["hours_status"], status, place_id)

    def test_durations_below_90_are_preserved_not_inflated(self):
        below = {
            place["external_id"]: place["average_visit"]
            for place in self.result.places
            if place["average_visit"] is not None and place["average_visit"] < 90
        }
        self.assertEqual(
            below,
            {
                "al_azhar_001": 60,
                "sultan_hassan_001": 60,
                "colossi_memnon_001": 30,
                "high_dam_001": 45,
            },
        )

    def test_report_declares_zero_writes(self):
        report = build_report(
            self.result,
            source=DATASET_PATH,
            source_sha256=self.sha256,
            dataset_meta=self.dataset.get("_meta", {}),
            batch_id="test-dry-run",
        )
        self.assertEqual(report["summary"]["places_normalized"], 28)
        self.assertEqual(report["summary"]["places_rejected"], 0)
        self.assertEqual(
            report["writes"],
            {
                "database_writes": 0,
                "activations": 0,
                "deletions": 0,
                "chroma_writes": 0,
            },
        )
        self.assertEqual(report["places"][0]["is_active"], False)

    def test_cli_dry_run_writes_report_and_no_database(self):
        with tempfile.TemporaryDirectory() as directory:
            report_path = Path(directory) / "dry_run.json"
            output = io.StringIO()
            with contextlib.redirect_stdout(output):
                code = main([
                    "--source", str(DATASET_PATH),
                    "--report", str(report_path),
                ])
            self.assertEqual(code, 0)
            self.assertTrue(report_path.exists())
            report = json.loads(report_path.read_text(encoding="utf-8"))
            self.assertEqual(report["summary"]["places_normalized"], 28)
            self.assertEqual(report["writes"]["database_writes"], 0)
            self.assertIn("Dry-run complete", output.getvalue())


class ImporterSafetyTests(unittest.TestCase):
    def test_apply_refuses_without_staging_confirmation(self):
        result = NormalizationResult()
        with patch.dict(os.environ, {"REHLA_STAGING_CONFIRMED": "0"}, clear=False):
            with self.assertRaises(RuntimeError):
                from importers.run import _apply_places

                _apply_places(result, batch_id="batch-1")


if __name__ == "__main__":
    unittest.main()
