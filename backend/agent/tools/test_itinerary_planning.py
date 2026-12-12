"""Unit tests for the shared multi-city planning helpers."""

from agent.tools.itinerary_planning import (
    allocate_days,
    cluster_cities,
    median_point,
)


def test_median_point_ignores_a_far_outlier():
    points = [(24.09, 32.90), (24.03, 32.88), (24.05, 32.89), (22.34, 31.63)]

    latitude, longitude = median_point(points)

    # The mean would sit halfway to Abu Simbel; the median stays in Aswan.
    assert 24.0 < latitude < 24.1
    assert 32.8 < longitude < 33.0


def test_cairo_and_giza_share_a_base_but_luxor_does_not():
    clusters = cluster_cities({
        "Cairo": (30.0444, 31.2357),
        "Giza": (29.9765, 31.1320),
        "Luxor": (25.6872, 32.6396),
    })

    assert ["Cairo", "Giza"] in clusters
    assert ["Luxor"] in clusters


def test_allocate_days_sums_to_the_requested_length():
    allocation = allocate_days(
        {"Cairo, Giza": 9, "Luxor": 5, "Aswan": 4, "Alexandria": 3},
        7,
    )

    assert sum(allocation.values()) == 7
    assert all(days >= 1 for days in allocation.values())


def test_allocate_days_drops_bases_when_the_trip_is_too_short():
    allocation = allocate_days({"Cairo": 8, "Luxor": 5, "Aswan": 4}, 2)

    assert sum(allocation.values()) == 2
    assert set(allocation) == {"Cairo", "Luxor"}
