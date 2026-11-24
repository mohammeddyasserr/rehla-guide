"""
Manual integration test for budget_agent(state).

Put this file next to agent.py only if your imports are package-based,
or keep it at the project root and run it from there.

Run from the project root:
    python -m agent.agents.budget.test_budget

IMPORTANT:
- Replace the sample place IDs below with real UUIDs from your places table.
- Make sure those places are active and have ticket_price data.
"""

from pprint import pprint

from agent.agents.budget.agent import budget_agent


# Edit this state to test different scenarios.
test_state = {
    "trip_requirements": {
        "budget": 110,
        "currency": "USD",
        "travelers_count": 2,
        "children_count": 0,
        "nationality": "egyptian",
    },
    "selected_places": [
        {
            "id": "154ff49d-3024-484e-ad5b-ea2603eceb43",
            "priority": "must_visit",
        },
        {
            "id": "af7ce0d8-89b4-418c-9214-db1a4ebb6c3b",
            "priority": "optional",
        },
    ],
}

if __name__ == "__main__":
    print("\n========== INPUT STATE ==========")
    pprint(test_state, sort_dicts=False)

    print("\n========== BUDGET AGENT RESULT ==========")
    try:
        result = budget_agent(test_state)
        pprint(result, sort_dicts=False)

        # If the node returns a partial state update, show the resulting state too.
        if isinstance(result, dict):
            final_state = {**test_state, **result}
            print("\n========== STATE AFTER BUDGET AGENT ==========")
            pprint(final_state, sort_dicts=False)
    except Exception as exc:
        print(f"\nBudget Agent test failed: {type(exc).__name__}: {exc}")
        raise
