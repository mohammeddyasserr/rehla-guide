from agent.tools.places_tools import (
    search_places,
    get_place_by_id,
)


# Test 1: Search by city
print("\n--- Test 1: Search by city ---")
results = search_places(city="Cairo")
print(results)


# Test 2: Search by name
print("\n--- Test 2: Search by name ---")
results = search_places(name="Museum")
print(results)


# Test 3: Search by category
print("\n--- Test 3: Search by category ---")
results = search_places(category="Historical")
print(results)


# Test 4: Filter by opening day
print("\n--- Test 4: Filter by day ---")
results = search_places(day="friday")
print(results)


# Test 5: Filter by opening time
print("\n--- Test 5: Filter by day and time ---")
results = search_places(
    day="friday",
    open_at="14:00",
)
print(results)


# Test 6: Combine multiple filters
print("\n--- Test 6: Combined filters ---")
results = search_places(
    city="Cairo",
    category="Historical",
    day="friday",
    open_at="14:00",
    limit=5,
)
print(results)


# Test 7: Limit results
print("\n--- Test 7: Limit results ---")
results = search_places(limit=2)
print(results)

# Test 8: Cairo Tower at midnight
print("\n--- Test 8: Midnight closing time ---")

results = search_places(
    name="Cairo Tower",
    day="friday",
    open_at="23:30",
)

print(results)


# Test 9: Cairo Tower before opening
print("\n--- Test 9: Before opening time ---")

results = search_places(
    name="Cairo Tower",
    day="friday",
    open_at="09:00",
)

print(results)

# Test 10: Get place by ID
print("\n--- Test 10: Get place by ID ---")

results = search_places(name="Cairo Tower")

if results:
    place_id = results[0]["id"]

    place = get_place_by_id(place_id)

    print(place)
else:
    print("Place not found")


# Test 11: Invalid place ID
print("\n--- Test 11: Invalid place ID ---")

place = get_place_by_id(
    "00000000-0000-0000-0000-000000000000"
)

print(place)