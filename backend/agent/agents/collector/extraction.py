"""Deterministic trip-detail extraction.

The orchestrator LLM normally fills `trip_updates`, but it is not always
available (quota, network, malformed JSON). Without a deterministic backup the
collector keeps asking the same questions forever and planning stalls. This
module only extracts values that are explicitly written in the message; it
never guesses a date, price, or preference.
"""

from __future__ import annotations

import re
from datetime import date, timedelta
from typing import Any

from agent.tools.city_registry import (
    asks_for_everything,
    country_for_text,
    find_city_names,
    is_country_name,
    resolve_city,
)


# A country-level request ("all of Egypt", "مصر كلها") is a real destination.
# It is not a city, so it must never be resolved through the city registry.
_COUNTRY_DESTINATION = "Egypt"

# Explicit language for changing the city slot. A bare city mention merges;
# only these words replace or remove an existing city.
_DESTINATION_REMOVE_SIGNALS = (
    "شيل", "احذف", "أحذف", "حذف", "امسح", "ازال", "إزالة", "ازاله",
    "بدون", "مش عاوز", "مش عايز", "مش محتاج",
    "remove", "delete", "drop", "exclude", "without", "not include",
)
_DESTINATION_REPLACE_SIGNALS = (
    "بدل", "بدلا", "بدلاً", "استبدل", "غير", "عوض", "عوضا",
    "replace", "instead of", "rather than", "only", "فقط",
    # "The plan should include *all* places of X and Y" re-scopes the trip to
    # those cities rather than adding two more to an existing list. Both the
    # hamza ("أماكن") and plain-alif ("اماكن") spellings count.
    "كل اماكن", "كل أماكن", "كل الأماكن", "كل الاماكن", "كل المعالم", "كل معالم",
    "all places", "all attractions", "everything",
)

_MONTHS = {
    "january": 1, "jan": 1,
    "february": 2, "feb": 2,
    "march": 3, "mar": 3,
    "april": 4, "apr": 4,
    "may": 5,
    "june": 6, "jun": 6,
    "july": 7, "jul": 7,
    "august": 8, "aug": 8,
    "september": 9, "sep": 9, "sept": 9,
    "october": 10, "oct": 10,
    "november": 11, "nov": 11,
    "december": 12, "dec": 12,
    # Arabic month names, including the common spelling variants.
    "يناير": 1, "فبراير": 2, "مارس": 3,
    "أبريل": 4, "ابريل": 4, "إبريل": 4,
    "مايو": 5, "يونيو": 6, "يونيه": 6,
    "يوليو": 7, "يوليه": 7,
    "أغسطس": 8, "اغسطس": 8,
    "سبتمبر": 9, "أكتوبر": 10, "اكتوبر": 10,
    "نوفمبر": 11, "ديسمبر": 12,
}

_MONTH_PATTERN = "|".join(
    re.escape(month) for month in sorted(_MONTHS, key=len, reverse=True)
)

# "today", "tomorrow", and "the day after tomorrow" are the only relative
# dates that are unambiguous. Longer phrases such as "next week" are a range,
# not a day, so they are intentionally not turned into an invented date.
_RELATIVE_DATES = (
    (re.compile(r"(?<!\w)(?:day\s+after\s+tomorrow|بعد\s+بكرة|بعد\s+بكرا|بعد\s+غد)(?!\w)"), 2),
    (re.compile(r"(?<!\w)(?:tomorrow|غدا|غدًا|بكرا|بكرة)(?!\w)"), 1),
    (re.compile(r"(?<!\w)(?:today|اليوم)(?!\w)"), 0),
)

_INTEREST_ALIASES = {
    "history": ("history", "historical", "historic", "تاريخ", "تاريخي", "تاريخية"),
    "museums": ("museum", "museums", "متاحف", "متحف", "المتحف"),
    "archaeology": (
        "archaeology", "archaeological", "archaeolog", "آثار", "اثار",
        "أثرية", "اثريه", "أثريه", "الاثريه", "الأثرية",
    ),
    "photography": ("photography", "photo", "photos", "تصوير", "فوتوغرافيا"),
    "culture": ("culture", "cultural", "ثقافة", "ثقافي"),
    "religion": (
        "religion", "religious", "mosque", "mosques", "church", "churches",
        "دين", "دينيه", "دينية", "ديانه", "الديانه", "الديانة", "مسجد", "كنيسة",
    ),
    "architecture": ("architecture", "architectural", "عمارة", "معماري"),
    "nature": ("nature", "natural", "طبيعة", "طبيعي"),
    "food": ("food", "cuisine", "eat", "طعام", "أكل", "اكل"),
    "shopping": ("shopping", "market", "bazaar", "تسوق", "سوق"),
}

_NO_PREFERENCE = (
    "no preference", "no preferences", "anything", "any", "whatever",
    "لا يهم", "لا يهمني", "أي حاجة", "اي حاجه", "أي شيء", "اي شيء",
)

# A generic sightseeing answer ("أماكن سياحية", "tourist attractions") is a
# real answer to "what are you interested in?", not a stored category. Treating
# it as no specific preference lets the planner fall back to the city's
# sightseeing set instead of re-asking the same question.
_GENERIC_SIGHTSEEING = (
    "tourist attraction", "tourist attractions", "sightseeing",
    "attraction", "attractions", "places to visit", "things to do",
    "anywhere", "any place",
    "أماكن سياحية", "اماكن سياحيه", "أماكن سياحيه", "اماكن سياحية",
    "الأماكن السياحية", "الاماكن السياحيه", "معالم سياحية", "معالم سياحيه",
    "المعالم السياحية", "المعالم السياحيه", "المعالم السياحيه",
    "كل المعالم", "كل معالم مصر", "معالم مصر",
    "كل اماكن", "كل الأماكن", "كل الاماكن",
    "all places", "all attractions", "everything", "every place",
    "كل حاجة", "كل حاجه", "كل حاجه في مصر", "كل حاجة في مصر",
    "أي مكان", "اي مكان",
)

# "المعالم" / "سياحة" without a narrower qualifier mean "ordinary
# sightseeing", not the archaeology category. "المعالم الأثرية" still means
# archaeology because "أثرية" is an explicit qualifier.
_ARCHAEOLOGY_QUALIFIER = re.compile(r"اثر|أثر")
_GENERIC_BARE = re.compile(
    r"(?<![\u0621-\u063A\u0641-\u064A])(?:المعالم|معالم|سياحة|سياحه|سياحي|سياحية|سياحيه)"
    r"(?![\u0621-\u063A\u0641-\u064A])"
)

_WORD_NUMBERS = {
    "one": 1, "two": 2, "three": 3, "four": 4, "five": 5,
    "six": 6, "seven": 7, "eight": 8, "nine": 9, "ten": 10,
    "واحد": 1, "اثنين": 2, "اتنين": 2, "ثلاثة": 3, "تلاتة": 3,
    "أربعة": 4, "اربعة": 4, "خمسة": 5, "ستة": 6, "سبعة": 7,
    "ثمانية": 8, "تمانية": 8, "تسعة": 9, "عشرة": 10,
}

_CURRENCY_ALIASES = {
    "egp": "EGP", "جنيه": "EGP", "ج.م": "EGP", "جنية": "EGP",
    "usd": "USD", "$": "USD", "dollar": "USD", "dollars": "USD",
    "eur": "EUR", "€": "EUR", "euro": "EUR", "euros": "EUR",
    "gbp": "GBP", "£": "GBP", "pound": "GBP", "pounds": "GBP",
    "sar": "SAR", "ريال": "SAR", "ريال سعودي": "SAR", "ر.س": "SAR",
    "aed": "AED", "درهم": "AED", "درهم إماراتي": "AED",
}

_ARABIC_MARKS = re.compile(r"[\u0610-\u061A\u064B-\u065F\u0670\u06D6-\u06ED\u0640]")
_NUMBER = r"(\d{1,3}(?:[,\s]\d{3})+|\d+)"
# Arabic-Indic and Eastern Arabic-Indic digits are ordinary digits to a user.
# Normalising them here means every parser below (dates, duration, travellers,
# budget) sees the same "3" whether it was typed as ٣ or ۳ or 3.
_DIGITS = str.maketrans(
    "٠١٢٣٤٥٦٧٨٩۰۱۲۳۴۵۶۷۸۹",
    "01234567890123456789",
)


def normalize_digits(text: Any) -> str:
    return str(text or "").translate(_DIGITS)


# Franco-Arabic (Arabizi) is common in Egyptian chat: Latin letters and digits
# stand in for Arabic letters ("3ayez ar7al lemodet 3 yom e7na 4"). The model
# normally understands it, but during an outage the deterministic extractor
# must too, otherwise the plan stalls waiting for details the user already gave.
# Only whole tokens are rewritten, so English words are untouched.
_FRANCO_WORDS = {
    "3ayez": "عايز", "3ayz": "عايز", "3ayza": "عايزة", "3awez": "عاوز",
    "3awz": "عاوز", "3awza": "عاوزة", "3aweza": "عاوزة",
    "ar7al": "أروح", "aro7": "أروح", "aruh": "أروح", "ro7": "روح",
    "lemodet": "لمدة", "lmodet": "لمدة", "lemodt": "لمدة", "modet": "لمدة",
    "yom": "يوم", "yoom": "يوم", "youm": "يوم", "ayam": "أيام", "yam": "أيام",
    "e7na": "احنا", "ehna": "احنا", "7na": "احنا",
    "mizaneya": "ميزانية", "mizania": "ميزانية",
    "rehla": "رحلة", "re7la": "رحلة", "rihla": "رحلة",
    "tabda": "تبدأ", "tebda": "تبدأ", "tabda2": "تبدأ",
    "wa": "و", "fi": "في", "fe": "في",
}
_FRANCO_PATTERN = re.compile(
    r"(?<!\w)(?:" + "|".join(
        re.escape(word) for word in sorted(_FRANCO_WORDS, key=len, reverse=True)
    ) + r")(?!\w)",
    re.IGNORECASE,
)


def normalize_franco(text: Any) -> str:
    """Rewrite common Franco-Arabic words as the Arabic the parsers expect."""
    value = str(text or "")
    if not re.search(r"[a-z0-9]", value, re.IGNORECASE):
        return value
    return _FRANCO_PATTERN.sub(
        lambda match: _FRANCO_WORDS[match.group(0).casefold()], value
    )


def _fold(text: str) -> str:
    """A comparison form: Franco words, digits, marks, case, and space normalized."""
    folded = normalize_digits(normalize_franco(text))
    return " ".join(_ARABIC_MARKS.sub("", folded).casefold().split())


# Arabic words can carry a conjunction/article prefix ("والمتحف", "بالمتحف",
# "للمتحف"). Matching the alias as a plain substring made "اديني" (give me)
# contain "دين" (religion), so a request for a timeline was tagged as a
# religious-interest trip. Allow only real prefixes and require a word boundary.
_ARABIC_ALIAS_PREFIX = r"(?:[وفبكل]{0,3})?(?:ال|لل)?"


def _alias_search(alias: str, folded: str):
    """Return the regex match for an alias, or None.

    A match must be a whole word. Arabic words can carry conjunction/article
    prefixes ("والمتحف", "بالمتحف", "للمتحف"), so Arabic aliases allow those
    prefixes but require a real word boundary; this keeps "اديني" (give me)
    from containing "دين" (religion).
    """
    if re.search(r"[\u0600-\u06FF]", alias):
        return re.search(
            rf"(?<![\u0621-\u063A\u0641-\u064A]){_ARABIC_ALIAS_PREFIX}"
            rf"{re.escape(alias)}(?![\u0621-\u063A\u0641-\u064A])",
            folded,
        )
    return re.search(
        rf"(?<!\w){re.escape(alias)}(?!\w)",
        folded,
    )


def _alias_present(alias: str, folded: str) -> bool:
    """Match an alias as a word, allowing Arabic conjunction/article prefixes."""
    return _alias_search(alias, folded) is not None


def _canonical_city(value: str) -> str | None:
    record = resolve_city(value)
    return record.name if record is not None else None


def _find_all_cities(text: str) -> list[str]:
    """Every city named in the text, in the order the user wrote them.

    Resolution goes through the DB-backed registry, so a city that exists only
    in the places table is found without editing an alias table here.
    """
    return find_city_names(text)


def primary_city(destination: Any) -> str | None:
    """The first city of a destination such as ``"Luxor, Aswan"``."""
    if not isinstance(destination, str):
        return None
    first = destination.split(",")[0].strip()
    return first or None


def is_country_destination(destination: Any) -> bool:
    """True when the destination is the whole country, not one city."""
    if not isinstance(destination, str):
        return False
    return is_country_name(destination)


def _parse_country_scope(text: str) -> bool:
    """True when the message asks for the whole country.

    A bare country name is enough ("a week in Egypt", "خطة في مصر"). District
    names such as "مصر القديمة" (Old Cairo) are excluded by the registry data,
    so they still mean Cairo.
    """
    return country_for_text(text) is not None



def _resolve_year(day: int, month: int, year_text: str | None) -> str | None:
    """Use the stated year, or the next occurrence of a day/month."""
    try:
        if year_text:
            return date(int(year_text), month, day).isoformat()
        today = date.today()
        candidate = date(today.year, month, day)
        if candidate < today:
            candidate = date(today.year + 1, month, day)
        return candidate.isoformat()
    except ValueError:
        return None


def _parse_date(text: str) -> str | None:
    # ISO date first: it is unambiguous.
    for match in re.finditer(r"\b(\d{4})-(\d{2})-(\d{2})\b", text):
        try:
            return date(int(match.group(1)), int(match.group(2)), int(match.group(3))).isoformat()
        except ValueError:
            continue

    folded = _fold(text)

    # Unambiguous relative days: "tomorrow", "بكرة", "بعد بكرة".
    for pattern, offset in _RELATIVE_DATES:
        if pattern.search(folded):
            return (date.today() + timedelta(days=offset)).isoformat()

    # "12 December 2026", "12th of December 2026", "December 12, 2026",
    # "12 ديسمبر", "ديسمبر 12". The year is optional; without one the next
    # occurrence of that day/month is used.
    patterns = (
        rf"(?<!\w)(\d{{1,2}})(?:st|nd|rd|th)?\s+(?:of\s+)?({_MONTH_PATTERN})(?:[،,])?(?:\s+(\d{{4}}))?(?!\w)",
        rf"(?<!\w)({_MONTH_PATTERN})\s+(\d{{1,2}})(?:st|nd|rd|th)?(?:[،,])?\s*(\d{{4}})?(?!\w)",
    )
    for index, pattern in enumerate(patterns):
        match = re.search(pattern, folded)
        if not match:
            continue
        if index == 0:
            day_text, month_text, year_text = match.groups()
        else:
            month_text, day_text, year_text = match.groups()
        month = _MONTHS.get(month_text)
        if month is None:
            continue
        resolved = _resolve_year(int(day_text), month, year_text)
        if resolved:
            return resolved

    # "12/12/2026" is accepted only when the day is unambiguous (> 12) or the
    # year comes last and the first part cannot be a month.
    match = re.search(r"\b(\d{1,2})/(\d{1,2})/(\d{4})\b", folded)
    if match:
        first, second, year = (int(part) for part in match.groups())
        day, month = (first, second) if first > 12 else (second, first)
        if month > 12:
            day, month = second, first
        try:
            return date(year, month, day).isoformat()
        except ValueError:
            return None
    return None


def _parse_date_range(text: str) -> tuple[str | None, int | None]:
    """A trip expressed as a date range ("15-18 December", "2026-12-15 to 18").

    The requirement may be given as a number of days *or* as dates. A range
    yields both the start date and the inclusive day count.
    """
    folded = _fold(text)

    range_sep = r"(?:-|–|—|to|until|till|through|إلى|الى|حتى)"
    iso = re.search(
        rf"(?<!\w)(\d{{4}}-\d{{2}}-\d{{2}})\s*{range_sep}\s*(\d{{4}}-\d{{2}}-\d{{2}})(?!\w)",
        folded,
    )
    if iso:
        try:
            start = date.fromisoformat(iso.group(1))
            end = date.fromisoformat(iso.group(2))
        except ValueError:
            pass
        else:
            if end >= start:
                return start.isoformat(), (end - start).days + 1

    day_first = re.search(
        rf"(?<!\w)(\d{{1,2}})\s*{range_sep}\s*(\d{{1,2}})\s+({_MONTH_PATTERN})"
        rf"(?:[،,])?(?:\s+(\d{{4}}))?(?!\w)",
        folded,
    )
    if day_first:
        day_start, day_end, month_text, year_text = day_first.groups()
        month = _MONTHS.get(month_text)
        if month is not None:
            start_value = _resolve_year(int(day_start), month, year_text)
            end_value = _resolve_year(int(day_end), month, year_text)
            if start_value and end_value:
                start = date.fromisoformat(start_value)
                end = date.fromisoformat(end_value)
                if end >= start:
                    return start_value, (end - start).days + 1

    month_first = re.search(
        rf"(?<!\w)({_MONTH_PATTERN})\s+(\d{{1,2}})\s*{range_sep}\s*(\d{{1,2}})"
        rf"(?:[،,])?(?:\s+(\d{{4}}))?(?!\w)",
        folded,
    )
    if month_first:
        month_text, day_start, day_end, year_text = month_first.groups()
        month = _MONTHS.get(month_text)
        if month is not None:
            start_value = _resolve_year(int(day_start), month, year_text)
            end_value = _resolve_year(int(day_end), month, year_text)
            if start_value and end_value:
                start = date.fromisoformat(start_value)
                end = date.fromisoformat(end_value)
                if end >= start:
                    return start_value, (end - start).days + 1

    return None, None


def _parse_count(pattern: str, text: str) -> int | None:
    match = re.search(pattern, _fold(text))
    if not match:
        return None
    raw = match.group(1).replace(",", "").replace(" ", "")
    try:
        return int(raw)
    except ValueError:
        return None


def _parse_duration(text: str) -> int | None:
    folded = _fold(text)
    # Arabic dual forms carry no digit: "يومين" / "ليلتين" means two.
    for dual in ("يومين", "ليلتين", "ليلةين"):
        if _alias_present(dual, folded):
            return 2
    # Weeks are a normal way to state duration ("أسبوع", "a week").
    if (
        _alias_present("أسبوعين", folded)
        or _alias_present("اسبوعين", folded)
        or re.search(r"(?<!\w)(?:two|2)\s+weeks?(?!\w)", folded)
    ):
        return 14
    if _alias_present("أسبوع", folded) or _alias_present("اسبوع", folded):
        return 7
    if re.search(r"(?<!\w)(?:(?:a|one)\s+)?week(?!\w)", folded):
        return 7
    for word, value in _WORD_NUMBERS.items():
        if re.search(rf"(?<!\w){re.escape(word)}(?!\w)\s*(?:-|\s)?(?:day|days|night|nights|يوم|أيام|ايام|ليلة|ليال|ليالي)", folded):
            return value
    # A number before the unit wins over the bare singular rule below:
    # "3 يوم" (Franco-Arabic "3 days") must be three, not one.
    match = re.search(
        r"(\d+)\s*(?:-|\s)?\s*(?:day|days|night|nights|يوم|أيام|ايام|ليلة|ليال|ليالي)\b",
        folded,
    )
    if match:
        return int(match.group(1))
    # A bare singular unit means one day ("خطة يوم", "لمدة يوم"), except in a
    # weekday ("يوم الجمعة"), which is a date reference, not a duration.
    if re.search(
        r"(?<!\w)(?:يوم|ليلة|ليله)(?!\w)"
        r"(?!\s+(?:الجمعة|الجمعه|السبت|الأحد|الاحد|الاثنين|الثلاثاء|"
        r"الأربعاء|الاربعاء|الخميس|friday|saturday|sunday|monday|tuesday|"
        r"wednesday|thursday))",
        folded,
    ):
        return 1
    # "for 2 days" is covered above; "a 2-day trip" too.
    return None


_COMPANION_UNIT = (
    r"(?:people|persons?|adults?|travellers?|travelers?|friends?|pax|"
    r"أفراد|افراد|أشخاص|اشخاص|بالغين|مسافرين|مسافرون|أصحاب|اصحاب|أصدقاء|اصدقاء|شخص|فرد)"
)
_WITH_COMPANIONS = r"(?:مع|معايا|معي|ومعايا|ومعي|برفقه|برفقة|with)"


def _parse_companions(folded: str) -> int | None:
    """How many other people the message says the traveller is with."""
    dual = re.search(
        rf"(?<!\w){_WITH_COMPANIONS}(?!\w)[^.!?،؛]{{0,10}}?"
        r"(?:شخصين|شخصان|فردين|فردان)(?!\w)",
        folded,
    )
    if dual:
        return 2
    numbered = re.search(
        rf"(?<!\w){_WITH_COMPANIONS}(?!\w)[^.!?،؛]{{0,10}}?(\d+)\s*{_COMPANION_UNIT}",
        folded,
    )
    if numbered:
        return int(numbered.group(1))
    words = "|".join(re.escape(word) for word in _WORD_NUMBERS)
    worded = re.search(
        rf"(?<!\w){_WITH_COMPANIONS}(?!\w)[^.!?،؛]{{0,10}}?({words})\s*{_COMPANION_UNIT}",
        folded,
    )
    if worded:
        return _WORD_NUMBERS[worded.group(1)]
    return None


def _parse_travelers(text: str) -> int | None:
    folded = _fold(text)
    # "أنا مسافر مع شخصين" (I am travelling with two people) names the
    # companions, so the speaker is one more traveller; "لشخصين" (for two
    # people) is the whole party. The budget used to be computed for two
    # travellers on one plan and three on another for the same sentence.
    companions = _parse_companions(folded)
    if companions is not None:
        return companions + 1
    # Arabic dual forms carry no digit: "لشخصين" / "فردين" means two people.
    for dual in ("شخصين", "شخصان", "فردين", "فردان"):
        if _alias_present(dual, folded):
            return 2
    # A singular traveller ("لشخص واحد", "مسافر واحد", "بالغ") means one.
    for word, value in _WORD_NUMBERS.items():
        if re.search(
            rf"(?<!\w){re.escape(word)}\s+(?:adults?|people|persons?|travellers?|travelers?|pax|أفراد|افراد|أشخاص|اشخاص|بالغين|مسافرين|مسافرون|شخص|أشخاص)",
            folded,
        ):
            return value
    count = _parse_count(
        r"(\d+)\s*(?:adults?|people|persons?|travellers?|travelers?|pax|أفراد|افراد|أشخاص|اشخاص|بالغين|مسافرين|مسافرون|شخص)",
        folded,
    )
    if count is not None:
        return count
    # "احنا 4" / "we are 2" / "عددنا 3" states the party size without a unit
    # noun. Without this, the deterministic fallback asked for the traveller
    # count again after the user had already answered ("5 ايام و احنا 2").
    party_words = "|".join(re.escape(word) for word in _WORD_NUMBERS)
    party = re.search(
        rf"(?:^|[\s،,.])(?:و\s*)?"
        rf"(?:احنا|إحنا|أحنا|انا|أنا|نحن|حنا|عددنا|we(?:'re|\s+are)?|family\s+of)"
        rf"\s*[:\-]?\s*(\d+|{party_words})(?!\w)"
        rf"(?!\s*(?:ايام|أيام|يوم|days?|ليال|nights?))",
        folded,
    )
    if party:
        raw = party.group(1)
        return int(raw) if raw.isdigit() else _WORD_NUMBERS[raw]
    if re.search(
        r"(?:^|[\s،,.])(?:[وفبكل]{0,2})?(?:شخص|فرد|بالغ|مسافر)(?!\w)",
        folded,
    ):
        return 1
    return None


def _parse_children(text: str) -> int | None:
    folded = _fold(text)
    # Arabic dual forms are common in speech: "معايا طفلين" (with me two
    # children) has no digit at all.
    if re.search(
        r"(?<!\w)(?:طفلين|طفلان|طفلتين|طفلتان)(?!\w)",
        folded,
    ):
        return 2
    if re.search(
        r"(?<!\w)(?:طفل|طفلة)(?!\w)",
        folded,
    ):
        return 1
    for word, value in _WORD_NUMBERS.items():
        if re.search(
            rf"(?<!\w){re.escape(word)}\s+"
            r"(?:children|kids?|child|أطفال|اطفال|طفل|أولاد|اولاد)",
            folded,
        ):
            return value
    return _parse_count(
        r"(\d+)\s*(?:children|kids?|child|أطفال|اطفال|طفل|أولاد|اولاد)",
        folded,
    )


def _parse_budget(text: str) -> tuple[float | None, str | None]:
    folded = _fold(text)
    currency_pattern = "|".join(re.escape(key) for key in sorted(_CURRENCY_ALIASES, key=len, reverse=True))
    match = re.search(
        rf"(?:budget|ميزانية|ميزانيه|ميزانيتي)?\s*{_NUMBER}\s*(?:{currency_pattern})\b",
        folded,
    )
    if not match:
        return None, None
    raw = match.group(1).replace(",", "").replace(" ", "")
    try:
        amount = float(raw)
    except ValueError:
        return None, None
    tail = folded[match.end(1):]
    currency = next(
        (
            _CURRENCY_ALIASES[key]
            for key in sorted(_CURRENCY_ALIASES, key=len, reverse=True)
            if re.match(rf"\s*(?:{re.escape(key)})", tail)
        ),
        None,
    )
    return amount, currency


def _parse_interests(text: str) -> list[str] | None:
    folded = _fold(text)
    if any(phrase in folded for phrase in _NO_PREFERENCE):
        return []
    if any(phrase in folded for phrase in _GENERIC_SIGHTSEEING):
        return []
    # "ديني" alone is "my religion"; "ديني خطة" is Egyptian Arabic for "give
    # me a plan". The bare word is only an interest when nothing follows it.
    if folded.strip(" .!?؟،") in {"ديني", "دينى"}:
        return ["religion"]
    found: list[str] = []
    for interest, aliases in _INTEREST_ALIASES.items():
        if any(_alias_present(alias, folded) for alias in aliases):
            found.append(interest)
    if found:
        return found
    # A bare sightseeing word ("معالم", "سياحة") is a request for ordinary
    # places, not a stored category. Do not turn it into archaeology.
    if _GENERIC_BARE.search(folded) and not _ARCHAEOLOGY_QUALIFIER.search(folded):
        return []
    return None


_NATIONALITY_FOLLOWERS = {
    "adult",
    "adults",
    "citizen",
    "citizens",
    "national",
    "nationals",
    "passport",
    "passports",
    "resident",
    "residents",
    "people",
    "person",
    "woman",
    "man",
    "girl",
    "boy",
    "family",
    "families",
    "traveller",
    "traveler",
    "travellers",
    "travelers",
}

_NATIONALITY_PRECEDERS = ("i am", "i'm", "we are", "we're", "he is", "she is", "they are")

# Ticket prices only distinguish Egyptian visitors from everyone else, so a
# stated non-Egyptian nationality maps to the "foreigner" price. Saudi and Gulf
# travellers are common in this app and were previously not recognised at all,
# which left the nationality question open after the user had answered it.
_NON_EGYPTIAN_NATIONALITY_ALIASES = (
    "saudi", "emirati", "kuwaiti", "qatari", "bahraini", "omani", "jordanian",
    "lebanese", "syrian", "iraqi", "moroccan", "tunisian", "algerian", "libyan",
    "sudanese", "american", "british", "french", "german", "italian", "spanish",
    "russian", "chinese", "indian", "pakistani", "turkish", "gulf", "arab",
    "سعودي", "سعوديه", "سعودية", "سعوديين", "سعوديون",
    "إماراتي", "اماراتي", "كويتي", "قطري", "بحريني", "عماني",
    "أردني", "اردني", "لبناني", "سوري", "عراقي", "مغربي", "تونسي",
    "جزائري", "ليبي", "سوداني", "أمريكي", "امريكي", "بريطاني",
    "فرنسي", "ألماني", "الماني", "إيطالي", "ايطالي", "روسي", "صيني",
    "هندي", "باكستاني", "تركي", "خليجي",
)


def _parse_nationality(text: str) -> str | None:
    """Detect a stated nationality without matching institution names.

    "The Grand Egyptian Museum", "Egyptian pound", and "Egyptian food" are not
    statements about the traveller. Treating them as nationality made a museum
    or culture question look like a planning request and produced an unwanted
    intake form. A nationality therefore needs positive evidence: it stands
    alone, follows an "I am / we are" phrase, or introduces a person noun.
    """
    folded = _fold(text)
    for match in re.finditer(
        r"(?<!\w)egyptians?(?!\w)",
        folded,
    ):
        head = folded[max(0, match.start() - 24):match.start()].strip(" ,;:.")
        tail = folded[match.end():].lstrip()
        if not tail or tail[0] in ",.;:!?؟،":
            return "egyptian"
        first_word = re.match(r"[a-z]+", tail)
        if first_word and first_word.group(0) in _NATIONALITY_FOLLOWERS:
            return "egyptian"
        if any(head.endswith(phrase) for phrase in _NATIONALITY_PRECEDERS):
            return "egyptian"

    # "مصري" inside "المتحف المصري" starts with the definite article and does
    # not match. An adjective such as "طعام مصري" needs a noun, so only a
    # standalone form or one introduced by a pronoun/punctuation counts.
    for match in re.finditer(
        rf"(?<!\w)[وف]?مصري(?:ة|ين|ون)?(?!\w)",
        folded,
    ):
        head = folded[max(0, match.start() - 15):match.start()]
        stripped = head.strip()
        tail = folded[match.end():].lstrip()
        if (
            not stripped
            or stripped[-1:] in "،,:;.-"
            or any(
                stripped.endswith(pronoun)
                for pronoun in (
                    "أنا", "انا", "احنا", "إحنا", "حنا", "نحن", "هو", "هي", "هم",
                )
            )
        ):
            return "egyptian"
        # "لشخصين مصريين" / "مسافر مع شخصين مصريين": the nationality follows
        # or sits next to a traveller noun, which is positive evidence about
        # the travellers rather than an adjective on an institution.
        if re.search(
            r"(?:شخص|أشخاص|اشخاص|فرد|أفراد|افراد|مسافر|مسافرين|بالغ)",
            stripped,
        ):
            return "egyptian"
        if tail.startswith(("الجنسية", "مواطن", "بالغ", "بالغة")):
            return "egyptian"

    if re.search(
        r"(?<!\w)(foreigner|foreign)(?!\w)",
        folded,
    ):
        return "foreigner"
    for match in re.finditer(
        r"(?<!\w)(tourist|أجنبي|اجنبي|سائح)(?!\w)",
        folded,
    ):
        # "tourist attractions/places/sites" describes what to see, not who the
        # traveller is. Treating it as nationality made a sightseeing answer
        # switch the plan to foreign-visitor prices.
        tail = folded[match.end():].lstrip()
        if match.group(1) in ("tourist", "سائح") and re.match(
            r"(?:attractions?|places?|sites?|spots?|destinations?|areas?)\b",
            tail,
        ):
            continue
        return "foreigner"
    if any(
        _alias_present(alias, folded)
        for alias in _NON_EGYPTIAN_NATIONALITY_ALIASES
    ):
        return "foreigner"
    return None


def _parse_starting_point(text: str) -> str | None:
    folded = _fold(text)
    # Only an explicit departure phrase names a starting point. A bare "من"
    # (from) is not enough: "احنا من السعودية" means "we are from Saudi", and
    # treating it as a departure city silently dropped Luxor from a
    # "Luxor and Aswan" trip. The same applies to a bare English "from".
    patterns = (
        r"(?:start(?:ing)?|begin(?:ning)?|depart(?:ing)?)\s+(?:from|in|at)\s+([^,.;\n]+)",
        r"\bfrom\s+([^,.;\n]+?)\s+(?:to|until|till|through)\b",
        r"(?:أبدأ|ابدا|انطلاقا|انطلاقاً|بداية)\s+من\s+([^,.;\n]+)",
        r"\bمن\s+([^,.;\n]+?)\s+(?:إلى|الى|لـ|ل)\s+",
    )
    for pattern in patterns:
        match = re.search(pattern, folded)
        if not match:
            continue
        value = match.group(1)
        # Keep only the place phrase: "Cairo and go to Aswan" or
        # "Saudi for 3 days in Luxor" must not be scanned for a later city.
        chunk = re.split(
            r"\s+(?:و|and)\s+|\s+(?:for|with|لمده|لمدة|ميزانيه|ميزانية|في)\s+",
            value,
        )[0]
        cities = _find_all_cities(chunk)
        if cities:
            return cities[0]
        city = _canonical_city(chunk)
        if city:
            return city
    return None


def _parse_destination(text: str) -> str | None:
    folded = _fold(text)
    match = re.search(
        r"(?:trip|travel|traveling|travelling|go|going|visit)\s+to\s+([^,.;\n]+)",
        folded,
    )
    if match:
        value = match.group(1)
        cities = _find_all_cities(value)
        city = cities[0] if cities else _canonical_city(value)
        if city:
            return city
    match = re.search(r"\bin\s+([^,.;\n]+)", folded)
    if match:
        value = match.group(1)
        cities = _find_all_cities(value)
        city = cities[0] if cities else _canonical_city(value)
        if city:
            return city
    return None


def _signal_present(signal: str, folded: str) -> bool:
    folded_signal = _fold(signal)
    if re.search(r"[a-z]", folded_signal):
        return (
            re.search(rf"(?<!\w){re.escape(folded_signal)}(?!\w)", folded)
            is not None
        )
    return folded_signal in folded


def _destination_operation(text: str) -> str:
    """How a city mention changes the stored slot: merge, replace, or remove."""
    folded = _fold(text)
    if any(_signal_present(signal, folded) for signal in _DESTINATION_REMOVE_SIGNALS):
        return "remove"
    if any(_signal_present(signal, folded) for signal in _DESTINATION_REPLACE_SIGNALS):
        return "replace"
    return "merge"


def extract_trip_updates(
    text: str,
    existing: dict[str, Any] | None = None,
    missing: list[str] | None = None,
) -> dict[str, Any]:
    """Explicit trip details from one message.

    `existing` and `missing` make a bare city reply ("Cairo, 11 December")
    answer whichever location question is currently open. Values that are not
    explicitly present are omitted, never guessed.
    """
    existing = existing or {}
    missing = missing or []
    updates: dict[str, Any] = {}

    # A date range supplies both the start and the duration; prefer it over the
    # single-date parser, which would otherwise pick the range's last day.
    range_start, range_days = _parse_date_range(text)
    start_date = range_start or _parse_date(text)
    if start_date:
        updates["start_date"] = start_date

    duration = _parse_duration(text)
    if duration is None and range_days is not None:
        duration = range_days
    if duration is not None:
        updates["duration_days"] = duration

    children = _parse_children(text)
    if children is not None:
        updates["children_count"] = children

    travelers = _parse_travelers(text)
    if travelers is None and children is not None:
        # "I am with two children" means one adult plus the children, unless an
        # explicit adult count was written.
        folded = _fold(text)
        if re.search(
            r"(?<!\w)(?:انا|أنا|وانا|وأنا|معايا|ومعايا|معي|ومعي|وحدي)(?!\w)",
            folded,
        ):
            adults = 2 if re.search(
                r"(?<!\w)(?:مراتي|زوجتي|جوزي|زوجي)(?!\w)",
                folded,
            ) else 1
            travelers = children + adults
    if travelers is not None:
        updates["traveler_count"] = travelers

    budget, currency = _parse_budget(text)
    if budget is not None:
        updates["budget_amount"] = budget
    if currency is not None:
        updates["budget_currency"] = currency

    nationality = _parse_nationality(text)
    if nationality:
        updates["nationality"] = nationality

    interests = _parse_interests(text)
    if interests is not None:
        updates["interests"] = interests

    starting_point = _parse_starting_point(text)
    if starting_point:
        updates["starting_point"] = starting_point

    destination = _parse_destination(text)
    cities = _find_all_cities(text)
    country_scope = _parse_country_scope(text)
    # "كل المدن" / "كل حاجة" / "everything" / "all places" with no named city
    # is a request for every city the database knows, represented like a
    # country-wide trip so the same day-allocation and omission rules apply.
    all_scope = asks_for_everything(text)
    destination_op = _destination_operation(text)

    # A request can name several cities ("Luxor and Aswan"). Keeping only the
    # first one silently dropped the rest of the trip, so the destination holds
    # every city except the stated starting point. `resolve_city_names` already
    # understands a comma-separated multi-city destination.
    destination_cities = [
        city for city in cities if city != (starting_point or "")
    ]
    already_has_destination = bool(existing.get("destination"))
    bare_city_answer = (
        len(cities) == 1 and not starting_point and not destination
    )

    if (
        (country_scope or all_scope)
        and not destination_cities
        and not destination
    ):
        # "كل معالم مصر في أسبوع" / "عاوز اروح كل حاجة في مصر": the whole
        # country (every active DB city) is the destination. The place search
        # already treats "Egypt" as every stored city.
        updates["destination"] = _COUNTRY_DESTINATION
        updates["destination_scope"] = "country"
        updates["destination_op"] = "replace"
    elif destination_op == "remove" and cities:
        # "شيل الأقصر": drop the named cities from the ordered list instead of
        # treating them as the new destination.
        updates["cities"] = list(dict.fromkeys(cities))
        updates["destination_op"] = "remove"
    elif (
        bare_city_answer
        and "destination" in missing
        and not already_has_destination
    ):
        # A bare city answering "where to?" is the destination.
        updates["destination"] = cities[0]
        updates["cities"] = [cities[0]]
        updates["destination_op"] = destination_op
    elif (
        bare_city_answer
        and "starting_point" in missing
        and not existing.get("starting_point")
        and already_has_destination
    ):
        # A bare city answering "where are you starting from?" is that slot,
        # not a destination change.
        updates["starting_point"] = cities[0]
    elif destination_cities:
        picked = list(dict.fromkeys(destination_cities))
        updates["cities"] = picked
        updates["destination_op"] = destination_op
        updates["destination"] = ", ".join(picked)
    elif destination:
        updates["cities"] = [destination]
        updates["destination_op"] = destination_op
        updates["destination"] = destination
    elif (
        len(destination_cities) == 1
        and starting_point
        and not already_has_destination
    ):
        # "Start from Cairo and go to Aswan": the city that is not the starting
        # point is the destination, even without an explicit "to".
        updates["destination"] = destination_cities[0]
        updates["cities"] = [destination_cities[0]]
        updates["destination_op"] = destination_op
    elif cities and not starting_point and not already_has_destination:
        # A bare city with no stored destination is the destination. A bare
        # city when a destination already exists merges in the collector.
        updates["destination"] = cities[0]
        updates["cities"] = [cities[0]]
        updates["destination_op"] = destination_op

    return updates


__all__ = ["extract_trip_updates", "is_country_destination", "primary_city"]
