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
    "en": "Write the reply in English.",
    "ar": (
        "Write the reply in Modern Standard Arabic. Keep names, place names, "
        "dates, numbers, costs, currency codes, and IDs exactly as they appear "
        "in the supplied data; do not translate, transliterate, or change them."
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
        "plan_no_visits": "No scheduled visits",
        "plan_day": "Day {day} ({date}): {visits}. Total for the day: {total} {currency}.",
        "plan_trip_total": "Estimated total for the trip: {total} {currency}.",
        # RAG
        "rag_failed": "I couldn't answer that travel question right now. Please try again in a moment.",
        # Revision
        "revision_updated": "I updated your plan.",
        "revision_changed": "Changed {field} to {value}.",
        "revision_removed": "Removed {name}.",
        "revision_added": "Added {name}.",
        "revision_already_in_plan": "{name} is already in your plan.",
        "revision_what_change": "What would you like to change in your plan?",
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
        "none": "none",
        # API fallbacks
        "plan_ready": "Your trip plan is ready.",
        "assistant_unavailable": "The trip assistant could not process this message.",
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
        "plan_no_visits": "لا توجد زيارات مجدولة",
        "plan_day": "اليوم {day} ({date}): {visits}. إجمالي اليوم: {total} {currency}.",
        "plan_trip_total": "الإجمالي التقديري للرحلة: {total} {currency}.",
        "rag_failed": "تعذّرت الإجابة عن سؤال السفر هذا الآن. يرجى المحاولة مرة أخرى بعد قليل.",
        "revision_updated": "حدّثتُ خطتك.",
        "revision_changed": "تم تغيير {field} إلى {value}.",
        "revision_removed": "تم حذف {name}.",
        "revision_added": "تمت إضافة {name}.",
        "revision_already_in_plan": "{name} موجود بالفعل في خطتك.",
        "revision_what_change": "ما الذي تودّ تغييره في خطتك؟",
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
        "none": "لا شيء",
        "plan_ready": "خطة رحلتك جاهزة.",
        "assistant_unavailable": "تعذّر على مساعد الرحلات معالجة هذه الرسالة.",
    },
}


def t(lang: Any, key: str, **values: Any) -> str:
    """Translate a fixed message, falling back to English for missing keys."""
    lang = normalize_language(lang)
    template = MESSAGES[lang].get(key)
    if template is None:
        template = MESSAGES[DEFAULT_LANGUAGE][key]
    return template.format(**values) if values else template


def join_choices(lang: Any, items: list[str]) -> str:
    """'A', 'B', or 'C' (English) / 'A'، 'B'، أو 'C' (Arabic)."""
    quoted = [f"'{item}'" for item in items]
    if len(quoted) <= 1:
        return "".join(quoted)
    return t(lang, "list_sep").join(quoted[:-1]) + t(lang, "list_last_sep") + quoted[-1]


__all__ = [
    "DEFAULT_LANGUAGE",
    "MESSAGES",
    "detect_language",
    "join_choices",
    "llm_language_instruction",
    "normalize_language",
    "resolve_language",
    "state_language",
    "t",
]
