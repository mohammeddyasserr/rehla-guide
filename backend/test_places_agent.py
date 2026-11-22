
from collections import defaultdict

from agent.agents.places.agent import places_agent
from agent.tools.places_tools import get_places


CITY = "Cairo"


def run_test(test_name, trip_requirements):
    print("\n" + "=" * 60)
    print(f"TEST: {test_name}")
    print("=" * 60)

    state = {
        "trip_requirements": trip_requirements
    }

    try:
        result = places_agent(state)
        print(result)
    except Exception as error:
        print(f"ERROR: {error}")


# --------------------------------------------------
# Test 1: Find a specific must-visit place
# --------------------------------------------------

run_test(
    "Must-visit place",
    {
        "destination": CITY,
        "must_visit_places": ["Egyptian Museum"],
        "interests": [],
    },
)


# --------------------------------------------------
# Test 2: Find optional places based on interests
# --------------------------------------------------

run_test(
    "Optional places based on interests",
    {
        "destination": CITY,
        "must_visit_places": [],
        "interests": ["Historical", "Museums"],
    },
)


# --------------------------------------------------
# Test 3: Requested place does not exist
# --------------------------------------------------

run_test(
    "Place not found",
    {
        "destination": CITY,
        "must_visit_places": ["Non Existing Place 123"],
        "interests": [],
    },
)


# --------------------------------------------------
# Test 4: Multiple exact matches
# --------------------------------------------------

def find_duplicate_place_names(city):
    places = get_places()

    grouped_places = defaultdict(list)

    for place in places:
        if place["city"].strip().lower() == city.lower():
            normalized_name = " ".join(
                place["name"].strip().lower().split()
            )
            grouped_places[normalized_name].append(place["name"])

    for names in grouped_places.values():
        if len(names) > 1:
            return names[0]

    return None


duplicate_name = find_duplicate_place_names(CITY)

if duplicate_name:
    run_test(
        "Multiple exact matches",
        {
            "destination": CITY,
            "must_visit_places": [duplicate_name],
            "interests": [],
        },
    )
else:
    print("\n" + "=" * 60)
    print("TEST: Multiple exact matches")
    print("=" * 60)
    print("SKIPPED: No duplicate place names found in the database.")


# --------------------------------------------------
# Test 5: Missing destination
# --------------------------------------------------

run_test(
    "Missing destination",
    {
        "destination": None,
        "must_visit_places": ["Egyptian Museum"],
        "interests": ["Historical"],
    },
)


# --------------------------------------------------
# Test 6: Must-visit and optional places together
# --------------------------------------------------

run_test(
    "Must-visit and optional places",
    {
        "destination": CITY,
        "must_visit_places": ["Egyptian Museum"],
        "interests": ["Historical", "Museums"],
    },
)
