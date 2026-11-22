from decimal import Decimal
import traceback

from agent.tools.budget import (
    get_selected_places,
    calculate_place_cost,
    optimize_places
)


def budget_agent(state):

    # 1. Get requirements from state
    selected_places = state.get("selected_places", [])

    requirements = state.get("trip_requirements", {})

    budget = requirements.get("budget")
    currency = requirements.get("currency")
    travelers_count = requirements.get("travelers_count")
    children_count = requirements.get("children_count")
    nationality = requirements.get("nationality")

    # 2. Validate requirements
    if any(value is None for value in [
        budget,
        currency,
        travelers_count,
        children_count,
        nationality
    ]):
        return {
            "budget_summary": {
                "status": "failed",
                "error": "Missing budget requirements."
            }
        }

    if budget < 0 or travelers_count < 1:
        return {
            "budget_summary": {
                "status": "failed",
                "error": "Invalid budget or travelers count."
            }
        }

    if children_count < 0 or children_count > travelers_count:
        return {
            "budget_summary": {
                "status": "failed",
                "error": "Invalid children count."
            }
        }

    if not selected_places:
        return {
            "budget_summary": {
                "status": "failed",
                "error": "No selected places found."
            }
        }

    try:
        # 3. Fetch places from database
        places = get_selected_places(selected_places)

        if not places:
            return {
                "budget_summary": {
                    "status": "failed",
                    "error": "No active selected places found."
                }
            }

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

        # 7. Return result
        return {
            "budget_summary": {
                "status": "success",
                **budget_result
            }
        }


    except Exception as e:
            
            traceback.print_exc()

            return {
                "budget_summary": {
                    "status": "failed",
                    "error": str(e)
                }
            }