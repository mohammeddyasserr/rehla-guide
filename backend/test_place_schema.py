import os
import unittest

os.environ.setdefault("DATABASE_URL", "sqlite://")

from pydantic import ValidationError

from models.place import Place
from routes.places import PlacePayload, PlaceUpdatePayload


class PlaceModelSchemaTests(unittest.TestCase):
    def test_new_columns_are_mapped(self):
        columns = Place.__table__.c
        for name in (
            "external_id",
            "name_ar",
            "description_ar",
            "metadata",
            "price_status",
            "hours_status",
        ):
            self.assertIn(name, columns, name)
        self.assertIs(Place.place_metadata.property.columns[0], columns["metadata"])

    def test_price_and_hours_status_columns_are_not_nullable(self):
        self.assertFalse(Place.__table__.c.price_status.nullable)
        self.assertFalse(Place.__table__.c.hours_status.nullable)
        self.assertFalse(Place.__table__.c.external_id.nullable)


class PlacePayloadSchemaTests(unittest.TestCase):
    def payload(self, **overrides):
        data = {
            "name": "Cairo Tower",
            "city": "Cairo",
            "category": {"main": "Entertainment", "subcategories": []},
        }
        data.update(overrides)
        return PlacePayload(**data)

    def test_payload_accepts_bilingual_fields_and_statuses(self):
        payload = self.payload(
            external_id="cairo_tower_001",
            name_ar="برج القاهرة",
            description_ar="برج في القاهرة.",
            price_status="known",
            hours_status="derived",
        )
        self.assertEqual(payload.external_id, "cairo_tower_001")
        self.assertEqual(payload.name_ar, "برج القاهرة")
        self.assertEqual(payload.price_status, "known")
        self.assertEqual(payload.hours_status, "derived")

    def test_payload_defaults_are_unknown_and_external_id_optional(self):
        payload = self.payload()
        self.assertIsNone(payload.external_id)
        self.assertEqual(payload.price_status, "unknown")
        self.assertEqual(payload.hours_status, "unknown")

    def test_invalid_status_is_rejected(self):
        with self.assertRaises(ValidationError):
            self.payload(price_status="probably_free")
        with self.assertRaises(ValidationError):
            self.payload(hours_status="open_sometimes")

    def test_blank_external_id_is_rejected(self):
        with self.assertRaises(ValidationError):
            self.payload(external_id="   ")

    def test_patch_rejects_null_required_status_fields(self):
        for field in ("external_id", "price_status", "hours_status"):
            with self.subTest(field=field):
                with self.assertRaises(ValidationError):
                    PlaceUpdatePayload(**{field: None})


if __name__ == "__main__":
    unittest.main()
