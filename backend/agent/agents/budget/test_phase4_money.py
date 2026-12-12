"""G9: the budget agent reports per-person, group, budget gap, and both currencies."""

from __future__ import annotations

from decimal import Decimal

from agent.agents.budget import agent as budget_agent_module
from agent.agents.budget.agent import budget_agent
from agent.agents.collector.extraction import _parse_nationality

PLACE = {
    "id": "priced-1",
    "name": "Priced Museum",
    "priority": "must_visit",
    "ticket_price": {
        "egyptian_adult": {"amount": 80, "currency": "EGP"},
        "foreigner_adult": {"amount": 80, "currency": "EGP"},
    },
}


def _state(budget_amount=1000):
    return {
        "trip_requirements": {
            "budget_amount": budget_amount,
            "budget_currency": "SAR",
            "traveler_count": 4,
            "children_count": 0,
            "nationality": "foreigner",
        },
        "selected_places": [{"id": PLACE["id"], "priority": "must_visit"}],
        "messages": [{"role": "user", "content": "plan my trip"}],
    }


def test_summary_shows_per_person_group_and_budget_in_both_currencies(monkeypatch) -> None:
    monkeypatch.setattr(
        budget_agent_module, "get_selected_places", lambda _selected: [PLACE]
    )
    monkeypatch.setattr(
        "agent.tools.budget.get_exchange_rate", lambda *args: Decimal("1.75")
    )

    result = budget_agent(_state())
    summary = result["budget_summary"]

    # 80 EGP per visitor x 4 = 320 EGP = 560 SAR at 1.75.
    assert summary["price_basis"] == "per_person"
    assert summary["traveler_count"] == 4
    assert summary["group_total"] == 560.0
    assert summary["per_person_total"] == 140.0
    assert summary["group_total_egp"] == 320.0
    assert summary["per_person_total_egp"] == 80.0
    assert summary["budget_limit"] == 1000.0
    assert summary["budget_gap"] == -440.0
    assert summary["budget_remaining"] == 440.0
    assert summary["over_budget"] is False
    assert summary["rate_quote"]["from_currency"] == "SAR"
    assert summary["rate_quote"]["to_currency"] == "EGP"


def test_no_budget_still_reports_group_and_per_person_totals(monkeypatch) -> None:
    monkeypatch.setattr(
        budget_agent_module, "get_selected_places", lambda _selected: [PLACE]
    )
    monkeypatch.setattr(
        "agent.tools.budget.get_exchange_rate", lambda *args: Decimal("1.75")
    )

    result = budget_agent(_state(budget_amount=None))
    summary = result["budget_summary"]

    assert summary["budget_status"] == "no_budget"
    assert summary["group_total"] == 560.0
    assert summary["per_person_total"] == 140.0
    assert summary["budget_limit"] is None
    assert summary["budget_gap"] is None


def test_saudi_and_arabic_gulf_nationalities_use_foreign_visitor_tier() -> None:
    # Ticket keys are only egyptian_adult / foreigner_adult, so every
    # non-Egyptian nationality must resolve to the foreigner tier.
    assert _parse_nationality("سعوديين") == "foreigner"
    assert _parse_nationality("أنا سعودي") == "foreigner"
    assert _parse_nationality("I am Saudi") == "foreigner"
    assert _parse_nationality("خليجي") == "foreigner"
