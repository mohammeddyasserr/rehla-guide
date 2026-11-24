from decimal import Decimal
import traceback

from agent.tools.budget import (
    get_selected_places,
    calculate_place_cost,
    optimize_places
)


def budget_agent(state):
    agent_results = state.get("agent_results") or {}

    # 1. Get requirements from state
    selected_places = state.get("selected_places", [])

    requirements = state.get("trip_requirements", {})

    budget = requirements.get("budget")
    currency = requirements.get("currency")
    travelers_count = requirements.get("travelers_count")
    children_count = requirements.get("children_count")
    nationality = requirements.get("nationality")

    def failed(error):
        budget_result = {
            "status": "failed",
            "error": error
        }
        return {
            "agent_results": {
                **agent_results,
                "budget": budget_result
            }
        }

    # 2. Validate requirements
    if any(value is None for value in [
        budget,
        currency,
        travelers_count,
        children_count,
        nationality
    ]):
        return failed("Missing budget requirements.")

    if budget < 0 or travelers_count < 1:
        return failed("Invalid budget or travelers count.")

    if children_count < 0 or children_count > travelers_count:
        return failed("Invalid children count.")

    if not selected_places:
        return failed("No selected places found.")

    try:
        # 3. Fetch places from database
        places = get_selected_places(selected_places)

        if not places:
            return failed("No active selected places found.")

        # 4. Calculate ticket costs
        calculated_places = []

        for place in places:

            result = calculate_place_cost(
                place=place,
                travelers_count=travelers_count,
                children_count=children_count,
                nationality=nationality,
                target_currency=currency.upper()
            )

            result["priority"] = place["priority"]

            calculated_places.append(result)

        # 6. Optimize places
        budget_result = optimize_places(
            places=calculated_places,
            budget=Decimal(str(budget)),
            currency=currency.upper()
        )

        if budget_result["requires_user_decision"]:
            return failed(budget_result["decision_message"])

        # 7. Return result
        budget_summary = {
            "status": "success",
            **budget_result
        }
        return {
            "budget_summary": budget_summary,
            "agent_results": {
                **agent_results,
                "budget": {
                    "status": "success",
                }
            }
        }


    except Exception as e:

            traceback.print_exc()

            return failed(str(e))