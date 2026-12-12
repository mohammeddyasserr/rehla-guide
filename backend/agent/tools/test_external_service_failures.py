"""Failure-degradation tests for external services (OSRM, Nominatim, Frankfurter).

These tests never touch the network. They assert that a provider outage or a
malformed response becomes a clear error (or an explicit unknown cost) instead
of a crash, a silent zero, or a fabricated value.
"""

import io
import os
import sys
import unittest
from pathlib import Path
from unittest.mock import patch
from urllib.error import HTTPError, URLError

BACKEND_DIR = Path(__file__).resolve().parents[2]
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

os.environ.setdefault("DATABASE_URL", "sqlite://")

from agent.tools import budget as budget_tools
from agent.tools import maps_tools


class _Response:
    def __init__(self, payload: bytes):
        self._payload = payload

    def read(self):
        return self._payload

    def __enter__(self):
        return self

    def __exit__(self, *_exc):
        return False


def _http_error(code: int = 503):
    return HTTPError(
        url="https://example.invalid",
        code=code,
        msg="service unavailable",
        hdrs=None,
        fp=io.BytesIO(b"upstream failure"),
    )


class OsrmFailureTests(unittest.TestCase):
    def _matrix(self):
        return maps_tools._get_road_matrix(
            [
                {"id": "a", "latitude": 30.0, "longitude": 31.0},
                {"id": "b", "latitude": 30.1, "longitude": 31.1},
            ]
        )

    def test_unreachable_osrm_raises_clear_error(self):
        with patch.object(maps_tools, "urlopen", side_effect=URLError("timed out")):
            with self.assertRaisesRegex(RuntimeError, "Could not reach OSRM"):
                self._matrix()

    def test_osrm_http_error_is_reported(self):
        with patch.object(maps_tools, "urlopen", side_effect=_http_error(500)):
            with self.assertRaisesRegex(RuntimeError, "OSRM returned HTTP 500"):
                self._matrix()

    def test_osrm_non_ok_code_is_reported(self):
        response = _Response(b'{"code": "NoRoute", "message": "no road"}')
        with patch.object(maps_tools, "urlopen", return_value=response):
            with self.assertRaisesRegex(RuntimeError, "no road"):
                self._matrix()

    def test_osrm_missing_matrices_are_rejected(self):
        response = _Response(b'{"code": "Ok"}')
        with patch.object(maps_tools, "urlopen", return_value=response):
            with self.assertRaisesRegex(RuntimeError, "did not include"):
                self._matrix()

    def test_osrm_invalid_json_is_rejected(self):
        response = _Response(b"not json")
        with patch.object(maps_tools, "urlopen", return_value=response):
            with self.assertRaisesRegex(RuntimeError, "invalid JSON"):
                self._matrix()


class NominatimFailureTests(unittest.TestCase):
    def test_geocoding_service_error_propagates(self):
        with patch.object(
            maps_tools,
            "_search_nominatim",
            side_effect=RuntimeError("Geocoding returned HTTP 503."),
        ):
            with self.assertRaisesRegex(RuntimeError, "HTTP 503"):
                maps_tools.geocode_location("Cairo")

    def test_geocoding_timeout_becomes_a_clear_error(self):
        # Read timeouts are not URLError instances; they used to escape the
        # collector's handled error path and abort the chat with a 502.
        with patch.object(
            maps_tools, "urlopen", side_effect=TimeoutError("read timed out")
        ):
            with self.assertRaisesRegex(RuntimeError, "timed out"):
                maps_tools.geocode_location("Cairo")

    def test_empty_result_is_a_not_found_error(self):
        with patch.object(maps_tools, "_search_nominatim", return_value=[]):
            with self.assertRaisesRegex(ValueError, "couldn't find coordinates"):
                maps_tools.geocode_location("Nowhere")

    def test_invalid_coordinates_are_rejected(self):
        with patch.object(
            maps_tools,
            "_search_nominatim",
            return_value=[{"lat": "not-a-number", "lon": "31"}],
        ):
            with self.assertRaisesRegex(RuntimeError, "invalid coordinates"):
                maps_tools.geocode_location("Cairo")

    def test_out_of_range_coordinates_are_rejected(self):
        with patch.object(
            maps_tools,
            "_search_nominatim",
            return_value=[{"lat": "300", "lon": "31"}],
        ):
            with self.assertRaisesRegex(RuntimeError, "outside valid ranges"):
                maps_tools.geocode_location("Cairo")


class FrankfurterFailureTests(unittest.TestCase):
    def setUp(self):
        # Rates are cached for the process lifetime in production; tests must
        # start from a clean cache so one success cannot hide a failure path.
        budget_tools._RATE_CACHE.clear()
        budget_tools._RATE_FAILED_AT.clear()

    def _place(self):
        return {
            "id": "x",
            "name": "Museum",
            "ticket_price": {"egyptian_adult": {"amount": 10, "currency": "USD"}},
        }

    def test_frankfurter_unreachable_raises_value_error(self):
        with patch.object(budget_tools, "urlopen", side_effect=URLError("down")):
            with self.assertRaisesRegex(ValueError, "Could not connect"):
                budget_tools.get_exchange_rate("USD", "EGP")

    def test_frankfurter_http_error_raises_value_error(self):
        with patch.object(budget_tools, "urlopen", side_effect=_http_error(502)):
            with self.assertRaisesRegex(ValueError, "HTTP 502"):
                budget_tools.get_exchange_rate("USD", "EGP")

    def test_conversion_failure_marks_cost_unknown_not_zero(self):
        with patch.object(
            budget_tools,
            "convert_currency",
            side_effect=ValueError("Could not connect to Frankfurter API."),
        ):
            result = budget_tools.calculate_place_cost(
                place=self._place(),
                travelers_count=1,
                children_count=0,
                nationality="egyptian",
                target_currency="EGP",
            )

        self.assertIsNone(result["total_cost"])
        self.assertFalse(result["priced"])
        self.assertIn("adult_price", result["unknown_components"])
        self.assertTrue(
            any("could not convert USD to EGP" in warning for warning in result["warnings"])
        )


if __name__ == "__main__":
    unittest.main()
