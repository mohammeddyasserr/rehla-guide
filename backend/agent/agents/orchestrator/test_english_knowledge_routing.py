"""Questions the planner cannot satisfy must reach the knowledge path.

A transport or hotel request is not a trip-planning questionnaire: routing it
to intake because the sentence names a city leaves the user stuck answering
questions instead of hearing that the guide has no transport/hotel records.
"""

from __future__ import annotations

import os
import sys
from pathlib import Path

BACKEND_DIR = Path(__file__).resolve().parents[3]
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

os.environ.setdefault("DATABASE_URL", "sqlite://")

from agent.agents.orchestrator import agent as orchestrator_module  # noqa: E402


def test_english_transport_and_hotel_requests_are_detected():
    assert orchestrator_module._looks_like_unsupported_travel_request(
        "How do I get from Cairo to Giza?"
    )
    assert orchestrator_module._looks_like_unsupported_travel_request(
        "Can you book a hotel for me in Cairo?"
    )


def test_arabic_transport_and_hotel_requests_are_detected():
    assert orchestrator_module._looks_like_unsupported_travel_request(
        "كيف أذهب من القاهرة إلى الجيزة؟"
    )
    assert orchestrator_module._looks_like_unsupported_travel_request(
        "هل يمكنك حجز فندق لي في القاهرة؟"
    )


def test_a_normal_planning_request_is_not_misclassified():
    assert not orchestrator_module._looks_like_unsupported_travel_request(
        "Plan 3 days in Cairo for 2 travelers"
    )
    assert not orchestrator_module._looks_like_unsupported_travel_request(
        "اعمل خطة 3 أيام في القاهرة لشخصين"
    )
