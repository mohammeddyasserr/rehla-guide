"""G12: thin cities gain only certain facts; unknown fields stay empty."""

from __future__ import annotations

import json
from collections import Counter
from pathlib import Path
from types import SimpleNamespace

from scripts.data_completeness import build_rows, render

BACKEND_DIR = Path(__file__).resolve().parent
DATA_PATH = BACKEND_DIR / "data" / "extra_places.json"


def _extra_places() -> list[dict]:
    with DATA_PATH.open(encoding="utf-8") as handle:
        return json.load(handle)["places"]


def test_extra_places_never_guess_prices_hours_or_duration() -> None:
    for place in _extra_places():
        assert place["verified"] is False
        assert place["ticket_price"] == {}
        assert place["opening_hours"] == {}
        assert place["average_visit"] is None
        assert place["description"] is None
        assert place["description_ar"] is None
        assert place["address"] is None
        assert place["latitude"] is not None
        assert place["longitude"] is not None


def test_each_thin_city_reaches_three_known_places() -> None:
    counts = Counter(place["city"] for place in _extra_places())
    # The four thin cities started with one active place each.
    for city in (
        "Siwa Oasis",
        "Saint Catherine",
        "Hurghada",
        "Sharm El-Sheikh",
    ):
        assert counts[city] >= 2


def test_completeness_table_counts_missing_fields() -> None:
    places = [
        SimpleNamespace(
            city="Siwa Oasis",
            name="Known Price Place",
            external_id="known_001",
            ticket_price={"foreigner_adult": {"amount": 100}},
            opening_hours={"daily_hours": "08:00–17:00"},
            average_visit=60,
            latitude=29.2,
            longitude=25.5,
            price_status="priced",
            hours_status="verified",
            importance=5,
            must_see=True,
            place_metadata={"verified": False},
        ),
        SimpleNamespace(
            city="Siwa Oasis",
            name="Unknown Place",
            external_id="siwa_oracle_temple_001",
            ticket_price={},
            opening_hours={},
            average_visit=None,
            latitude=None,
            longitude=None,
            price_status="unknown",
            hours_status="unknown",
            importance=None,
            must_see=False,
            place_metadata={
                "sub_area": "aghurmi",
                "flags": {"verified": False},
            },
        ),
    ]

    city_rows, totals = build_rows(places)
    text = render(city_rows, totals)

    assert totals["places"] == 2
    assert totals["price"] == 1
    assert totals["hours"] == 1
    assert totals["duration"] == 1
    assert totals["coordinates"] == 1
    assert totals["sub_area"] == 1
    assert totals["importance"] == 1
    assert totals["must_see"] == 1
    assert "| Siwa Oasis | 2 | 1 | 1 | 1 | 1 | 1 | 1 | 1 | 1 | 0 |" in text
    assert "`verified: false`" in text
