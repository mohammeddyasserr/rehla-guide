"""City- and topic-aware selection of retrieved RAG documents.

The hybrid retriever ranks by semantic and keyword similarity. Generic chunks
such as every place's "Things to do" section can outrank the city the user
actually asked about, and a price follow-up can miss the JSON "practical"
chunks entirely. This module keeps the evidence on the requested city and
boosts the section that answers the question. It never invents content; it only
reorders and filters the retrieved documents.
"""

from __future__ import annotations

import json
import re
from typing import Any, Iterable

from rag.query_expansion import city_aliases, detect_query_cities
from agent.tools.city_registry import find_city_names, resolve_city

_ARABIC_MARKS = re.compile(r"[\u0610-\u061A\u064B-\u065F\u0670\u06D6-\u06ED\u0640]")

_PRICE_HINTS = (
    "سعر", "أسعار", "اسعار", "السعر", "تذكرة", "تذاكر", "التذاكر",
    "تكلفة", "تكلفه", "رسوم", "price", "prices", "cost", "costs",
    "ticket", "tickets", "fee", "fees", "entrance",
)
_HOURS_HINTS = (
    "مواعيد", "المواعيد", "ساعات", "يفتح", "يقفل", "مفتوح", "مغلق",
    "opening", "hours", "open", "close", "closes", "timing",
)
_ACTIVITY_HINTS = (
    "أنشطة", "انشطة", "أفعل", "افعل", "أعمل", "اعمل", "زيارة",
    "things to do", "activities", "activity", "do",
)
_LANDMARK_HINTS = (
    "معالم", "أماكن", "اماكن", "أثرية", "اثرية", "سياحية", "سياحيه",
    "attractions", "landmarks", "places", "see", "visit", "sights",
)

_SECTION_LABELS = {
    "overview": ("نظرة عامة", "Overview"),
    "practical": ("أسعار ومواعيد", "Prices & hours"),
    "facts": ("أنشطة", "Things to do"),
    "accessibility": ("إمكانية الوصول", "Accessibility"),
}


def _normalize(text: str) -> str:
    text = _ARABIC_MARKS.sub("", str(text or ""))
    text = re.sub(r"[\u0623\u0625\u0622\u0671]", "\u0627", text)
    text = text.replace("\u0649", "\u064A").replace("\u0629", "\u0647")
    return " ".join(text.lower().split())


_CITY_ALIASES_NORMALIZED_CACHE: dict[str, tuple[str, ...]] = {}


def _normalized_aliases(city: str) -> tuple[str, ...]:
    key = city.casefold()
    cached = _CITY_ALIASES_NORMALIZED_CACHE.get(key)
    if cached is not None:
        return cached
    aliases = tuple(
        _normalize(alias) for alias in city_aliases().get(city, ()) if alias
    )
    _CITY_ALIASES_NORMALIZED_CACHE[key] = aliases
    return aliases


def _metadata(document: Any) -> dict[str, Any]:
    if isinstance(document, dict):
        return dict(document.get("metadata") or {})
    return dict(getattr(document, "metadata", None) or {})


def _content(document: Any) -> str:
    if isinstance(document, dict):
        return str(document.get("content") or "")
    return str(getattr(document, "content", "") or "")


def _doc_id(document: Any) -> str:
    if isinstance(document, dict):
        return str(document.get("doc_id") or "")
    return str(getattr(document, "doc_id", "") or "")


def document_text(document: Any) -> str:
    meta = _metadata(document)
    parts = [
        meta.get("title"),
        meta.get("place_name"),
        meta.get("name_arabic"),
        meta.get("city"),
        _content(document),
    ]
    return " ".join(str(part) for part in parts if part)


def section_of(document: Any) -> str | None:
    doc_id = _doc_id(document)
    parts = doc_id.split("::")
    if len(parts) >= 3 and parts[1]:
        return parts[1]
    meta = _metadata(document)
    return str(meta.get("section") or "") or None


def mentions_city(text: str, city: str) -> bool:
    normalized = _normalize(text)
    if not normalized:
        return False
    if city.casefold() in normalized:
        return True
    return any(alias and alias in normalized for alias in _normalized_aliases(city))


def mentioned_cities(text: str) -> list[str]:
    return find_city_names(text)


def mentions_any_city(text: str, cities: Iterable[str]) -> bool:
    return any(mentions_city(text, city) for city in cities)


def _identifier_text(document: Any) -> str:
    """The doc id plus title-like metadata, where one city is usually named."""
    doc_id = (
        _doc_id(document)
        .replace("::", " ")
        .replace("_", " ")
        .replace("-", " ")
    )
    meta = _metadata(document)
    return " ".join(
        str(part)
        for part in (
            doc_id,
            meta.get("place_name"),
            meta.get("title"),
            meta.get("name_arabic"),
        )
        if part
    )


def _declared_city(text: str) -> str | None:
    """The canonical city in a structured ``City:``/``Cities:`` line."""
    for line in str(text or "").splitlines():
        stripped = line.strip()
        lowered = stripped.casefold()
        if not (
            lowered.startswith("city:")
            or lowered.startswith("cities:")
        ):
            continue
        cities = mentioned_cities(stripped)
        return cities[0] if len(cities) == 1 else None
    return None


def document_city(document: Any) -> str | None:
    """Best-effort primary city for a document, or None when ambiguous.

    A document is on a city only with decisive evidence: canonical ``city``
    metadata, a city in its id/title, or a single structured ``City:`` line.
    A body that merely mentions several cities (a multi-city activity or a
    Luxor-to-Aswan itinerary) is ambiguous and returns None.
    """
    meta = _metadata(document)
    declared = str(meta.get("city") or "").strip()
    if declared:
        record = resolve_city(declared)
        if record is not None:
            return record.name

    identifier_cities = mentioned_cities(_identifier_text(document))
    if len(identifier_cities) == 1:
        return identifier_cities[0]
    if len(identifier_cities) > 1:
        return None

    structured = _declared_city(_content(document))
    if structured:
        return structured

    body_cities = mentioned_cities(_content(document))
    if len(body_cities) == 1:
        return body_cities[0]
    return None


def city_affinity(document: Any, cities: Iterable[str]) -> int:
    """How strongly a document belongs to the requested city.

    Higher is better. A document tagged with a *different* city scores below
    a generic one, because it is actively off-topic for this query.
    """
    requested = list(cities)
    if not requested:
        return 0

    primary = document_city(document)
    if primary in requested:
        return 5
    if primary:
        return -4

    identifier = _identifier_text(document)
    content = _content(document)
    for city in requested:
        if mentions_city(identifier, city):
            return 4
        if _declared_city(content) == city:
            return 3
        if mentions_city(content, city):
            return 1
    return 0


_PLACE_STOPWORDS = {
    "the", "a", "an", "of", "in", "at", "for", "to", "is", "are", "was",
    "what", "when", "where", "which", "how", "who", "why", "much", "many",
    "price", "prices", "ticket", "tickets", "cost", "costs", "fee", "fees",
    "opening", "hours", "open", "opens", "close", "closes", "closed",
    "visit", "visiting", "best", "top", "things", "see", "about", "and",
    "or", "with", "can", "i", "you", "please", "tell", "me", "there",
    "ما", "ماذا", "كم", "في", "من", "عن", "الى", "إلى", "علي", "على",
    "هو", "هي", "هل", "مع", "أفضل", "افضل", "أحسن", "احسن", "سعر",
    "أسعار", "اسعار", "تذكرة", "تذكره", "تذاكر", "مواعيد", "موعد",
    "زيارة", "زياره", "وقت", "أوقات", "اوقات", "يفتح", "يقفل",
    "مفتوح", "مغلق", "تكلفة", "تكلفه", "رسوم", "دخول", "ممكن",
    "عاوز", "عايز", "اريد", "أريد", "اعرف", "أعرف", "معلومات", "ده",
    "دي", "هذا", "هذه", "التي", "الذي", "و", "او", "أو", "يا",
}

_ARABIC_PREFIXES = ("وال", "بال", "كال", "فال", "لل", "ال")


def _place_token(token: str) -> str:
    """Strip the Arabic definite article so متحف == المتحف."""
    for prefix in _ARABIC_PREFIXES:
        if token.startswith(prefix) and len(token) - len(prefix) >= 3:
            return token[len(prefix):]
    return token


def _place_tokens(text: str) -> list[str]:
    tokens = re.findall(r"[a-z]+|[\u0621-\u064A]+", _normalize(text))
    cleaned = []
    for token in tokens:
        token = _place_token(token)
        if len(token) < 3 or token in _PLACE_STOPWORDS:
            continue
        cleaned.append(token)
    return cleaned


# Short names people use for famous, easily confused places. The full
# knowledge-base names carry qualifiers ("... in Tahrir", "... الكبير"), so a
# plain "the Egyptian Museum" would otherwise match all three museums equally.
_PLACE_ALIAS_BOOSTS: dict[str, tuple[str, ...]] = {
    "egyptian_museum": (
        "المتحف المصري",
        "متحف التحرير",
        "egyptian museum",
        "tahrir museum",
    ),
    "gem": (
        "المتحف المصري الكبير",
        "grand egyptian museum",
        "gem",
    ),
    "nmec": (
        "المتحف القومي",
        "المتحف القومي للحضارة",
        "nmec",
        "national museum of egyptian civilization",
    ),
    "al_azhar": (
        "الجامع الأزهر",
        "مسجد الأزهر",
        "الأزهر",
        "al-azhar",
        "al azhar",
    ),
}


def _alias_boost(document: Any, query_norm: str) -> int:
    doc_id = _doc_id(document)
    for key, aliases in _PLACE_ALIAS_BOOSTS.items():
        if key not in doc_id:
            continue
        if any(_normalize(alias) in query_norm for alias in aliases):
            return 6
    return 0


def mentions_famous_place(text: str) -> bool:
    """True when the text names one of the easily-confused famous places."""
    normalized = _normalize(text)
    if not normalized:
        return False
    return any(
        _normalize(alias) in normalized
        for aliases in _PLACE_ALIAS_BOOSTS.values()
        for alias in aliases
    )


def _name_aliases(document: Any) -> list[str]:
    meta = _metadata(document)
    names = [
        str(meta.get(key) or "").strip()
        for key in ("place_name", "name_arabic", "title")
    ]
    content = _content(document)
    first = content.splitlines()[0].strip() if content else ""
    if first and len(first) <= 90 and not first.startswith(("{", "[")):
        names.append(first)

    expanded: list[str] = []
    for name in names:
        if not name:
            continue
        expanded.append(name)
        expanded.extend(re.findall(r"\(([^)]+)\)", name))
        expanded.append(re.sub(r"\([^)]*\)", " ", name))
    seen: set[str] = set()
    aliases: list[str] = []
    for name in expanded:
        name = " ".join(name.split())
        if name and name not in seen:
            seen.add(name)
            aliases.append(name)
    return aliases


def place_match_score(document: Any, query: str) -> int:
    """How specifically a document's place name matches the question.

    Distinguishes "price of Karnak" from "price of any temple" so the
    requested monument's own chunk outranks other places' practical data.
    """
    query_norm = _normalize(query)
    if not query_norm:
        return 0

    boost = _alias_boost(document, query_norm)
    if boost:
        return boost

    query_tokens = set(_place_tokens(query))
    if not query_tokens:
        return 0

    best = 0
    for name in _name_aliases(document):
        name_norm = _normalize(name)
        ordered = _place_tokens(name)
        if not ordered:
            continue
        if len(name_norm) >= 5 and name_norm in query_norm:
            return 5
        raw_tokens = re.findall(r"[a-z]+|[\u0621-\u064A]+", name_norm)
        if len(raw_tokens) >= 2 and " ".join(raw_tokens[:2]) in query_norm:
            best = max(best, 4)
        overlap = query_tokens & set(ordered)
        if overlap:
            if any(len(token) >= 6 for token in overlap):
                best = max(best, 3)
            if len(overlap) >= 2:
                best = max(best, 3)
            else:
                best = max(best, 1)
    return best


def query_topics(query: str) -> set[str]:
    text = _normalize(query)
    topics: set[str] = set()
    if any(_normalize(hint) in text for hint in _PRICE_HINTS):
        topics.add("prices")
    if any(_normalize(hint) in text for hint in _HOURS_HINTS):
        topics.add("hours")
    if any(_normalize(hint) in text for hint in _ACTIVITY_HINTS):
        topics.add("activities")
    if any(_normalize(hint) in text for hint in _LANDMARK_HINTS):
        topics.add("landmarks")
    return topics


def topic_score(document: Any, topics: set[str]) -> int:
    text = _normalize(document_text(document))
    section = (section_of(document) or "").casefold()
    score = 0
    if "prices" in topics:
        if section == "practical" or any(
            hint in text for hint in ("price", "ticket", "egp", "جنيه", "سعر", "تذكره", "تذكرة", "رسوم")
        ):
            score += 4
    if "hours" in topics:
        if section == "practical" or any(
            hint in text for hint in ("opening_hours", "daily_hours", "hours", "مواعيد", "ساعات")
        ):
            score += 4
    if "activities" in topics:
        if section == "facts" or "things to do" in text or "انشطه" in text:
            score += 3
    if "landmarks" in topics:
        if section == "overview" or "category:" in text:
            score += 2
    return score


_COVERAGE_TOPICS: dict[str, tuple[str, ...]] = {
    "visa": (
        "visa", "visas", "فيزا", "تاشيره", "تأشيرة", "التاشيره",
        "entry requirement", "passport requirement",
    ),
    "weather": (
        "weather", "climate", "temperature", "طقس", "مناخ",
        "درجه الحراره", "درجة الحرارة", "حراره",
    ),
    "safety": (
        "safe", "safety", "crime", "امن", "امان", "أمان", "آمن",
    ),
    "restaurant": (
        "restaurant", "restaurants", "dining", "مطعم", "مطاعم",
    ),
    "hotel": (
        "hotel", "hotels", "book a hotel", "hotel booking",
        "hotel reservation", "accommodation", "فندق", "فنادق",
        "حجز فندق", "احجز فندق",
    ),
    "transport": (
        "transport", "transportation", "how do i get", "how to get",
        "directions", "route from", "drive", "taxi", "metro", "bus",
        "train", "مواصلات", "الطريق", "ازاي اروح", "كيف اذهب",
        "كيف اوصل", "تاكسي", "مترو", "اتوبيس", "قطار",
    ),
}

# A gap is only covered when the evidence gives usable detail. A generic
# accessibility line such as "Transportation options: not available in the
# knowledge base" must not suppress the transport gap.
_COVERAGE_EVIDENCE: dict[str, tuple[str, ...]] = {
    "transport": (
        "taxi", "metro", "bus", "train", "drive", "road", "route",
        "تاكسي", "مترو", "اتوبيس", "قطار", "الطريق",
    ),
}


def unsupported_topic(query: str, documents: Iterable[Any]) -> str | None:
    """A topic the question asks about but the retrieved evidence never mentions.

    The knowledge base has no visa/weather/safety records. Retrieval still
    returns the closest chunks (city overviews), and the extractive fallback
    used to present those as an answer. Naming the gap is honest; the caller
    refuses instead of printing unrelated city descriptions.
    """
    text = _normalize(query)
    evidence = " ".join(
        _normalize(f"{document_text(document)} {document_heading(document)}")
        for document in documents
    )
    for topic, hints in _COVERAGE_TOPICS.items():
        if not any(_normalize(hint) in text for hint in hints):
            continue
        evidence_hints = _COVERAGE_EVIDENCE.get(topic, hints)
        if not any(_normalize(hint) in evidence for hint in evidence_hints):
            return topic
    return None


def select_documents(
    documents: Iterable[Any],
    query: str,
    limit: int,
) -> list[Any]:
    """Keep documents on the requested city, then rank by question topic."""
    unique: list[Any] = []
    seen: set[str] = set()
    for document in documents:
        doc_id = _doc_id(document)
        if not doc_id or doc_id in seen:
            continue
        seen.add(doc_id)
        unique.append(document)

    cities = detect_query_cities(query)
    topics = query_topics(query)
    ranked = []
    for index, document in enumerate(unique):
        ranked.append(
            (
                -city_affinity(document, cities),
                -place_match_score(document, query),
                -topic_score(document, topics),
                index,
                document,
            )
        )
    ranked.sort(key=lambda item: (item[0], item[1], item[2], item[3]))
    return [item[4] for item in ranked[: max(0, int(limit))]]


def _segments(raw: str) -> list[str]:
    """Split knowledge content into readable segments on lines and pipes."""
    segments: list[str] = []
    for line in str(raw or "").splitlines():
        for part in line.split("|"):
            part = part.strip()
            if part:
                segments.append(part)
    return segments


_ARABIC_SCRIPT = re.compile(r"[\u0600-\u06FF]")
_ARABIC_LETTERS = re.compile(r"[\u0621-\u064A]")
_ARABIC_PAREN = re.compile(r"\s*\([^()]*[\u0600-\u06FF][^()]*\)")


def _mostly_arabic(text: str) -> bool:
    """True when a line reads as Arabic rather than English."""
    arabic = len(_ARABIC_LETTERS.findall(text))
    latin = len(re.findall(r"[A-Za-z]", text))
    return arabic > 0 and arabic >= latin


def english_text(value: Any) -> str:
    """Remove Arabic script from text that will be shown to an English reader.

    The corpus stores some names and descriptions bilingually in one line
    (``Giza Pyramids (أهرامات الجيزة)``) and some documents only in Arabic.
    English answers must not copy either into the reply. Nested parentheses
    are common in Arabic place names, so strip repeatedly until stable.
    """
    text = str(value or "")
    for _ in range(3):
        cleaned = _ARABIC_PAREN.sub("", text)
        if cleaned == text:
            break
        text = cleaned
    lines: list[str] = []
    for line in text.splitlines():
        if _mostly_arabic(line):
            continue
        cleaned = _ARABIC_SCRIPT.sub("", line)
        cleaned = re.sub(r"\(\s*\)", "", cleaned)
        cleaned = re.sub(r"[ \t]{2,}", " ", cleaned).strip()
        if cleaned:
            lines.append(cleaned)
    return "\n".join(lines).strip()


def _clean_for_lang(text: str, lang: str) -> str:
    return text if lang == "ar" else english_text(text)


def _content_name(document: Any) -> str | None:
    """The place name on the first content line, for name-less chunks."""
    meta = _metadata(document)
    if meta.get("place_name") or meta.get("title") or meta.get("name_arabic"):
        return None
    segments = _segments(_content(document))
    if not segments:
        return None
    first = segments[0]
    if len(first) > 90 or first.startswith(("{", "[")):
        return None
    if any(
        first.casefold().startswith(prefix)
        for prefix in (
            "activity:", "city:", "categories:", "description:",
            "suitable for:", "interests:", "highlights:", "visit rules:",
            "effort level:", "nearby", "coordinates:", "recommended",
            "opening", "things to do", "best ",
            "الوصف", "أنشطة", "انشطه", "مناسب", "اهتمامات", "إحداثيات",
        )
    ):
        return None
    return first


def document_name(document: Any, lang: str = "en") -> str | None:
    meta = _metadata(document)
    if lang == "ar":
        name = meta.get("name_arabic") or meta.get("place_name") or meta.get("title")
    else:
        name = meta.get("place_name") or meta.get("title") or meta.get("name_arabic")
    if not name:
        name = _content_name(document)
    if lang != "ar" and name:
        name = english_text(name)
    return str(name) if name else None


def document_heading(document: Any, lang: str = "en") -> str | None:
    """Name plus section for a bullet heading, or None without a name."""
    name = document_name(document, lang)
    if not name:
        return None
    section = section_of(document)
    section_label = None
    if section in _SECTION_LABELS:
        section_label = _SECTION_LABELS[section][0 if lang == "ar" else 1]
    elif section and section != "dataset_place":
        section_label = section.replace("_", " ").title()
    return f"{name} — {section_label}" if section_label else name


def document_label(document: Any, lang: str = "en") -> str:
    name = document_name(document, lang)
    section = section_of(document)
    section_label = None
    if section in _SECTION_LABELS:
        section_label = _SECTION_LABELS[section][0 if lang == "ar" else 1]
    elif section and section != "dataset_place":
        section_label = section.replace("_", " ").title()
    if name and section_label:
        return f"{name} — {section_label}"
    return str(name or section_label or ("مصدر" if lang == "ar" else "Source"))


def readable_content(document: Any, lang: str = "en") -> str:
    """A compact, human-readable body for the extractive fallback."""
    raw = _content(document).strip()
    if not raw:
        return ""
    section = section_of(document)
    if section == "practical":
        try:
            data = json.loads(raw)
        except (json.JSONDecodeError, TypeError):
            return _clean_for_lang(raw, lang)[:600]
        parts: list[str] = []
        hours = data.get("opening_hours") or {}
        daily = hours.get("daily_hours")
        if daily:
            parts.append(
                ("ساعات العمل: " if lang == "ar" else "Opening hours: ")
                + str(daily)
            )
        prices = data.get("prices") or {}
        currency = str(prices.get("currency") or "").strip()
        for ticket in (prices.get("tickets") or [])[:2]:
            if not isinstance(ticket, dict):
                continue
            bits = []
            if ticket.get("foreigner_adult") is not None:
                bits.append(
                    ("أجنبي" if lang == "ar" else "foreigner")
                    + f" {ticket['foreigner_adult']}"
                )
            if ticket.get("egyptian_adult") is not None:
                bits.append(
                    ("مصري" if lang == "ar" else "Egyptian")
                    + f" {ticket['egyptian_adult']}"
                )
            if bits:
                name = ticket.get("name") or ("تذكرة" if lang == "ar" else "Ticket")
                if lang != "ar" and _ARABIC_SCRIPT.search(str(name)):
                    name = "Ticket"
                parts.append(f"{name}: " + " / ".join(bits) + f" {currency}".rstrip())
        separator = "؛ " if lang == "ar" else "; "
        return separator.join(parts) if parts else _clean_for_lang(raw, lang)[:600]

    segments = _segments(raw)
    wanted = (
        ("أنشطة:", "انشطه:", "الوصف:", "الوصف :")
        if lang == "ar"
        else ("Things to do:", "Description:", "About:")
    )
    for segment in segments:
        if segment.startswith(wanted):
            return _clean_for_lang(segment, lang)[:600]
    if section == "dataset_place" and len(segments) >= 3:
        # name | City: ... | Category: ... | description
        return _clean_for_lang(segments[-1], lang)[:600]
    return _clean_for_lang(" ".join(segments), lang)[:600]


__all__ = [
    "city_affinity",
    "document_city",
    "document_heading",
    "document_label",
    "document_name",
    "document_text",
    "english_text",
    "mentioned_cities",
    "mentions_any_city",
    "mentions_city",
    "place_match_score",
    "query_topics",
    "readable_content",
    "section_of",
    "select_documents",
    "topic_score",
    "unsupported_topic",
]
