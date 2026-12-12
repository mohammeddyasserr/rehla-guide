from typing import Any

from agent.i18n import join_choices, state_language, t
from agent.agents.collector.extraction import is_country_destination
from agent.tools.itinerary_planning import allocate_days, cluster_cities, median_point
from agent.tools.place_importance import importance_for, must_see_for, weighted_count
from agent.tools.places_tools import (
    category_matches,
    get_places,
    match_place_name,
    search_places,
)
from agent.tools.city_registry import (
    city_base_ids,
    city_min_days,
    find_city_names,
    localize_city_name,
    normalize_city_text,
)


PLACES_TOOLS_SCHEMA = [
    {
        "type": "function",
        "function": {
            "name": "search_places",
            "description": (
                "Search for tourist places in a specific city "
                "by place name or category."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "city": {
                        "type": "string",
                        "description": "The destination city.",
                    },
                    "name": {
                        "type": "string",
                        "description": (
                            "The specific place name to search for. "
                            "Use this for must-visit places."
                        ),
                    },
                    "category": {
                        "type": "string",
                        "description": (
                            "The place category to search for. "
                            "Use this to find optional places based on interests."
                        ),
                    },
                },
                "required": ["city"],
            },
        },
    }
]


# A multi-day plan needs more stops than one narrow interest may provide.
# Cairo, for example, has exactly one place tagged "archaeology", which left
# whole days empty. When the requested interests produce too few places, the
# agent tops up with closely related interests from the same city.
_MIN_PLACES_PER_DAY = 3

_RELATED_INTERESTS: dict[str, tuple[str, ...]] = {
    "archaeology": ("history", "museums", "culture"),
    "museums": ("history", "culture", "archaeology"),
    "history": ("archaeology", "museums", "culture", "architecture"),
    "religion": ("history", "architecture", "culture"),
    "culture": ("history", "museums", "architecture"),
    "architecture": ("history", "culture", "photography"),
    "photography": ("architecture", "culture", "history"),
    "food": ("culture", "shopping"),
    "shopping": ("culture", "food"),
    "nature": ("hiking", "relaxation"),
    "hiking": ("nature",),
    "recreational": ("culture", "nature"),
    "relaxation": ("nature", "beaches"),
}

# Last-resort categories for a city when the requested interests match too few
# places. These are ordinary sightseeing categories, not a claim about the
# traveller's interests; they only prevent empty days.
_FALLBACK_INTERESTS = (
    "history",
    "museums",
    "culture",
    "architecture",
    "archaeology",
    "religion",
    "photography",
)

# "Tourist attractions", "كل المعالم", "أماكن سياحية" and similar phrases are
# requests for ordinary sightseeing, never a stored category. When a model
# passes one through as an interest it must not become a literal search term or
# appear in a reply.
_GENERIC_INTERESTS = {
    normalize_city_text(term)
    for term in (
        "tourist attraction", "tourist attractions", "attraction", "attractions",
        "sightseeing", "places to visit", "things to do", "all places",
        "all attractions", "everything", "everywhere", "anywhere", "any place",
        "أماكن سياحية", "اماكن سياحيه", "الأماكن السياحية", "الاماكن السياحيه",
        "معالم سياحية", "معالم سياحيه", "المعالم السياحية", "المعالم السياحيه",
        "كل المعالم", "المعالم", "معالم", "سياحة", "سياحه", "كل اماكن",
        "كل الأماكن", "كل الاماكن", "كل حاجة", "كل حاجه", "كل المدن",
        "كل مدينه", "مصر كلها", "كل مصر", "أي مكان", "اي مكان",
    )
}


def _specific_interests(interests: list[Any]) -> list[str]:
    """Drop generic sightseeing phrases so they are never searched literally."""
    specific: list[str] = []
    for interest in interests or []:
        text = str(interest or "").strip()
        if not text:
            continue
        if normalize_city_text(text) in _GENERIC_INTERESTS:
            continue
        specific.append(text)
    return specific


def _option_name(place: dict[str, Any], lang: str) -> str:
    if lang == "ar" and place.get("name_ar"):
        return str(place["name_ar"])
    return str(place.get("name") or "")


def _city_name(city: str, lang: str) -> str:
    return localize_city_name(city, lang)


def _clarification_response(
    clarification_requests: list[dict[str, Any]],
    lang: str = "en",
) -> str:
    questions = []
    for request in clarification_requests:
        requested_name = request["requested_name"]
        candidate_names = [
            _option_name(place, lang) for place in request["options"]
        ]

        if candidate_names:
            questions.append(
                t(
                    lang,
                    "place_did_you_mean",
                    name=requested_name,
                    options=join_choices(lang, candidate_names),
                )
            )
        else:
            questions.append(t(lang, "place_not_found", name=requested_name))

    return "\n".join(questions)


def _dedupe_places(places: list[dict[str, Any]]) -> list[dict[str, Any]]:
    seen: set[str] = set()
    unique: list[dict[str, Any]] = []
    for place in places:
        place_id = str(place.get("id") or "")
        if not place_id or place_id in seen:
            continue
        seen.add(place_id)
        unique.append(place)
    return unique


def _candidate_order(
    places: list[dict[str, Any]],
    interests: list[str],
) -> list[dict[str, Any]]:
    """Interest matches first, then related categories, then the rest."""
    related: list[str] = []
    for interest in interests:
        key = str(interest or "").strip().casefold()
        related.extend(_RELATED_INTERESTS.get(key, ()))
    related.extend(_FALLBACK_INTERESTS)
    related = list(dict.fromkeys(related))

    matched: list[dict[str, Any]] = []
    fallback: list[dict[str, Any]] = []
    other: list[dict[str, Any]] = []

    def _priority_key(place: dict[str, Any]) -> tuple[int, int]:
        # Must-sees first, then editorial importance. This is data-driven: the
        # values come from place_importance.json / the DB, never a city name.
        return (
            0 if must_see_for(place) else 1,
            -importance_for(place),
        )

    for place in places:
        category = place.get("category")
        if interests and any(
            category_matches(interest, category) for interest in interests
        ):
            matched.append(place)
        elif any(category_matches(item, category) for item in related):
            fallback.append(place)
        else:
            other.append(place)
    matched.sort(key=_priority_key)
    fallback.sort(key=_priority_key)
    other.sort(key=_priority_key)
    return _dedupe_places([*matched, *fallback, *other])


def _select_spread_places(
    destination_places: list[dict[str, Any]],
    *,
    destination: str,
    interests: list[str],
    duration_days: int,
    excluded_ids: set[str],
    selected_ids: set[str],
    add_place,
    lang: str,
) -> tuple[list[list[str]], list[str], list[dict[str, Any]]]:
    """Pick places from every city on a multi-city or country-wide trip.

    The old selector filled the list city by city, so a week across Egypt could
    spend every stop in Cairo and never reach Luxor or Aswan. This distributes
    the places across travel bases (nearby cities such as Cairo and Giza share
    one base) and allocates the days in proportion to each base's places.

    Returns the kept bases and the names of bases omitted because the trip is
    too short to fit them; the caller turns the omissions into a warning.
    """
    by_city: dict[str, list[dict[str, Any]]] = {}
    for place in destination_places:
        city = str(place.get("city") or "").strip()
        if city:
            by_city.setdefault(city, []).append(place)

    city_order = sorted(
        by_city,
        key=lambda city: (-len(by_city[city]), list(by_city).index(city)),
    )
    centroids: dict[str, tuple[float, float]] = {}
    for city in city_order:
        points = []
        for place in by_city[city]:
            try:
                points.append((float(place["latitude"]), float(place["longitude"])))
            except (KeyError, TypeError, ValueError):
                continue
        centroids[city] = median_point(points) if points else (0.0, 0.0)

    raw_clusters = cluster_cities(
        {city: centroids[city] for city in city_order},
        bases=city_base_ids(city_order),
    )
    clusters = [
        {
            "cities": cities,
            # Importance-weighted demand, not raw place count: a base with the
            # Pyramids and the GEM deserves more days than one with three minor
            # springs even when it stores fewer rows.
            "count": sum(
                weighted_count(by_city[city]) for city in cities
            ),
            "raw_count": sum(len(by_city[city]) for city in cities),
            "min_days": sum(
                max(1, int((city_min_days().get(city) or 1))) for city in cities
            ),
            "centroid": median_point([centroids[city] for city in cities]),
        }
        for cities in raw_clusters
    ]

    selected_city: dict[str, str] = {
        str(place.get("id")): str(place.get("city") or "")
        for place in destination_places
    }
    must_cities = {
        selected_city.get(str(item), "")
        for item in selected_ids
        if selected_city.get(str(item))
    }

    omitted: list[str] = []
    country_scope = is_country_destination(destination)
    if country_scope:
        if duration_days >= 7:
            max_bases = max(1, duration_days - 3)
        else:
            max_bases = max(1, duration_days - 1)
        if len(clusters) > max_bases:
            must_clusters = [
                cluster
                for cluster in clusters
                if set(cluster["cities"]) & must_cities
            ]
            kept_clusters = must_clusters[:max_bases]
            for cluster in clusters:
                if len(kept_clusters) >= max_bases:
                    break
                if cluster not in kept_clusters:
                    kept_clusters.append(cluster)
            for cluster in clusters:
                if cluster not in kept_clusters:
                    omitted.extend(cluster["cities"])
            clusters = kept_clusters

    kept = clusters
    if not kept:
        return [], [], []

    allocation = allocate_days(
        {str(index): cluster["count"] for index, cluster in enumerate(kept)},
        duration_days,
    )
    shortfalls: list[dict[str, Any]] = []
    for index, cluster in enumerate(kept):
        allocated = allocation.get(str(index), 0)
        if allocated <= 0:
            continue
        needed = max(
            int(cluster["min_days"]),
            len([
                place
                for city in cluster["cities"]
                for place in by_city[city]
                if must_see_for(place)
            ]),
        )
        if needed > allocated:
            shortfalls.append(
                {
                    "cities": list(cluster["cities"]),
                    "allocated": allocated,
                    "needed": needed,
                    "extra_days": needed - allocated,
                }
            )

    selected_per_cluster = {str(index): 0 for index in range(len(kept))}
    for item in selected_ids:
        city = selected_city.get(str(item))
        for index, cluster in enumerate(kept):
            if city in cluster["cities"]:
                selected_per_cluster[str(index)] += 1
                break

    candidates = {
        city: _candidate_order(by_city[city], interests) for city in by_city
    }
    positions = {city: 0 for city in by_city}
    active_indexes: list[int] = []
    for index, cluster in enumerate(kept):
        days = allocation.get(str(index), 0)
        if days <= 0:
            omitted.extend(cluster["cities"])
            continue
        active_indexes.append(index)

    # A must-see is never a victim of a count cap: add every must-see of an
    # active base first, then fill the remaining capacity with optional places.
    for index in active_indexes:
        for city in kept[index]["cities"]:
            for place in candidates.get(city) or []:
                if str(place["id"]) in excluded_ids or str(place["id"]) in selected_ids:
                    continue
                if must_see_for(place):
                    add_place(place, "optional")
                    selected_per_cluster[str(index)] += 1

    progress = True
    while progress:
        progress = False
        for index in active_indexes:
            cluster = kept[index]
            cap = allocation[str(index)] * _MIN_PLACES_PER_DAY
            if selected_per_cluster[str(index)] >= cap:
                continue
            for city in cluster["cities"]:
                ordered = candidates.get(city) or []
                while positions[city] < len(ordered):
                    place = ordered[positions[city]]
                    positions[city] += 1
                    place_id = str(place["id"])
                    if place_id in excluded_ids or place_id in selected_ids:
                        continue
                    add_place(place, "optional")
                    selected_per_cluster[str(index)] += 1
                    progress = True
                    break

    return [cluster["cities"] for cluster in kept], omitted, shortfalls


def places_agent(state: dict[str, Any]) -> dict[str, Any]:
    """Find requested and recommended places using trip requirements."""

    lang = state_language(state)
    requirements = state.get("trip_requirements") or {}

    city = requirements.get("destination")
    must_visit_places = requirements.get("must_visit_places") or []
    interests = _specific_interests(requirements.get("interests") or [])
    excluded_ids = {str(place_id) for place_id in requirements.get("excluded_place_ids") or []}

    # Rebuild the selection from the current requirements on every entry.
    # Seeding from the previous selection kept places the user had removed
    # (for example after answering a budget question), so it is intentionally
    # not reused here. Duplicates are still prevented by ``selected_ids``.
    selected_places: list[dict[str, Any]] = []
    selected_ids: set[str] = set()

    def add_place(place: dict[str, Any], priority: str) -> None:
        place_id = str(place["id"])
        if place_id in selected_ids:
            if priority == "must_visit":
                for item in selected_places:
                    if item["id"] == place_id:
                        item["priority"] = "must_visit"
                        break
            return
        selected_places.append({"id": place_id, "priority": priority})
        selected_ids.add(place_id)

    clarification_requests = []
    unresolved_names = set()
    destination_places = get_places(city=city) if city else []
    city_places = destination_places if must_visit_places else []
    destinations = {
        str(place.get("city") or "")
        for place in destination_places
        if place.get("city")
    }
    multi_city = len(destinations) > 1

    # 1. Find places explicitly requested by the user.
    for requested_name in must_visit_places:
        match = match_place_name(
            requested_name,
            city_places,
        )

        if match["status"] in {"exact_match", "auto_match"}:
            add_place(match["place"], "must_visit")

        else:
            unresolved_names.add(requested_name)
            clarification_requests.append({
                "requested_name": requested_name,
                "options": [
                    {
                        "id": place["id"],
                        "name": place["name"],
                        "name_ar": place.get("name_ar"),
                    }
                    for place in match["candidates"]
                ],
            })

    # 2. Stop if any requested place needs clarification.
    if clarification_requests:
        updated_requirements = {
            **requirements,
            "must_visit_places": [
                name for name in must_visit_places
                if name not in unresolved_names
            ],
        }
        question = _clarification_response(clarification_requests, lang)
        return {
            "trip_requirements": updated_requirements,
            "selected_places": selected_places,
            "requires_user_input": True,
            "response": question,
            # Lets the orchestrator read a short reply as the chosen option.
            "pending_clarification": {
                "kind": "choice",
                "target": "must_visit_places",
                "question": question,
                "requests": [
                    {
                        "requested_name": request["requested_name"],
                        "options": [
                            _option_name(option, lang)
                            for option in request["options"]
                        ],
                    }
                    for request in clarification_requests
                ],
            },
            "agent_results": {
                "places": {
                    "status": "failed",
                    "error": "Some requested places require clarification.",
                    "clarification_requests": clarification_requests,
                },
            },
        }

    # 3. Find optional places based on user interests.
    try:
        duration_days = max(1, int(requirements.get("duration_days") or 1))
    except (TypeError, ValueError):
        duration_days = 1

    omitted_cities: list[str] = []
    destination_warnings: list[str] = []
    kept_bases: list[list[str]] = []
    day_shortfalls: list[dict[str, Any]] = []
    if multi_city and destination_places:
        kept_bases, omitted_cities, day_shortfalls = _select_spread_places(
            destination_places,
            destination=str(city or ""),
            interests=list(interests),
            duration_days=duration_days,
            excluded_ids=excluded_ids,
            selected_ids=selected_ids,
            add_place=add_place,
            lang=lang,
        )
    else:
        target_places = _MIN_PLACES_PER_DAY * duration_days

        if not interests:
            # "كل المعالم" / "tourist attractions" means no interest filter: the
            # city's ordinary sightseeing places are exactly what was asked for.
            # Searching the phrase as a category found nothing and produced a
            # false "no places in this city" reply. Ordering is importance-first
            # so a tight day cap keeps the Pyramids before a minor spring.
            ordered_places = sorted(
                destination_places,
                key=lambda place: (
                    0 if must_see_for(place) else 1,
                    -importance_for(place),
                ),
            )
            for place in ordered_places:
                if str(place["id"]) in excluded_ids:
                    continue
                add_place(place, "optional")
                if len(selected_places) >= target_places:
                    break

        for interest in interests:
            results = search_places(
                city=city,
                category=interest,
            )
            for place in results:
                # Places the user removed from a plan are not re-added as optional.
                if str(place["id"]) in excluded_ids:
                    continue
                add_place(place, "optional")

        # 3a. A narrow interest can match only one place (Cairo has a single
        # "archaeology" subcategory), which left whole days empty. Top up with
        # closely related interests so a multi-day plan still has enough stops.
        # This also runs when the requested interests matched nothing at all. A
        # model-supplied free-text interest such as "tourist attractions" or
        # "أماكن سياحية" is not a stored category, and treating that as "no places
        # exist in this city" refused perfectly normal trip requests.
        if len(selected_places) < target_places:
            related: list[str] = []
            for interest in interests:
                key = str(interest or "").strip().casefold()
                related.extend(_RELATED_INTERESTS.get(key, ()))
            # An interest name we do not recognise (for example a free-text Arabic
            # phrase supplied by the model) has no related map. Fall back to the
            # city's core sightseeing categories so a multi-day plan never ends up
            # with empty days while places are available.
            related.extend(_FALLBACK_INTERESTS)
            for category in dict.fromkeys(related):
                if len(selected_places) >= target_places:
                    break
                for place in search_places(city=city, category=category):
                    if str(place["id"]) in excluded_ids:
                        continue
                    add_place(place, "optional")

        # 3b. The filter returned nothing but the city does have places: retry
        # unfiltered for this city before ever saying there are no places.
        if not selected_places and destination_places:
            for place in destination_places:
                if str(place["id"]) in excluded_ids:
                    continue
                add_place(place, "optional")

    # 3b. Ask for input when nothing matched instead of passing an empty list on.
    if not selected_places:
        interest_text = (
            t(lang, "list_sep").join(str(interest) for interest in interests)
            if interests
            else t(lang, "your_interests")
        )
        return {
            "selected_places": [],
            "requires_user_input": True,
            "response": t(
                lang,
                "no_places_for_interests",
                city=city or t(lang, "your_destination"),
                interests=interest_text,
            ),
            "agent_results": {
                "places": {
                    "status": "failed",
                    "error": "No places matched the destination and interests.",
                },
            },
        }

    # 4. Report data-quality warnings for the selected places. Unknown or
    # conflicting source data is surfaced to the user instead of being hidden.
    places_by_id = {
        str(place.get("id")): place
        for place in destination_places
        if isinstance(place, dict)
    }
    selection_warnings: list[str] = []
    if omitted_cities:
        labels = [
            _city_name(city, lang)
            for city in dict.fromkeys(omitted_cities)
            if city
        ]
        if labels:
            warning = t(
                lang,
                "plan_omitted_cities",
                days=duration_days,
                cities=t(lang, "list_sep").join(labels),
            )
            selection_warnings.append(warning)
            destination_warnings.append(warning)
    # If the requested days cannot cover the editorial minimum (or every
    # must-see) of a base, say how many extra days would fix it instead of
    # silently dropping must-sees into an empty day.
    for shortfall in day_shortfalls:
        labels = t(lang, "list_sep").join(
            _city_name(city, lang) for city in shortfall["cities"]
        )
        warning = t(
            lang,
            "plan_shortfall_days",
            cities=labels,
            extra=shortfall["extra_days"],
        )
        selection_warnings.append(warning)
        destination_warnings.append(warning)
    # A requested city with no rows in the places table is reported explicitly
    # instead of looking like the plan simply ignored it.
    if city and not is_country_destination(city):
        try:
            requested_cities = find_city_names(str(city))
        except Exception:  # the registry is DB-backed; tests use an empty DB
            requested_cities = []
        missing_cities = [
            requested for requested in requested_cities if requested not in destinations
        ]
        for requested in dict.fromkeys(missing_cities):
            warning = t(lang, "plan_city_no_places", city=_city_name(requested, lang))
            selection_warnings.append(warning)
            destination_warnings.append(warning)
    selected_details: list[dict[str, Any]] = []
    for item in selected_places:
        place = places_by_id.get(item["id"])
        if not place:
            continue
        display_name = (
            place.get("name_ar") if lang == "ar" and place.get("name_ar")
            else place.get("name")
        )
        price_status = place.get("price_status") or "unknown"
        hours_status = place.get("hours_status") or "unknown"

        if price_status == "conflicting":
            selection_warnings.append(
                t(lang, "place_price_conflicting", name=display_name)
            )
        elif price_status in {"unknown", "unavailable"}:
            selection_warnings.append(
                t(lang, "place_price_unknown", name=display_name)
            )
        elif price_status == "free_unconfirmed":
            selection_warnings.append(
                t(lang, "place_price_free_unconfirmed", name=display_name)
            )

        if hours_status in {"unknown", "conflicting", "conditional", "trip_based"}:
            selection_warnings.append(
                t(lang, "place_hours_unconfirmed", name=display_name)
            )

        selected_details.append({
            "id": item["id"],
            "priority": item["priority"],
            "name": place.get("name"),
            "name_ar": place.get("name_ar"),
            "city": place.get("city"),
            "price_status": price_status,
            "hours_status": hours_status,
        })

    # 4b. Return selected place IDs and priorities.
    return {
        "selected_places": selected_places,
        "selected_place_details": selected_details,
        "warnings": selection_warnings,
        "destination_warnings": destination_warnings,
        "requires_user_input": False,
        "response": None,
        "agent_results": {
            "places": {
                "status": "success",
                "total_places": len(selected_places),
                "cities": sorted({
                    detail["city"] for detail in selected_details if detail.get("city")
                }),
                "warnings": selection_warnings,
            },
        },
    }

