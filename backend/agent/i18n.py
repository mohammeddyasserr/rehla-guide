"""User-facing language handling for assistant replies.

One `response_language` ("en" or "ar") is chosen per turn from the latest user
message and kept in graph state, so short follow-ups such as "نعم" or "5"
continue in the conversation's language. Fixed assistant messages live here;
internal logs, diagnostics in `agent_results`, database values, and tool
schemas stay in English. Names, place names, dates, amounts, currency codes,
and IDs are passed in as values and never translated.
"""

from __future__ import annotations

import re
from typing import Any

SUPPORTED_LANGUAGES = ("en", "ar")
DEFAULT_LANGUAGE = "en"

_ARABIC_LETTER = re.compile(r"[؀-ۿݐ-ݿࢠ-ࣿﭐ-﷿ﹰ-﻿]")
_LATIN_LETTER = re.compile(r"[A-Za-z]")
_ARABIC_DIGITS_AND_MARKS = re.compile(r"[٠-٩۰-۹ً-ٰٟ]")


def detect_language(text: Any) -> str | None:
    """Return "ar", "en", or None when the text has no letters to judge by.

    Arabic messages often contain English place names ("أريد زيارة Cairo
    Tower"), so Arabic wins when its letters are at least half the Latin ones.
    """
    text = str(text or "")
    arabic = len(_ARABIC_LETTER.findall(text)) - len(_ARABIC_DIGITS_AND_MARKS.findall(text))
    latin = len(_LATIN_LETTER.findall(text))
    if arabic <= 0 and latin == 0:
        return None
    return "ar" if arabic > 0 and arabic * 2 >= latin else "en"


def normalize_language(value: Any) -> str:
    return value if value in SUPPORTED_LANGUAGES else DEFAULT_LANGUAGE


def resolve_language(latest_text: Any, previous: Any = None) -> str:
    """Language for this turn: the message's, else the conversation's, else English."""
    return detect_language(latest_text) or normalize_language(previous)


def state_language(state: dict[str, Any] | None) -> str:
    return normalize_language((state or {}).get("response_language"))


_LLM_LANGUAGE_INSTRUCTIONS = {
    "en": (
        "Write the reply in English. Use English place names only; do not "
        "include Arabic script or Arabic-only descriptions."
    ),
    "ar": (
        "Write the reply in Modern Standard Arabic with correct grammar and "
        "established Egyptian place names. Keep names, place names, dates, "
        "numbers, costs, currency codes, and IDs exactly as they appear in the "
        "supplied data; do not translate, transliterate, or change them. "
        "Use «البالغين المصريين» (not «بالغون مصرين»), «الجيزة» (not «حلوان»), "
        "«منقرع», «خفرع», «خوفو», and «العجيبة» (not «الوحي»)."
    ),
}


def llm_language_instruction(lang: Any) -> str:
    return _LLM_LANGUAGE_INSTRUCTIONS[normalize_language(lang)]


MESSAGES: dict[str, dict[str, str]] = {
    "en": {
        # List joining
        "list_sep": ", ",
        "list_last_sep": ", or ",
        "or": " or ",
        "error_sep": "; ",
        # Collector
        "ask.destination": "Where would you like to go?",
        "ask.duration_days": "How many days will your trip last?",
        "ask.start_date": "When will your trip start?",
        "ask.traveler_count": "How many people are traveling?",
        "ask.children_count": "How many children are traveling?",
        "ask.nationality": "What is the travelers' nationality?",
        "ask.interests": "What are you interested in seeing or doing?",
        "ask.budget_amount": "What is your approximate budget?",
        "ask.budget_currency": "Which currency should I use for the budget?",
        "ask.starting_point": "Where would you like to start your trip from?",
        "ask.intro": "A few details and I'll build your plan:",
        "ask.budget": "What is your approximate budget, and in which currency?",
        "ask.ack": "Got it — {summary}.",
        "known.destination": "{place}",
        "known.duration": "{days} days",
        "known.start_date": "starting {date}",
        "known.travelers": "{count} travellers",
        "known.budget": "{amount} {currency}",
        "correct_details": "Please correct these trip details: {errors}.",
        "invalid.budget_not_number": "budget_amount must be a number",
        "invalid.budget_not_finite": "budget_amount must be a finite number",
        "invalid.budget_negative": "budget_amount cannot be negative",
        "invalid.travelers_not_whole": "traveler_count must be a whole number",
        "invalid.travelers_min": "traveler_count must be at least 1",
        "invalid.children_not_whole": "children_count must be a whole number",
        "invalid.children_negative": "children_count cannot be negative",
        "invalid.children_exceed": "children_count cannot exceed traveler_count",
        "starting_point_not_found": "{error} Please provide a clearer starting address or place name.",
        "starting_point_unavailable": (
            "I couldn't verify that starting point right now. Please try again in a moment."
        ),
        # Places
        "place_did_you_mean": "What do you mean by '{name}'? Did you mean {options}?",
        "place_not_found": (
            "I couldn't find a place matching '{name}'. Could you clarify the place name?"
        ),
        "place_price_conflicting": (
            "Sources disagree on the ticket price for {name}; it is not treated as free."
        ),
        "place_price_unknown": (
            "The ticket price for {name} is not confirmed; it is not included as a known cost."
        ),
        "place_price_free_unconfirmed": (
            "Free entry for {name} is unconfirmed and needs verification."
        ),
        "place_hours_unconfirmed": (
            "Opening hours for {name} are unconfirmed; the plan does not assume it is closed."
        ),
        "no_places_for_interests": (
            "I couldn't find places in {city} matching {interests}. Could you name specific places "
            "you'd like to visit, or choose different interests?"
        ),
        "your_destination": "your destination",
        "your_interests": "your interests",
        # Budget
        "budget_failed": "I couldn't prepare the budget: {error}",
        "budget_no_places_selected": (
            "No places were selected for this trip. "
            "Please check the destination, interests, and must-visit places."
        ),
        "budget_places_unavailable": "None of the selected places are available in the database.",
        # Scheduler
        "budget_unavailable": "The budget plan is unavailable.",
        "schedule_needs_places": "I need budget-approved places before I can create the schedule.",
        "schedule_needs_starting_point": (
            "I need an accommodation location or starting point with coordinates "
            "before I can create the schedule."
        ),
        "schedule_failed": "I couldn't create the schedule: {error}",
        "schedule_places_dont_fit": (
            "I couldn't fit these places into the schedule: {names}. "
            "Please remove or reconsider one or more must-visit places, or adjust the trip dates."
        ),
        # Validation
        "validation_failed": (
            "I couldn't validate the trip plan: {errors}. "
            "Please update the trip details or ask me to try again."
        ),
        "plan_visit": "{place} ({cost} {currency})",
        "plan_visit_cost_unavailable": "{place} (cost unavailable)",
        "plan_optional_marker": "optional",
        "plan_day_times": "{start}–{end}, {count} items",
        "plan_no_visits": "No scheduled visits",
        "plan_day": "Day {day} ({date}): {visits}. Total for the day: {total} {currency}.",
        "plan_day_partial": (
            "Day {day} ({date}): {visits}. Known total for the day: {total} {currency} "
            "(partial; some costs are unknown)."
        ),
        "plan_day_partial_zero": (
            "Day {day} ({date}): {visits}. No costs are known for this day."
        ),
        "plan_trip_total": "Estimated total for the trip: {total} {currency}.",
        "plan_trip_total_partial": (
            "This total only covers confirmed prices; some costs are unknown."
        ),
        "plan_trip_total_equivalent": (
            "Approximate local equivalent: {total} {currency}."
        ),
        "plan_rate_line": (
            "Exchange rate: 1 {currency} = {rate} EGP — {source}, {date}{approximate}."
        ),
        "plan_source_frankfurter": "Frankfurter",
        "plan_source_configured_fallback": "configured fallback",
        "plan_source_provided": "provided rate",
        "plan_source_identity": "same currency",
        "plan_approximate_suffix": " (approximate)",
        "plan_price_basis": (
            "Prices are per person (travelers: {travelers})."
        ),
        "plan_per_person_total": (
            "Per-person total: {total} {currency} (≈ {egp} EGP)."
        ),
        "plan_group_total": (
            "Group total for {travelers} traveler(s): {total} {currency} (≈ {egp} EGP)."
        ),
        "plan_budget_within": (
            "Your budget is {limit} {currency} (≈ {limit_egp} EGP); "
            "the group total is within it by {remaining} {currency}."
        ),
        "plan_budget_over": (
            "Your budget is {limit} {currency} (≈ {limit_egp} EGP); "
            "the known group total exceeds it by {gap} {currency}."
        ),
        "plan_budget_none": (
            "No budget was provided, so this plan shows totals only."
        ),
        "plan_exclusions": (
            "Not included: hotels, food, inter-city transport, and activities "
            "with unknown prices."
        ),
        "plan_visit_both": "{place} ({cost} {currency} ≈ {egp} EGP)",
        "plan_day_both": (
            "Day {day} ({date}): {visits}. Total for the day: "
            "{total} {currency} (≈ {egp} EGP)."
        ),
        "plan_day_partial_both": (
            "Day {day} ({date}): {visits}. Known total for the day: "
            "{total} {currency} (≈ {egp} EGP) (partial; some costs are unknown)."
        ),
        "plan_omitted_cities": (
            "A {days}-day trip cannot cover every city you named; this plan "
            "leaves out {cities}. Add more days to include them."
        ),
        "plan_city_no_places": (
            "There are no places stored for {city}, so it could not be added to the plan."
        ),
        "plan_multi_base": (
            "This route changes the base city: {cities}. Each block starts "
            "from a hotel base in that city; it is not one hotel for the whole trip."
        ),
        "plan_multi_base_leg": (
            "Travel from {origin} to {destination} takes about {minutes} minutes; "
            "it is included in the first day there."
        ),
        "plan_transfer_name": "Transfer: {origin} → {destination}",
        "plan_transfer_tight": (
            "The transfer from {origin} to {destination} takes about {minutes} minutes; "
            "the first day there has very little visiting time."
        ),
        "plan_compressed_trip": (
            "{days} day(s) for {cities}: this is a compressed trip, so some stops are "
            "left out and the dropped list explains why."
        ),
        "plan_lunch_break": "Lunch break",
        "plan_unknown_leg": (
            "{name}: no road route was available; travel time is unknown."
        ),
        "plan_hours_unknown": (
            "{name}: opening hours are unknown; the visit was not assumed to be closed."
        ),
        "plan_outside_hours": (
            "{name}: the scheduled visit falls outside the known opening window."
        ),
        "plan_past_window": (
            "{name}: the visit would extend past the daily visiting window."
        ),
        "plan_minimum_duration": (
            "{name}: the visit duration was raised to the {minutes}-minute minimum for a major site."
        ),
        "plan_default_duration": (
            "{name}: no visit duration was provided; a neutral 60-minute default was used."
        ),
        "plan_return_unknown": "Return travel time to the starting point is unknown.",
        "plan_free_day": "No visits are scheduled on this day; the day is left free.",
        "plan_dropped_window": "it did not fit inside the daily visiting window",
        "plan_dropped_days": "there were not enough days to include this city",
        "plan_dropped_generic": "it could not be scheduled",
        "plan_dropped_places": "{places}: {reason}.",
        "plan_travel_estimate": (
            "Road routing was unavailable; travel times are straight-line "
            "estimates, not exact road durations."
        ),
        "plan_warning_line": "Note: {warning}",
        "plan_more_warnings": "…and {count} more notes in the plan details.",
        "plan_one_more_warning": "…and one more note in the plan details.",
        "plan_two_more_warnings": "…and two more notes in the plan details.",
        "plan_shortfall_days": (
            "{cities}: the requested days are below the minimum for a good visit; "
            "add {extra} more day(s) to cover the must-see places."
        ),
        "plan_short_overview": (
            "I prepared {days_text} with {visits_text}, including {places_text}. "
            "All times, notes, and details are in the plan card."
        ),
        "plan_totals_both": (
            "Per person: {per} {currency} (≈ {per_egp} EGP); group for "
            "{travelers_text}: {group} {currency} (≈ {group_egp} EGP)."
        ),
        "plan_totals_same": (
            "Per person: {per} {currency}; group for {travelers_text}: "
            "{group} {currency}."
        ),
        "plan_totals_unknown": (
            "Ticket costs for the scheduled places are not confirmed yet, so no "
            "total is shown."
        ),
        "plan_budget_within_same": (
            "Your budget is {limit} {currency}; the group total is within it "
            "by {remaining} {currency}."
        ),
        "plan_budget_over_same": (
            "Your budget is {limit} {currency}; the known group total exceeds "
            "it by {gap} {currency}."
        ),
        # RAG
        "rag_failed": "I couldn't answer that travel question right now. Please try again in a moment.",
        "rag_empty": (
            "The travel knowledge base is not populated yet, so I can't answer "
            "that from verified sources. Please try again later."
        ),
        "rag_extract_intro": (
            "Here is what the verified travel guide says about your question:"
        ),
        "rag_extract_outro": (
            "These are excerpts from the guide. Ask about a specific place if "
            "you want more detail."
        ),
        "rag_topic_missing": (
            "The verified guide does not cover {topic} yet, so I won't guess. "
            "Ask about a specific place, its prices, or its opening hours."
        ),
        "rag_not_covered": (
            "The verified travel guide does not cover that yet, so I won't "
            "guess. Ask about an Egyptian place, its prices, or its opening "
            "hours."
        ),
        "rag_price_unknown": (
            "No confirmed ticket price for this place is available in the "
            "knowledge base."
        ),
        "rag_grounding_removed": (
            "Some details could not be verified from the retrieved sources and "
            "were removed."
        ),
        # Revision
        "revision_updated": "I updated your plan.",
        "revision_changed": "Changed {field} to {value}.",
        "revision_removed": "Removed {name}.",
        "revision_added": "Added {name}.",
        "revision_rescope_all": "Including every available place in the requested cities.",
        "revision_already_in_plan": "{name} is already in your plan.",
        "revision_what_change": "What would you like to change in your plan?",
        "plan_scope_question": (
            "Should I add {cities} to your current plan, or start a new plan "
            "for these cities?"
        ),
        "overview_intro": "From our database ({count} in total):",
        "overview_places_heading": "Places in {city}:",
        "overview_activities_heading": "Activities in {city}:",
        "overview_no_data": "No stored places or activities for {city} yet.",
        "overview_must_see": "must-see",
        "revision_which_remove": "Which place should I remove: {options}?",
        "revision_place_not_found": (
            "I couldn't find '{name}' in your current plan. Which place should I remove?"
        ),
        "revision_exact_date": "Which exact start date (YYYY-MM-DD) should I move your trip to?",
        "revision_failed": "I couldn't apply that change. {reason}\n\nYour current plan has not been changed.",
        "revision_error": "Something went wrong while updating the plan.",
        "choice_which": "Which one do you mean: {options}?",
        "field.destination": "destination",
        "field.interests": "interests",
        "field.must_visit_places": "must-visit places",
        "field.budget_amount": "budget",
        "field.budget_currency": "budget currency",
        "field.traveler_count": "number of travelers",
        "field.children_count": "number of children",
        "field.nationality": "nationality",
        "field.start_date": "start date",
        "field.duration_days": "trip length (days)",
        "field.starting_point": "starting point",
        "interest.history": "history",
        "interest.museums": "museums",
        "interest.archaeology": "archaeology",
        "interest.photography": "photography",
        "interest.culture": "culture",
        "interest.religion": "religion",
        "interest.architecture": "architecture",
        "interest.nature": "nature",
        "interest.food": "food",
        "interest.shopping": "shopping",
        "interest.beaches": "beaches",
        "interest.hiking": "hiking",
        "interest.recreational": "recreation",
        "interest.relaxation": "relaxation",
        "none": "none",
        # API fallbacks
        "plan_ready": "Your trip plan is ready.",
        "assistant_unavailable": "The trip assistant could not process this message.",
        "fallback_unavailable": (
            "The assistant is temporarily unavailable. Please try again in a moment."
        ),
        "fallback_greeting": (
            "Hello! I'm Rehla Guide, your travel assistant for Egypt. I can "
            "build a trip plan or answer questions about sights, prices, and "
            "opening hours. What would you like to start with?"
        ),
        "fallback_thanks": (
            "You're welcome! Tell me if you want to adjust the plan or ask "
            "about another place."
        ),
        "fallback_goodbye": (
            "Goodbye! I'll be here whenever you want to plan your next trip."
        ),
        "fallback_help": (
            "I can help you plan a trip in Egypt or answer questions about "
            "sights, prices, and opening hours. For example: \"Plan 3 days in Cairo.\""
        ),
    },
    "ar": {
        "list_sep": "، ",
        "list_last_sep": "، أو ",
        "or": " أو ",
        "error_sep": "؛ ",
        "ask.destination": "إلى أين تودّ السفر؟",
        "ask.duration_days": "كم يومًا ستستغرق رحلتك؟",
        "ask.start_date": "متى ستبدأ رحلتك؟",
        "ask.traveler_count": "كم عدد المسافرين؟",
        "ask.children_count": "كم عدد الأطفال المسافرين؟",
        "ask.nationality": "ما جنسية المسافرين؟",
        "ask.interests": "ما الذي تهتم برؤيته أو القيام به؟",
        "ask.budget_amount": "ما ميزانيتك التقريبية؟",
        "ask.budget_currency": "ما العملة التي تريد استخدامها للميزانية؟",
        "ask.starting_point": "من أين تودّ أن تبدأ رحلتك؟",
        "ask.intro": "بضع تفاصيل وسأجهّز خطتك:",
        "ask.budget": "ما ميزانيتك التقريبية، وبأي عملة؟",
        "ask.ack": "تمام — {summary}.",
        "known.destination": "{place}",
        "known.duration": "{days} أيام",
        "known.start_date": "تبدأ في {date}",
        "known.travelers": "{count} مسافرين",
        "known.budget": "{amount} {currency}",
        "correct_details": "يرجى تصحيح تفاصيل الرحلة التالية: {errors}.",
        "invalid.budget_not_number": "يجب أن تكون الميزانية رقمًا",
        "invalid.budget_not_finite": "يجب أن تكون الميزانية رقمًا محددًا",
        "invalid.budget_negative": "لا يمكن أن تكون الميزانية سالبة",
        "invalid.travelers_not_whole": "يجب أن يكون عدد المسافرين عددًا صحيحًا",
        "invalid.travelers_min": "يجب أن يكون عدد المسافرين واحدًا على الأقل",
        "invalid.children_not_whole": "يجب أن يكون عدد الأطفال عددًا صحيحًا",
        "invalid.children_negative": "لا يمكن أن يكون عدد الأطفال سالبًا",
        "invalid.children_exceed": "لا يمكن أن يتجاوز عدد الأطفال عدد المسافرين",
        "starting_point_not_found": (
            "تعذّر العثور على إحداثيات '{place}'. يرجى تقديم عنوان أو اسم مكان أوضح لنقطة البداية."
        ),
        "starting_point_unavailable": "تعذّر التحقق من نقطة البداية الآن. يرجى المحاولة مرة أخرى بعد قليل.",
        "place_did_you_mean": "ماذا تقصد بـ '{name}'؟ هل تقصد {options}؟",
        "place_not_found": "لم أجد مكانًا يطابق '{name}'. هل يمكنك توضيح اسم المكان؟",
        "place_price_conflicting": (
            "المصادر تختلف على سعر تذكرة {name}؛ ولا يُعامل على أنه مجاني."
        ),
        "place_price_unknown": (
            "سعر تذكرة {name} غير مؤكد؛ ولا تُضاف كمعلومة تكلفة مؤكدة."
        ),
        "place_price_free_unconfirmed": (
            "الدخول المجاني إلى {name} غير مؤكد ويحتاج إلى تحقق."
        ),
        "place_hours_unconfirmed": (
            "مواعيد فتح {name} غير مؤكدة؛ والخطة لا تفترض أنه مغلق."
        ),
        "no_places_for_interests": (
            "لم أجد أماكن في {city} تطابق {interests}. هل يمكنك ذكر أماكن محددة تودّ زيارتها، "
            "أو اختيار اهتمامات مختلفة؟"
        ),
        "your_destination": "وجهتك",
        "your_interests": "اهتماماتك",
        "budget_failed": "تعذّر إعداد الميزانية. يرجى مراجعة تفاصيل الرحلة والمحاولة مرة أخرى.",
        "budget_no_places_selected": (
            "تعذّر إعداد الميزانية: لم يتم اختيار أي أماكن لهذه الرحلة. "
            "يرجى مراجعة الوجهة والاهتمامات والأماكن المطلوب زيارتها."
        ),
        "budget_places_unavailable": "تعذّر إعداد الميزانية: لا يتوفر أي من الأماكن المختارة في قاعدة البيانات.",
        "budget_over_must_visit": (
            "تتجاوز الأماكن المطلوب زيارتها ميزانيتك بمقدار {excess} {currency}:\n"
            "{places}\n\n"
            "هل تودّ الاحتفاظ بهذه الأماكن وزيادة ميزانيتك إلى {total} {currency}؟ "
            "أرسل 'احتفظ' للموافقة، أو أخبرني بالمكان الذي تريد حذفه أو استبداله."
        ),
        "budget_place_line": "- {name}: {cost} {currency}",
        "budget_unavailable": "خطة الميزانية غير متاحة.",
        "schedule_needs_places": "أحتاج إلى أماكن معتمدة ضمن الميزانية قبل أن أتمكن من إنشاء الجدول.",
        "schedule_needs_starting_point": (
            "أحتاج إلى موقع الإقامة أو نقطة بداية بإحداثيات قبل أن أتمكن من إنشاء الجدول."
        ),
        "schedule_failed": "تعذّر إنشاء الجدول. يرجى تعديل تفاصيل الرحلة أو المحاولة مرة أخرى.",
        "schedule_places_dont_fit": (
            "تعذّر إدراج هذه الأماكن في الجدول: {names}. يرجى حذف مكان أو أكثر من الأماكن "
            "المطلوب زيارتها أو إعادة النظر فيها، أو تعديل تواريخ الرحلة."
        ),
        "validation_failed": (
            "تعذّر التحقق من خطة الرحلة. يرجى تحديث تفاصيل الرحلة أو أن تطلب مني المحاولة مرة أخرى."
        ),
        "plan_visit": "{place} ({cost} {currency})",
        "plan_visit_cost_unavailable": "{place} (التكلفة غير متاحة)",
        "plan_optional_marker": "اختياري",
        "plan_day_times": "{start}–{end}، {count} عناصر",
        "plan_no_visits": "لا توجد زيارات مجدولة",
        "plan_day": "اليوم {day} ({date}): {visits}. إجمالي اليوم: {total} {currency}.",
        "plan_day_partial": (
            "اليوم {day} ({date}): {visits}. الإجمالي المعروف لليوم: {total} {currency} "
            "(جزئي؛ بعض التكاليف غير معروفة)."
        ),
        "plan_day_partial_zero": (
            "اليوم {day} ({date}): {visits}. لا توجد تكاليف معروفة لهذا اليوم."
        ),
        "plan_trip_total": "الإجمالي التقديري للرحلة: {total} {currency}.",
        "plan_trip_total_partial": (
            "هذا الإجمالي يغطي الأسعار المؤكدة فقط؛ بعض التكاليف غير معروفة."
        ),
        "plan_trip_total_equivalent": (
            "ما يعادله بالعملة المحلية تقريبًا: {total} {currency}."
        ),
        "plan_rate_line": (
            "سعر الصرف: 1 {currency} = {rate} جنيه مصري — المصدر: {source}، {date}{approximate}."
        ),
        "plan_source_frankfurter": "Frankfurter",
        "plan_source_configured_fallback": "سعر احتياطي مُعدّ",
        "plan_source_provided": "سعر مُقدّر",
        "plan_source_identity": "نفس العملة",
        "plan_approximate_suffix": " (تقريبي)",
        "plan_price_basis": (
            "الأسعار للفرد الواحد (عدد المسافرين: {travelers})."
        ),
        "plan_per_person_total": (
            "إجمالي الفرد: {total} {currency} (≈ {egp} جنيه مصري)."
        ),
        "plan_group_total": (
            "إجمالي المجموعة لعدد {travelers} مسافر/مسافرين: "
            "{total} {currency} (≈ {egp} جنيه مصري)."
        ),
        "plan_budget_within": (
            "ميزانيتك {limit} {currency} (≈ {limit_egp} جنيه مصري)؛ "
            "إجمالي المجموعة أقل منها بـ {remaining} {currency}."
        ),
        "plan_budget_over": (
            "ميزانيتك {limit} {currency} (≈ {limit_egp} جنيه مصري)؛ "
            "إجمالي المجموعة المعروف يتجاوزها بـ {gap} {currency}."
        ),
        "plan_budget_none": (
            "لم تُحدد ميزانية، لذلك تعرض الخطة الإجماليات فقط."
        ),
        "plan_exclusions": (
            "غير مشمول: الإقامة والطعام والانتقال بين المدن والأنشطة "
            "ذات الأسعار غير المعروفة."
        ),
        "plan_visit_both": "{place} ({cost} {currency} ≈ {egp} جنيه مصري)",
        "plan_day_both": (
            "اليوم {day} ({date}): {visits}. إجمالي اليوم: "
            "{total} {currency} (≈ {egp} جنيه مصري)."
        ),
        "plan_day_partial_both": (
            "اليوم {day} ({date}): {visits}. الإجمالي المعروف لليوم: "
            "{total} {currency} (≈ {egp} جنيه مصري) (جزئي؛ بعض التكاليف غير معروفة)."
        ),
        "plan_omitted_cities": (
            "رحلة {days} أيام لا تكفي لتغطية كل المدن المطلوبة؛ هذه الخطة لا "
            "تشمل {cities}. أضف أيامًا أكثر لتشملها."
        ),
        "plan_city_no_places": (
            "لا توجد أماكن محفوظة لمدينة {city}، لذلك لم تُضف إلى الخطة."
        ),
        "plan_multi_base": (
            "هذه الرحلة تغيّر مدينة الإقامة: {cities}. كل جزء يبدأ من فندق في "
            "تلك المدينة، وليس فندقًا واحدًا للرحلة كلها."
        ),
        "plan_multi_base_leg": (
            "الانتقال من {origin} إلى {destination} يستغرق نحو {minutes} دقيقة، "
            "ومحسوب ضمن أول يوم هناك."
        ),
        "plan_transfer_name": "انتقال: {origin} ← {destination}",
        "plan_transfer_tight": (
            "الانتقال من {origin} إلى {destination} يستغرق نحو {minutes} دقيقة؛ "
            "وقت الزيارة في أول يوم هناك ضيق جدًا."
        ),
        "plan_compressed_trip": (
            "{days} يوم لـ{cities}: الرحلة مضغوطة، لذا تُستبعد بعض المحطات "
            "وقائمة الأماكن المستبعدة توضح السبب."
        ),
        "plan_lunch_break": "استراحة غداء",
        "plan_unknown_leg": (
            "{name}: لم يتوفر مسار بري؛ زمن الانتقال غير معروف."
        ),
        "plan_hours_unknown": (
            "{name}: ساعات العمل غير معروفة؛ لم يُفترض أن المكان مغلق."
        ),
        "plan_outside_hours": (
            "{name}: الزيارة المجدولة تقع خارج نافذة العمل المعروفة."
        ),
        "plan_past_window": (
            "{name}: الزيارة ستمتد بعد نافذة الزيارة اليومية."
        ),
        "plan_minimum_duration": (
            "{name}: رُفعت مدة الزيارة إلى الحد الأدنى {minutes} دقيقة لموقع رئيسي."
        ),
        "plan_default_duration": (
            "{name}: لم تُحدد مدة زيارة؛ استُخدم افتراضي محايد قدره 60 دقيقة."
        ),
        "plan_return_unknown": "زمن العودة إلى نقطة البداية غير معروف.",
        "plan_free_day": "لا توجد زيارات مجدولة في هذا اليوم؛ ويُترك اليوم حرًا.",
        "plan_dropped_window": "لم يتسع داخل نافذة الزيارة اليومية",
        "plan_dropped_days": "لم تكن هناك أيام كافية لإدراج هذه المدينة",
        "plan_dropped_generic": "تعذّر جدولته",
        "plan_dropped_places": "{places}: {reason}.",
        "plan_travel_estimate": (
            "تعذّر توجيه الطرق؛ أزمنة الانتقال تقديرات بخط مستقيم وليست أزمنة طريق دقيقة."
        ),
        "plan_warning_line": "ملاحظة: {warning}",
        "plan_more_warnings": "…و{count} ملاحظات أخرى مذكورة في تفاصيل الخطة.",
        "plan_one_more_warning": "…وملاحظة أخرى مذكورة في تفاصيل الخطة.",
        "plan_two_more_warnings": "…وملاحظتان أخريان مذكورتان في تفاصيل الخطة.",
        "plan_shortfall_days": (
            "{cities}: الأيام المطلوبة أقل من الحد الأدنى لزيارة جيدة؛ "
            "أضف {extra} يوم للمعالم الأساسية."
        ),
        "plan_short_overview": (
            "أعددت خطة {days_text} تضم {visits_text}، منها {places_text}. "
            "كل المواعيد والملاحظات والتفاصيل في بطاقة الخطة."
        ),
        "plan_totals_both": (
            "إجمالي الفرد: {per} {currency} (≈ {per_egp} جنيه مصري)؛ "
            "إجمالي المجموعة لعدد {travelers_text}: {group} {currency} "
            "(≈ {group_egp} جنيه مصري)."
        ),
        "plan_totals_same": (
            "إجمالي الفرد: {per} {currency}؛ إجمالي المجموعة لعدد "
            "{travelers_text}: {group} {currency}."
        ),
        "plan_totals_unknown": (
            "أسعار تذاكر المواقع المجدولة غير مؤكدة بعد، لذلك لا يظهر إجمالي."
        ),
        "plan_budget_within_same": (
            "ميزانيتك {limit} {currency}؛ إجمالي المجموعة أقل منها بـ "
            "{remaining} {currency}."
        ),
        "plan_budget_over_same": (
            "ميزانيتك {limit} {currency}؛ إجمالي المجموعة المعروف يتجاوزها بـ "
            "{gap} {currency}."
        ),
        "rag_failed": "تعذّرت الإجابة عن سؤال السفر هذا الآن. يرجى المحاولة مرة أخرى بعد قليل.",
        "rag_empty": (
            "قاعدة المعرفة السياحية غير مُجهّزة بعد، لذا لا يمكنني الإجابة "
            "من مصادر موثوقة. يرجى المحاولة لاحقًا."
        ),
        "rag_extract_intro": "إليك ما ورد في دليل السفر الموثوق عن سؤالك:",
        "rag_extract_outro": (
            "هذه مقتطفات من الدليل. اسأل عن مكان معين لو تحب تفاصيل أكثر."
        ),
        "rag_topic_missing": (
            "الدليل الموثوق لا يغطي {topic} بعد، لذا لن أخمّن. "
            "جرّب سؤالك عن مكان محدد أو عن أسعاره ومواعيد زيارته."
        ),
        "rag_not_covered": (
            "دليل السفر الموثوق لا يغطي ذلك بعد، لذا لن أخمّن. "
            "اسأل عن مكان في مصر أو عن أسعاره ومواعيد زيارته."
        ),
        "rag_price_unknown": (
            "لا يتوفر سعر تذكرة مؤكد لهذا المكان في قاعدة المعرفة."
        ),
        "rag_grounding_removed": (
            "بعض التفاصيل لم يكن ممكنًا التحقق منها من المصادر المسترجعة، "
            "وقد تم حذفها."
        ),
        "revision_updated": "حدّثتُ خطتك.",
        "revision_changed": "تم تغيير {field} إلى {value}.",
        "revision_removed": "تم حذف {name}.",
        "revision_added": "تمت إضافة {name}.",
        "revision_rescope_all": "إضافة كل الأماكن المتاحة في المدن المطلوبة.",
        "revision_already_in_plan": "{name} موجود بالفعل في خطتك.",
        "revision_what_change": "ما الذي تودّ تغييره في خطتك؟",
        "plan_scope_question": (
            "هل أضيف {cities} إلى خطتك الحالية أم أبدأ خطة جديدة لهذه المدن؟"
        ),
        "overview_intro": "من قاعدة بياناتنا ({count} إجمالًا):",
        "overview_places_heading": "الأماكن في {city}:",
        "overview_activities_heading": "أنشطة في {city}:",
        "overview_no_data": "لا توجد أماكن أو أنشطة محفوظة لـ {city} بعد.",
        "overview_must_see": "أساسي",
        "revision_which_remove": "أي مكان تريد أن أحذفه: {options}؟",
        "revision_place_not_found": "لم أجد '{name}' في خطتك الحالية. أي مكان تريد أن أحذفه؟",
        "revision_exact_date": "ما تاريخ البدء الدقيق (YYYY-MM-DD) الذي تريد نقل رحلتك إليه؟",
        "revision_failed": "تعذّر تطبيق هذا التغيير. {reason}\n\nلم يتم تغيير خطتك الحالية.",
        "revision_error": "حدث خطأ أثناء تحديث الخطة.",
        "choice_which": "أيّها تقصد: {options}؟",
        "field.destination": "الوجهة",
        "field.interests": "الاهتمامات",
        "field.must_visit_places": "الأماكن المطلوب زيارتها",
        "field.budget_amount": "الميزانية",
        "field.budget_currency": "عملة الميزانية",
        "field.traveler_count": "عدد المسافرين",
        "field.children_count": "عدد الأطفال",
        "field.nationality": "الجنسية",
        "field.start_date": "تاريخ البدء",
        "field.duration_days": "مدة الرحلة (بالأيام)",
        "field.starting_point": "نقطة البداية",
        "interest.history": "التاريخ",
        "interest.museums": "المتاحف",
        "interest.archaeology": "الآثار",
        "interest.photography": "التصوير",
        "interest.culture": "الثقافة",
        "interest.religion": "الدين",
        "interest.architecture": "العمارة",
        "interest.nature": "الطبيعة",
        "interest.food": "الطعام",
        "interest.shopping": "التسوق",
        "interest.beaches": "الشواطئ",
        "interest.hiking": "المشي الجبلي",
        "interest.recreational": "الترفيه",
        "interest.relaxation": "الاسترخاء",
        "none": "لا شيء",
        "plan_ready": "خطة رحلتك جاهزة.",
        "assistant_unavailable": "تعذّر على مساعد الرحلات معالجة هذه الرسالة.",
        "fallback_unavailable": "المساعد غير متاح مؤقتًا. يرجى المحاولة مرة أخرى بعد قليل.",
        "fallback_greeting": (
            "أهلاً! أنا رحّالة، مساعدك للسفر في مصر. أقدر أجهّز لك خطة رحلة "
            "أو أجاوبك عن المعالم والأسعار والمواعيد. تحب نبدأ بإيه؟"
        ),
        "fallback_thanks": "العفو! قول لي لو تحب تعدّل الخطة أو تسأل عن مكان تاني.",
        "fallback_goodbye": "مع السلامة! أنا هنا وقت ما تحب تخطط لرحلتك الجاية.",
        "fallback_help": (
            "أقدر أساعدك في تخطيط رحلة داخل مصر أو الإجابة عن أسئلة المعالم "
            "والأسعار والمواعيد. جرّب مثلاً: «عاوز خطة 3 أيام في القاهرة»."
        ),
    },
}


def t(lang: Any, key: str, **values: Any) -> str:
    """Translate a fixed message, falling back to English for missing keys."""
    lang = normalize_language(lang)
    template = MESSAGES[lang].get(key)
    if template is None:
        template = MESSAGES[DEFAULT_LANGUAGE][key]
    return template.format(**values) if values else template


# Arabic count agreement. "1 عناصر" and "2 عناصر" were wrong in live replies.
_AR_COUNT_FORMS = {
    "day": ("يوم واحد", "يومين", "{n} أيام", "{n} يومًا"),
    "visit": ("زيارة واحدة", "زيارتين", "{n} زيارات", "{n} زيارة"),
    "item": ("عنصر واحد", "عنصرين", "{n} عناصر", "{n} عنصرًا"),
    "traveler": ("مسافر واحد", "مسافرين", "{n} مسافرين", "{n} مسافرًا"),
    "place": ("مكان واحد", "مكانين", "{n} أماكن", "{n} مكانًا"),
}
_EN_COUNT_FORMS = {
    "day": ("1 day", "{n} days"),
    "visit": ("1 visit", "{n} visits"),
    "item": ("1 item", "{n} items"),
    "traveler": ("1 traveler", "{n} travelers"),
    "place": ("1 place", "{n} places"),
}


def count_text(lang: Any, unit: str, number: Any) -> str:
    """Counted noun with the correct Arabic dual/plural agreement."""
    try:
        value = int(number)
    except (TypeError, ValueError):
        value = 0
    if normalize_language(lang) == "ar":
        one, two, few, many = _AR_COUNT_FORMS[unit]
        if value == 1:
            return one
        if value == 2:
            return two
        if 3 <= value <= 10:
            return few.format(n=value)
        return many.format(n=value)
    one, many = _EN_COUNT_FORMS[unit]
    return one if value == 1 else many.format(n=value)


def join_choices(lang: Any, items: list[str]) -> str:
    """'A', 'B', or 'C' (English) / 'A'، 'B'، أو 'C' (Arabic)."""
    quoted = [f"'{item}'" for item in items]
    if len(quoted) <= 1:
        return "".join(quoted)
    return t(lang, "list_sep").join(quoted[:-1]) + t(lang, "list_last_sep") + quoted[-1]


# Internal warnings are written in English because they are also stored as data
# and shown to English users. For Arabic replies the known formats are mapped to
# Arabic so the generated plan does not mix languages. Unknown warnings are left
# untouched rather than guessed at.
_NATIONALITY_AR = {
    "egyptian": "مصري",
    "saudi": "سعودي",
    "foreigner": "أجنبي",
    "resident": "مقيم",
    "arab": "عربي",
    "gcc": "خليجي",
    "sudanese": "سوداني",
    "libyan": "ليبي",
    "jordanian": "أردني",
}

_TICKET_COMPONENT_AR = {
    "adult ticket": "تذكرة البالغ",
    "child ticket": "تذكرة الطفل",
}


def _nationality_ar(value: str) -> str:
    key = str(value or "").strip().casefold()
    return _NATIONALITY_AR.get(key, key)


def _component_ar(value: str) -> str:
    return _TICKET_COMPONENT_AR.get(str(value or "").strip().casefold(), value)


_WARNING_TRANSLATIONS: tuple[tuple[re.Pattern[str], str], ...] = (
    (
        re.compile(
            r"^(?P<name>.+?): (?P<component>adult ticket|child ticket) "
            r"has no amount; it was not priced\.$"
        ),
        "{name}: لا يتوفر مبلغ لـ{component}؛ لذلك لم يتم تسعيره.",
    ),
    (
        re.compile(
            r"^(?P<name>.+?): (?P<component>adult ticket|child ticket) "
            r"has no currency; it was not priced\.$"
        ),
        "{name}: لا توجد عملة محددة لـ{component}؛ لذلك لم يتم تسعيره.",
    ),
    (
        re.compile(
            r"^(?P<name>.+?): could not convert (?P<source>[A-Z]{3}) to "
            r"(?P<target>[A-Z]{3}) \((?P<error>.+)\); the cost stays unknown\.$"
        ),
        "{name}: تعذّر تحويل {source} إلى {target} ({error})؛ وتبقى التكلفة غير معروفة.",
    ),
    (
        re.compile(
            r"^(?P<name>.+?): only foreign-visitor prices are available, so the "
            r"Egyptian adult price is unknown\.$"
        ),
        "{name}: الأسعار المتاحة للزوار الأجانب فقط، لذلك سعر البالغ المصري غير معروف.",
    ),
    (
        re.compile(
            r"^(?P<name>.+?): no (?P<nationality>[a-z]+) adult price is available\.$"
        ),
        "{name}: لا يتوفر سعر تذكرة البالغ {nationality}.",
    ),
    (
        re.compile(
            r"^(?P<name>.+?): no (?P<nationality>[a-z]+) child price is "
            r"available; no child cost was invented\.$"
        ),
        "{name}: لا يتوفر سعر تذكرة الطفل {nationality}؛ ولم يتم اختراع تكلفة للطفل.",
    ),
    (
        re.compile(
            r"^(?P<count>\d+) place\(s\) have no known ticket price; "
            r"the trip total is partial\.$"
        ),
        "{count} من الأماكن لا يتوفر لها سعر تذكرة معروف؛ لذلك إجمالي الرحلة جزئي.",
    ),
    (
        re.compile(
            r"^Places without a known ticket price are included in the itinerary "
            r"but not in the total; their cost may be additional: (?P<names>.+)\.$"
        ),
        "أماكن لا يتوفر لها سعر تذكرة معروف مُدرجة في البرنامج لكنها غير محسوبة في "
        "الإجمالي؛ وقد تضيف تكلفة: {names}.",
    ),
    (
        re.compile(
            r"^(?P<name>.+?): no road route was available; travel time is unknown\.$"
        ),
        "{name}: لا يتوفر مسار طرق؛ زمن الانتقال غير معروف.",
    ),
    (
        re.compile(
            r"^(?P<name>.+?): opening hours are unknown; the visit was not "
            r"assumed to be closed\.$"
        ),
        "{name}: ساعات العمل غير معروفة؛ ولم يُفترض أن المكان مغلق.",
    ),
    (
        re.compile(
            r"^(?P<name>.+?): the scheduled visit falls outside the known "
            r"opening window\.$"
        ),
        "{name}: الزيارة المجدولة تقع خارج نطاق ساعات العمل المعروفة.",
    ),
    (
        re.compile(r"^(?P<name>.+?): the visit extends past midnight\.$"),
        "{name}: الزيارة تمتد بعد منتصف الليل.",
    ),
    (
        re.compile(
            r"^Visit duration is (?P<minutes>\d+) minutes, below the previous "
            r"90-minute assumption; the dataset value was kept\.$"
        ),
        "مدة الزيارة {minutes} دقيقة، أقل من افتراض 90 دقيقة السابق؛ "
        "وتم الاحتفاظ بقيمة البيانات.",
    ),
    (
        re.compile(
            r"^No visit duration was provided; a neutral 60-minute default was used\.$"
        ),
        "لم تُحدد مدة زيارة؛ واستُخدم افتراضي محايد قدره 60 دقيقة.",
    ),
    (
        re.compile(r"^Return travel time to the starting point is unknown\.$"),
        "زمن العودة إلى نقطة البداية غير معروف.",
    ),
    (
        re.compile(r"^No visits are scheduled on this day; the day is left free\.$"),
        "لا توجد زيارات مجدولة في هذا اليوم؛ ويُترك اليوم حرًا.",
    ),
    (
        re.compile(
            r"^Road routing was unavailable; travel times are straight-line "
            r"estimates, not exact road durations\.$"
        ),
        "توجيه الطرق غير متاح؛ أزمنة الانتقال تقديرات بخط مستقيم وليست أزمنة طرق دقيقة.",
    ),
    (
        re.compile(
            r"^Ticket prices use the foreign-visitor rate because no "
            r"nationality was provided\.$"
        ),
        "أسعار التذاكر محسوبة بسعر الزائر الأجنبي لأن الجنسية لم تُذكر.",
    ),
    (
        re.compile(
            r"^No budget was provided, so this plan shows the estimated total "
            r"instead of a budget limit\.$"
        ),
        "لم تُذكر ميزانية، لذلك تعرض الخطة الإجمالي التقديري بدلًا من حدّ للميزانية.",
    ),
    (
        re.compile(
            r"^No start date was provided, so the trip starts tomorrow "
            r"\((?P<date>\d{4}-\d{2}-\d{2})\)\.$"
        ),
        "لم يُذكر تاريخ بدء، لذلك تبدأ الرحلة غدًا ({date}).",
    ),
)


def localize_city(lang: Any, city: Any) -> str:
    """Arabic display name for a stored canonical city, when one is known."""
    value = str(city or "").strip()
    if not value:
        return ""
    if normalize_language(lang) != "ar":
        return value
    from agent.tools.city_registry import localize_city_name

    return localize_city_name(value, lang)


def localize_warning(
    lang: Any,
    warning: Any,
    name_map: dict[str, str] | None = None,
) -> str:
    """Arabic text for a known internal warning, or the original warning.

    ``name_map`` maps canonical English place names to their Arabic names; it is
    applied first so a localized warning does not keep an English place name.
    """
    text = str(warning or "").strip()
    if not text or normalize_language(lang) != "ar":
        return text
    for english, arabic in (name_map or {}).items():
        if english and arabic and english in text:
            text = text.replace(english, arabic)
    for pattern, template in _WARNING_TRANSLATIONS:
        match = pattern.match(text)
        if match is None:
            continue
        values = match.groupdict()
        if "component" in values:
            values["component"] = _component_ar(values["component"])
        if "nationality" in values:
            values["nationality"] = _nationality_ar(values["nationality"])
        return template.format(**values)
    return text


__all__ = [
    "DEFAULT_LANGUAGE",
    "MESSAGES",
    "detect_language",
    "join_choices",
    "llm_language_instruction",
    "localize_city",
    "localize_warning",
    "normalize_language",
    "resolve_language",
    "state_language",
    "t",
]
