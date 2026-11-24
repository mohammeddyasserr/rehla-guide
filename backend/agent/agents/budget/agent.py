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

    budget = requirements.get("budget_amount")
    currency = requirements.get("budget_currency")
    travelers_count = requirements.get("traveler_count")
    children_count = requirements.get("children_count")
    nationality = requirements.get("nationality")

    def failed(error):
        budget_result = {
            "status": "failed",
            "error": error
        }
        return {
            "agent_results": {
                "budget": budget_result
            }
        }

    
    try:
        # Fetch places from database
        places = get_selected_places(selected_places)

        if not places:
            return failed("No active selected places found.")

        # Calculate ticket costs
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

        # Optimize places
        requires_user_decision, decision_message, budget_summary = optimize_places(
            places=calculated_places,
            budget=Decimal(str(budget)),
            currency=currency.upper()
        )

        if requires_user_decision:
            return {
                "requires_user_input": True,
                "response": decision_message,
                "agent_results": {
                    "budget": {
                        "status": "failed",
                        "error": decision_message
                    }
                }
            }

        #  Return result
        return {
            "requires_user_input": False,
            "budget_summary": {
                "status": "success",
                **budget_summary
            },
            "agent_results": {
                "budget": {
                    "status": "success",
                }
            }
        }


    except Exception as e:

            traceback.print_exc()

            return failed(str(e))