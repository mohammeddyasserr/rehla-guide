"""Shared, dependency-free helpers for multi-city itinerary planning.

Both the place selector and the scheduler need to agree on which cities belong
to one travel base and how many days each base deserves. Keeping the maths in
one small module avoids the selector planning a day that the scheduler then
allocates to a different city.
"""

from __future__ import annotations

import math
from collections.abc import Mapping, Sequence

# The cluster threshold is owned by agent.tools.planner_config
# (PLANNER_CLUSTER_KM) so the selector and scheduler cannot drift apart.


def haversine_km(
    first: tuple[float, float],
    second: tuple[float, float],
) -> float:
    """Great-circle distance in kilometres between two (lat, lng) points."""
    lat1, lng1 = first
    lat2, lng2 = second
    radius = 6371.0
    phi1, phi2 = math.radians(lat1), math.radians(lat2)
    d_phi = math.radians(lat2 - lat1)
    d_lambda = math.radians(lng2 - lng1)
    h = (
        math.sin(d_phi / 2) ** 2
        + math.cos(phi1) * math.cos(phi2) * math.sin(d_lambda / 2) ** 2
    )
    return 2 * radius * math.asin(math.sqrt(h))


def centroid(points: Sequence[tuple[float, float]]) -> tuple[float, float]:
    """Mean latitude/longitude of the points, or (0, 0) when empty."""
    if not points:
        return (0.0, 0.0)
    return (
        sum(point[0] for point in points) / len(points),
        sum(point[1] for point in points) / len(points),
    )


def median_point(points: Sequence[tuple[float, float]]) -> tuple[float, float]:
    """Component-wise median of the points, or (0, 0) when empty.

    A city base should not be dragged into the desert by one far outlier.
    Aswan, for example, stores Abu Simbel about 280 km south of the city; the
    mean of its places would put the base halfway there, while the median
    stays in Aswan itself.
    """
    if not points:
        return (0.0, 0.0)
    latitudes = sorted(point[0] for point in points)
    longitudes = sorted(point[1] for point in points)
    middle = len(points) // 2
    if len(points) % 2:
        return (latitudes[middle], longitudes[middle])
    return (
        (latitudes[middle - 1] + latitudes[middle]) / 2,
        (longitudes[middle - 1] + longitudes[middle]) / 2,
    )


def cluster_cities(
    centroids: Mapping[str, tuple[float, float]],
    max_km: float | None = None,
    bases: Mapping[str, str] | None = None,
) -> list[list[str]]:
    """Group nearby cities into travel bases.

    ``bases`` (from the city profile data) forces cities that share one hotel
    base to stay together. Remaining bases are then merged when they are within
    the configured threshold. ``centroids`` must be ordered by preference (for
    example most places first); the first remaining city seeds each cluster.
    """
    if max_km is None:
        from agent.tools.planner_config import get_planner_config

        max_km = get_planner_config().cluster_km

    remaining = [name for name in centroids if name]
    if bases:
        grouped: dict[str, list[str]] = {}
        for name in remaining:
            grouped.setdefault(str(bases.get(name) or name), []).append(name)
        initial = list(grouped.values())
    else:
        initial = [[name] for name in remaining]

    clusters: list[list[str]] = []
    while initial:
        seed_cluster = initial.pop(0)
        seed = seed_cluster[0]
        merged = list(seed_cluster)
        farther: list[list[str]] = []
        for cluster in initial:
            if haversine_km(centroids[seed], centroids[cluster[0]]) <= max_km:
                merged.extend(cluster)
            else:
                farther.append(cluster)
        initial = farther
        clusters.append(merged)
    return clusters


def nearest_order(
    centroids: Mapping[str, tuple[float, float]],
    start: tuple[float, float],
) -> list[str]:
    """Order city bases by a greedy route improved with 2-opt.

    A pure greedy route can strand a dead-end spur (Siwa west of Cairo) at the
    end of the trip, forcing a long backtrack. After the greedy seed, 2-opt
    swaps segments whenever they shorten the total route, and a small
    dead-end penalty keeps a one-neighbour base from being the final stop when
    another order is no longer.
    """
    remaining = [name for name in centroids if name]
    order: list[str] = []
    current = start
    while remaining:
        next_name = min(
            remaining,
            key=lambda name: (haversine_km(current, centroids[name]), name),
        )
        order.append(next_name)
        remaining.remove(next_name)
        current = centroids[next_name]
    if len(order) < 3:
        return order

    def _length(route: list[str]) -> float:
        points = [start, *(centroids[name] for name in route)]
        total = sum(
            haversine_km(points[index], points[index + 1])
            for index in range(len(points) - 1)
        )
        # Penalise ending on a base whose nearest neighbour is very far: a
        # dead-end spur is a better excursion in the middle than the last leg.
        last = centroids[route[-1]]
        other = [centroids[name] for name in route[:-1]] or [start]
        nearest = min(haversine_km(last, point) for point in other)
        if nearest > 250:
            total += nearest * 0.35
        return total

    improved = True
    while improved:
        improved = False
        best = _length(order)
        for first in range(len(order) - 1):
            for second in range(first + 2, len(order) + 1):
                candidate = (
                    order[:first]
                    + list(reversed(order[first:second]))
                    + order[second:]
                )
                score = _length(candidate)
                if score + 1e-6 < best:
                    order = candidate
                    best = score
                    improved = True
                    break
            if improved:
                break
    return order


def allocate_days(
    counts: Mapping[str, float],
    num_days: int,
) -> dict[str, int]:
    """Split ``num_days`` across bases in proportion to their demand weight.

    Every base that receives a day gets at least one. When there are more bases
    than days, only the bases with the most places receive a day; the rest are
    returned with no entry so the caller can report the omission honestly.
    """
    groups = [name for name, count in counts.items() if count > 0]
    if not groups or num_days <= 0:
        return {}

    order = {name: index for index, name in enumerate(groups)}
    if num_days < len(groups):
        kept = sorted(groups, key=lambda name: (-counts[name], order[name]))[:num_days]
        return {name: 1 for name in kept}

    total = sum(counts[name] for name in groups)
    quotas = {name: num_days * counts[name] / total for name in groups}
    allocation = {
        name: max(1, int(quotas[name])) for name in groups
    }

    # Flooring can overshoot when several bases were bumped up to one day.
    while sum(allocation.values()) > num_days:
        reducible = [name for name in groups if allocation[name] > 1]
        if not reducible:
            break
        name = max(
            reducible,
            key=lambda item: (
                allocation[item] - quotas[item],
                counts[item],
                -order[item],
            ),
        )
        allocation[name] -= 1

    # Largest-remainder method for any days left over.
    while sum(allocation.values()) < num_days:
        name = max(
            groups,
            key=lambda item: (
                quotas[item] - allocation[item],
                counts[item],
                -order[item],
            ),
        )
        allocation[name] += 1

    return allocation


__all__ = [
    "allocate_days",
    "centroid",
    "cluster_cities",
    "haversine_km",
    "median_point",
    "nearest_order",
]
