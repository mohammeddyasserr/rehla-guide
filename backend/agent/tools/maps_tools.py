"""OSRM helpers for ordering selected places by real road distance."""

from __future__ import annotations

import json
import os
from typing import Any
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode
from urllib.request import Request, urlopen


DEFAULT_OSRM_URL = "https://router.project-osrm.org"
EXACT_OPTIMIZATION_LIMIT = 12


def _coordinates(place: dict[str, Any], index: int) -> tuple[float, float]:
    """Return coordinates in OSRM's longitude,latitude order."""
    try:
        latitude = float(place["latitude"])
        longitude = float(place["longitude"])
    except (KeyError, TypeError, ValueError) as exc:
        place_id = place.get("id", index)
        raise ValueError(
            f"Place {place_id} must have numeric latitude and longitude."
        ) from exc

    if not -90 <= latitude <= 90 or not -180 <= longitude <= 180:
        raise ValueError(f"Place at index {index} has coordinates outside valid ranges.")
    return longitude, latitude


def _get_road_matrix(places: list[dict[str, Any]]) -> tuple[list[list[float | None]], list[list[float | None]]]:
    coordinates = ";".join(
        f"{longitude},{latitude}"
        for longitude, latitude in (_coordinates(place, i) for i, place in enumerate(places))
    )
    query = urlencode({"annotations": "distance,duration"})
    base_url = os.getenv("OSRM_BASE_URL", DEFAULT_OSRM_URL).rstrip("/")
    url = f"{base_url}/table/v1/driving/{coordinates}?{query}"

    try:
        with urlopen(url, timeout=30) as response:
            result = json.loads(response.read().decode("utf-8"))
    except HTTPError as exc:
        detail = exc.read().decode("utf-8", errors="replace")
        raise RuntimeError(f"OSRM returned HTTP {exc.code}: {detail}") from exc
    except URLError as exc:
        raise RuntimeError(f"Could not reach OSRM: {exc.reason}") from exc
    except json.JSONDecodeError as exc:
        raise RuntimeError("OSRM returned invalid JSON.") from exc

    if result.get("code") != "Ok":
        raise RuntimeError(f"OSRM could not calculate road distances: {result.get('message', result.get('code'))}")

    distances = result.get("distances")
    durations = result.get("durations")
    if not isinstance(distances, list) or not isinstance(durations, list):
        raise RuntimeError("OSRM response did not include distance and duration matrices.")
    return distances, durations


def _route_distance(order: list[int], distances: list[list[float | None]]) -> float | None:
    total = 0.0
    for origin, destination in zip(order, order[1:]):
        distance = distances[origin][destination]
        if distance is None:
            return None
        total += distance
    return total


def _exact_order(
    distances: list[list[float | None]], start_index: int
) -> list[int] | None:
    """Find the shortest open path from a fixed start with Held-Karp DP."""
    remaining = [index for index in range(len(distances)) if index != start_index]
    # (visited bitmask, last index) -> (distance, full order)
    best: dict[tuple[int, int], tuple[float, tuple[int, ...]]] = {}
    for bit, place_index in enumerate(remaining):
        distance = distances[start_index][place_index]
        if distance is not None:
            best[(1 << bit, place_index)] = (distance, (start_index, place_index))

    for mask in range(1, 1 << len(remaining)):
        for last in remaining:
            current = best.get((mask, last))
            if current is None:
                continue
            for bit, candidate in enumerate(remaining):
                if mask & (1 << bit):
                    continue
                distance = distances[last][candidate]
                if distance is None:
                    continue
                next_mask = mask | (1 << bit)
                next_value = (current[0] + distance, current[1] + (candidate,))
                key = (next_mask, candidate)
                if key not in best or next_value[0] < best[key][0]:
                    best[key] = next_value

    full_mask = (1 << len(remaining)) - 1
    complete = [best[(full_mask, last)] for last in remaining if (full_mask, last) in best]
    if not complete:
        return None
    return list(min(complete, key=lambda item: (item[0], item[1]))[1])


def _nearest_neighbor_order(
    distances: list[list[float | None]], start_index: int, first_next: int
) -> list[int] | None:
    order = [start_index, first_next]
    unvisited = set(range(len(distances))) - set(order)
    while unvisited:
        current = order[-1]
        reachable = [
            (distances[current][candidate], candidate)
            for candidate in unvisited
            if distances[current][candidate] is not None
        ]
        if not reachable:
            return None
        _, next_place = min(reachable, key=lambda item: (item[0], item[1]))
        order.append(next_place)
        unvisited.remove(next_place)
    return order


def _two_opt(order: list[int], distances: list[list[float | None]]) -> list[int]:
    """Improve an open path, accounting for asymmetric road distances."""
    improved = True
    while improved:
        improved = False
        current_distance = _route_distance(order, distances)
        best_order = order
        best_distance = current_distance
        for left in range(1, len(order) - 1):
            for right in range(left + 1, len(order)):
                candidate = order[:left] + list(reversed(order[left:right + 1])) + order[right + 1:]
                candidate_distance = _route_distance(candidate, distances)
                if candidate_distance is not None and (
                    best_distance is None or candidate_distance < best_distance
                ):
                    best_order = candidate
                    best_distance = candidate_distance
        if best_order is not order:
            order = best_order
            improved = True
    return order


def order_places_by_road_distance(
    places: list[dict[str, Any]],
    starting_point: dict[str, Any],
) -> dict[str, Any]:
    """Order selected state places by total road distance from a user origin.

    Place dictionaries are returned intact, so database IDs and other Supabase
    fields remain attached to each ordered place. OSRM uses real drivable roads,
    not straight-line distance.
    """
    if not places:
        raise ValueError("At least one destination place is required to create a route.")
    if len(places) >= 100:
        raise ValueError("OSRM table requests support at most 100 coordinates here.")

    origin = {
        "id": starting_point.get("id"),
        "name": starting_point.get("name") or starting_point.get("label") or "Starting point",
        "latitude": starting_point.get("latitude"),
        "longitude": starting_point.get("longitude"),
    }
    all_points = [origin, *places]

    distances, durations = _get_road_matrix(all_points)

    if len(places) <= EXACT_OPTIMIZATION_LIMIT:
        order = _exact_order(distances, 0)
        optimization = "held_karp_exact"
    else:
        candidates = []
        for first_next in range(1, len(all_points)):
            if distances[0][first_next] is None:
                continue
            candidate = _nearest_neighbor_order(distances, 0, first_next)
            if candidate:
                candidates.append(_two_opt(candidate, distances))
        order = min(
            candidates,
            key=lambda candidate: (_route_distance(candidate, distances), candidate),
        ) if candidates else None
        optimization = "multi_start_nearest_neighbor_2opt"

    if order is None:
        raise RuntimeError("Could not find a drivable route that visits every selected place.")

    legs: list[dict[str, Any]] = []
    for current, next_index in zip(order, order[1:]):
        distance = distances[current][next_index]
        legs.append({
            "from_id": all_points[current].get("id"),
            "to_id": all_points[next_index].get("id"),
            "from_name": all_points[current].get("name"),
            "to_name": all_points[next_index].get("name"),
            "from_index": current - 1 if current else None,
            "to_index": next_index - 1 if next_index else None,
            "distance_meters": round(distance),
            "duration_seconds": durations[current][next_index],
        })

    ordered_place_indexes = [index - 1 for index in order[1:]]

    return {
        "starting_point": starting_point,
        "ordered_places": [places[index] for index in ordered_place_indexes],
        "ordered_place_ids": [places[index].get("id") for index in ordered_place_indexes],
        "order": ordered_place_indexes,
        "legs": legs,
        "total_distance_meters": sum(leg["distance_meters"] for leg in legs),
        "total_duration_seconds": sum(leg["duration_seconds"] or 0 for leg in legs),
        "travel_mode": "DRIVE",
        "distance_source": "OSRM driving road network",
        "optimization": optimization,
    }


def _search_nominatim(query: str) -> list:
    """Run one Nominatim search, restricted to Egypt by default."""
    params = {
        "q": query,
        "format": "json",
        "limit": 1,
        "addressdetails": 1,
    }
    country_codes = os.getenv("GEOCODE_COUNTRY_CODES", "eg").strip()
    if country_codes:
        params["countrycodes"] = country_codes

    url = f"https://nominatim.openstreetmap.org/search?{urlencode(params)}"

    request = Request(
        url,
        headers={
            "User-Agent": "RehlaGuide/1.0 (trip itinerary scheduler)",
            "Accept-Language": "ar,en",
        },
    )

    try:
        with urlopen(request, timeout=15) as response:
            return json.loads(response.read().decode("utf-8"))
    except HTTPError as exc:
        raise RuntimeError(f"Geocoding returned HTTP {exc.code}.") from exc
    except URLError as exc:
        raise RuntimeError(f"Could not reach the geocoding service: {exc.reason}") from exc
    except TimeoutError as exc:
        # A slow Nominatim answers with a socket read timeout, which is not a
        # URLError. Left uncaught it escaped the collector's degradation path
        # and turned a whole chat turn into a 502.
        raise RuntimeError("The geocoding service timed out.") from exc
    except json.JSONDecodeError as exc:
        raise RuntimeError("Geocoding returned invalid JSON.") from exc


def geocode_location(location: str, context: str | None = None) -> dict[str, Any]:
    """Resolve a free-text location to coordinates using Nominatim."""
    base = location.strip()
    if not base:
        raise ValueError("Starting point cannot be empty.")

    queries: list[str] = []
    if context and context.strip():
        queries.append(f"{base}, {context.strip()}")
    queries.append(base)
    if not any("egypt" in query.casefold() for query in queries):
        queries.append(f"{base}, Egypt")

    results: list | None = None
    service_error: RuntimeError | None = None
    for query in dict.fromkeys(queries):
        try:
            results = _search_nominatim(query)
        except RuntimeError as exc:
            service_error = exc
            continue
        if results:
            break

    if not results:
        if service_error is not None:
            raise service_error
        raise ValueError(f"I couldn't find coordinates for '{base}'.")

    result = results[0]
    try:
        latitude = float(result["lat"])
        longitude = float(result["lon"])
    except (KeyError, TypeError, ValueError) as exc:
        raise RuntimeError("Geocoding returned invalid coordinates.") from exc

    if not -90 <= latitude <= 90 or not -180 <= longitude <= 180:
        raise RuntimeError("Geocoding returned coordinates outside valid ranges.")

    return {
        "name": location.strip(),
        "display_name": result.get("display_name"),
        "latitude": latitude,
        "longitude": longitude,
    }


__all__ = ["order_places_by_road_distance", "geocode_location"]
