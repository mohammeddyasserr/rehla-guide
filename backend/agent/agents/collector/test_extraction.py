"""Deterministic extraction must fill explicit details without guessing."""

import os
import sys
from pathlib import Path

BACKEND_DIR = Path(__file__).resolve().parents[3]
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

os.environ.setdefault("DATABASE_URL", "sqlite://")

from agent.agents.collector.extraction import (  # noqa: E402
    extract_trip_updates,
    is_country_destination,
)


def test_iso_and_english_dates():
    assert extract_trip_updates("I will start from Cairo on 12 December 2026.") == {
        "start_date": "2026-12-12",
        "starting_point": "Cairo",
    }
    assert extract_trip_updates("December 12, 2026") == {"start_date": "2026-12-12"}
    assert extract_trip_updates("2026-12-12") == {"start_date": "2026-12-12"}


def test_month_only_is_not_a_date():
    assert "start_date" not in extract_trip_updates("I am travelling in March.")


def test_pronoun_party_size_is_read_as_travellers():
    # A short answer after a clarification request must fill both slots at once.
    updates = extract_trip_updates("5 ايام و احنا 2")
    assert updates["duration_days"] == 5
    assert updates["traveler_count"] == 2

    for text in ("احنا 4", "إحنا 4", "نحن 4", "عددنا 4", "we are 4", "we're 4"):
        assert extract_trip_updates(text).get("traveler_count") == 4, text

    # "we are 2 days" states a duration, not a party size.
    assert "traveler_count" not in extract_trip_updates("we are 2 days in Luxor")


def test_bare_city_answers_the_open_question():
    existing = {"destination": "Cairo", "duration_days": 2}
    updates = extract_trip_updates(
        "Cairo, 11 December 2026.",
        existing=existing,
        missing=["starting_point", "start_date", "traveler_count"],
    )
    assert updates["start_date"] == "2026-12-11"
    assert updates["starting_point"] == "Cairo"
    assert "destination" not in updates


def test_people_nationality_and_budget():
    updates = extract_trip_updates("2 adults, Egyptian, 10000 EGP.")
    assert updates["traveler_count"] == 2
    assert updates["nationality"] == "egyptian"
    assert updates["budget_amount"] == 10000
    assert updates["budget_currency"] == "EGP"


def test_arabic_dual_traveler_count():
    # "لشخصين" (for two people) and "فردين" carry no digit.
    assert extract_trip_updates("عاوز خطة 3 ايام في القاهرة لشخصين")["traveler_count"] == 2
    assert extract_trip_updates("رحلة للفردين في الأقصر")["traveler_count"] == 2


def test_egyptian_nationality_after_we_are():
    # Egyptian Arabic uses "احنا" (we) instead of "نحن".
    assert extract_trip_updates("احنا مصريين ونهتم بالتاريخ")["nationality"] == "egyptian"
    assert extract_trip_updates("إحنا مصريين")["nationality"] == "egyptian"
    # A conjunction is glued to the word: "ومصريين".
    assert extract_trip_updates(
        "عاوز خطة يومين في القاهرة من 15 ديسمبر 2026 لشخصين ومصريين"
    )["nationality"] == "egyptian"


def test_arabic_dual_duration():
    # "يومين" (two days) / "ليلتين" (two nights) carry no digit.
    assert extract_trip_updates("عاوز خطة يومين في القاهرة")["duration_days"] == 2
    assert extract_trip_updates("رحلة ليلتين في الأقصر")["duration_days"] == 2


def test_arabic_bare_singular_duration_and_traveller():
    updates = extract_trip_updates(
        "عاوز خطة يوم في القاهرة لشخص واحد وميزانية 10 جنيه"
    )
    assert updates["duration_days"] == 1
    assert updates["traveler_count"] == 1
    # A weekday is not a duration.
    assert "duration_days" not in extract_trip_updates("هل المتحف مفتوح يوم الجمعة؟")
    # A digit still wins over the singular fallback.
    assert extract_trip_updates("خطة 3 أيام لـ 4 أشخاص")["traveler_count"] == 4


def test_interests():
    assert extract_trip_updates("History and museums.")["interests"] == [
        "history",
        "museums",
    ]
    assert extract_trip_updates("تاريخي ومتاحف")["interests"] == [
        "history",
        "museums",
    ]


def test_generic_sightseeing_answer_is_an_explicit_no_preference():
    # The planner asks "what are you interested in?"; "أماكن سياحية" and
    # "tourist attractions" are valid answers that must not re-trigger the
    # question or be mistaken for an unknown category.
    for answer in (
        "أماكن سياحية",
        "اماكن سياحيه",
        "معالم سياحية",
        "tourist attractions",
        "sightseeing",
        "places to visit",
    ):
        assert extract_trip_updates(answer)["interests"] == [], answer


def test_plan_sentence():
    updates = extract_trip_updates("Plan a 2-day trip to Cairo.")
    assert updates["destination"] == "Cairo"
    assert updates["duration_days"] == 2


def test_arabic_give_me_is_not_a_religious_interest():
    # "اديني" (give me) contains the letters of "دين" (religion). Substring
    # matching tagged a normal itinerary request as a religious-interest trip.
    updates = extract_trip_updates("طيب اديني خطه زمنيه ازور فيها الاقصر في 3 ايام")
    assert updates["destination"] == "Luxor"
    assert updates["duration_days"] == 3
    assert "interests" not in updates

    # "ديني" is also Egyptian Arabic for "give me", as in "ديني خطة".
    assert "interests" not in extract_trip_updates(
        "ديني خطه لمده 3 ايام بالاماكن الي اروحها"
    )
    # Alone it still means "my religion".
    assert extract_trip_updates("ديني")["interests"] == ["religion"]
    assert extract_trip_updates("رحلة دينية")["interests"] == ["religion"]

    landmarks = extract_trip_updates("عاوز خطة لزيارة المعالم الأثرية في الأقصر")
    assert landmarks["destination"] == "Luxor"
    assert landmarks["interests"] == ["archaeology"]


def test_arabic_interest_words_still_match_with_prefixes():
    assert extract_trip_updates("والمتاحف")["interests"] == ["museums"]
    assert extract_trip_updates("بالمتحف")["interests"] == ["museums"]
    assert extract_trip_updates("للمتحف")["interests"] == ["museums"]
    assert extract_trip_updates("مسجد وكنيسة")["interests"] == ["religion"]


def test_museum_names_are_not_nationality():
    for text in (
        "What can I see at the Grand Egyptian Museum?",
        "Tell me about the Egyptian Museum in Tahrir.",
        "Tell me about Egyptian Civilization.",
        "How much is the Egyptian pound worth?",
        "Tell me about Egyptian food.",
        "What is Egyptian culture like?",
        "إيه اللي ممكن أشوفه في المتحف المصري الكبير؟",
        "كلمني عن الطعام المصري.",
    ):
        updates = extract_trip_updates(text)
        assert "nationality" not in updates, text


def test_stated_nationality_is_detected():
    assert extract_trip_updates("I am Egyptian.")["nationality"] == "egyptian"
    assert extract_trip_updates("We are Egyptian citizens.")["nationality"] == "egyptian"
    assert extract_trip_updates("Egyptian adult, 2 tickets.")["nationality"] == "egyptian"
    assert extract_trip_updates("أنا مصري.")["nationality"] == "egyptian"
    assert extract_trip_updates("foreign tourists")["nationality"] == "foreigner"


def test_arabic_budget_and_nationality():
    updates = extract_trip_updates("الميزانية 10000 جنيه، مصريين")
    assert updates["budget_amount"] == 10000
    assert updates["budget_currency"] == "EGP"
    assert updates["nationality"] == "egyptian"


def test_arabic_month_date_with_and_without_year():
    assert extract_trip_updates("12 ديسمبر 2026")["start_date"] == "2026-12-12"
    assert extract_trip_updates("ديسمبر 12، 2026")["start_date"] == "2026-12-12"

    # Without a year the next occurrence is used, never a past date.
    updates = extract_trip_updates("12 ديسمبر")
    year, month, day = (int(part) for part in updates["start_date"].split("-"))
    assert (month, day) == (12, 12)
    from datetime import date

    assert date(year, month, day) >= date.today()


def test_relative_arabic_and_english_dates():
    from datetime import date, timedelta

    assert extract_trip_updates("هبدأ من بكرة")["start_date"] == (
        date.today() + timedelta(days=1)
    ).isoformat()
    assert extract_trip_updates("tomorrow")["start_date"] == (
        date.today() + timedelta(days=1)
    ).isoformat()
    assert extract_trip_updates("بعد بكرة")["start_date"] == (
        date.today() + timedelta(days=2)
    ).isoformat()


def test_arabic_dual_children_and_saudi_budget():
    updates = extract_trip_updates("هبقى انا و معايا طفلين و الميزانيه 3000 ريال")
    assert updates["children_count"] == 2
    assert updates["traveler_count"] == 3
    assert updates["budget_amount"] == 3000
    assert updates["budget_currency"] == "SAR"


def test_nationality_after_a_traveller_noun_is_recognised():
    # "مسافر مع شخصين مصريين" was not recognised as an Egyptian nationality,
    # so the intake form asked for nationality again even after the user had
    # answered it.
    updates = extract_trip_updates(
        "أنا مسافر مع شخصين مصريين من 15 ديسمبر 2026، ميزانيتي 30000 جنيه"
    )

    assert updates["nationality"] == "egyptian"
    # The speaker travels with two people, so the party is three.
    assert updates["traveler_count"] == 3
    assert updates["budget_amount"] == 30000
    assert updates["budget_currency"] == "EGP"


def test_travelling_with_companions_counts_the_speaker():
    assert extract_trip_updates("أنا مسافر مع شخصين مصريين")["traveler_count"] == 3
    assert extract_trip_updates("مسافر مع فردين")["traveler_count"] == 3
    assert extract_trip_updates("هسافر معايا شخصين")["traveler_count"] == 3
    assert extract_trip_updates("I am travelling with two people")["traveler_count"] == 3
    assert extract_trip_updates("traveling with 3 friends and me")["traveler_count"] == 4
    # The whole party, not companions: no extra speaker.
    assert extract_trip_updates("عاوز خطة لشخصين")["traveler_count"] == 2
    assert extract_trip_updates("a trip for two people")["traveler_count"] == 2


def test_non_egyptian_nationalities_use_foreigner_prices():
    # Ticket data only has Egyptian and foreign-visitor prices, so a stated
    # non-Egyptian nationality must resolve to "foreigner" instead of leaving
    # the nationality question open.
    assert extract_trip_updates("احنا سعوديين")["nationality"] == "foreigner"
    assert extract_trip_updates("we are Saudi")["nationality"] == "foreigner"


def test_a_trip_can_name_more_than_one_city():
    # Only the first city used to survive, so "Luxor and Aswan" silently became
    # a Luxor-only plan.
    assert extract_trip_updates("رحلة يومين في الأقصر وأسوان")["destination"] == (
        "Luxor, Aswan"
    )
    assert extract_trip_updates("Luxor and Aswan")["destination"] == "Luxor, Aswan"
    assert extract_trip_updates("كل أماكن الأقصر و أسوان")["destination"] == (
        "Luxor, Aswan"
    )

    # The starting city is not part of the destination.
    updates = extract_trip_updates("I will start from Cairo and go to Aswan")
    assert updates["starting_point"] == "Cairo"
    assert updates["destination"] == "Aswan"


def test_multi_city_order_follows_the_message():
    assert extract_trip_updates("Aswan then Luxor")["destination"] == "Aswan, Luxor"
    assert extract_trip_updates("أنا كويتي")["nationality"] == "foreigner"
    # Egyptian still wins when it is the stated nationality.
    assert extract_trip_updates("أنا مصري")["nationality"] == "egyptian"


def test_cairo_and_giza_are_both_kept():
    updates = extract_trip_updates("عاوز خطة يومين في القاهرة والجيزة")
    assert updates["destination"] == "Cairo, Giza"
    assert updates["duration_days"] == 2

    english = extract_trip_updates("two days in Cairo and Giza")
    assert english["destination"] == "Cairo, Giza"


def test_a_week_across_egypt_is_a_country_request():
    updates = extract_trip_updates(
        "عاوز اسبوع اروح فيه المعالم السياحيه بتاعه مصر كلها"
    )
    assert updates["destination"] == "Egypt"
    assert updates["duration_days"] == 7
    # "المعالم السياحية" is generic sightseeing, not a narrow archaeology
    # filter, so the planner can use every city's highlights.
    assert updates["interests"] == []

    assert extract_trip_updates("a week in Egypt")["destination"] == "Egypt"
    assert extract_trip_updates("two weeks in Egypt")["duration_days"] == 14
    assert extract_trip_updates("خطة 7 أيام في مصر")["destination"] == "Egypt"


def test_origin_word_min_is_not_a_starting_point():
    # "احنا من السعوديه" means "we are from Saudi", not a departure city.
    # Reading it as one removed Luxor from the "Luxor and Aswan" trip.
    updates = extract_trip_updates(
        "15 ديسمبر و احنا 4 و احنا من السعوديه الميزانيه 1000 ريال "
        "و عاوز اشوف كل المعالم السياحيه في الاقصر و اسوان لمده 3 ايام"
    )
    assert "starting_point" not in updates
    assert updates["cities"] == ["Luxor", "Aswan"]
    assert updates["destination"] == "Luxor, Aswan"
    assert updates["interests"] == []


def test_old_cairo_is_a_district_not_the_whole_country():
    assert "destination" not in extract_trip_updates("عاوز خطة في مصر القديمة")
    # "Old Cairo" is a Cairo district: it may resolve to Cairo, never to Egypt.
    english = extract_trip_updates("a plan in Old Cairo").get("destination")
    assert english != "Egypt"
    assert is_country_destination("Old Cairo") is False
