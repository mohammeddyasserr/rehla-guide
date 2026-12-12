import json
import logging
import re
from typing import Any, Literal

from pydantic import BaseModel

from agent.agents.collector.agent import TripRequirements
from agent.agents.collector.extraction import (
    extract_trip_updates,
    is_country_destination,
    normalize_franco,
)
from agent.agents.collector.prompts import TRIP_EXTRACTION_RULES
from agent.agents.revision.agent import (
    changed_requirements,
    current_plan_place_names,
    has_revisable_plan,
    match_option,
    plan_place_aliases,
    restore_interrupted_revision,
)
from agent.i18n import join_choices, llm_language_instruction, localize_city, resolve_language, state_language, t
from agent.tools.city_registry import asks_for_all_places, find_city_names, resolve_city
from agent.tools.place_overview import build_places_overview
from agent.tools.places_tools import normalize_name
from agent.llm import ask


logger = logging.getLogger(__name__)


class ItineraryEdits(BaseModel):
    add_places: list[str] | None = None
    remove_places: list[str] | None = None


class OrchestratorDecision(BaseModel):
    intent: Literal["plan", "rag", "end"]
    trip_updates: TripRequirements
    itinerary_edits: ItineraryEdits = ItineraryEdits()
    knowledge_question: str | None = None
    clarification_question: str | None = None
    clarification_answer: str | None = None


_ORCHESTRATOR_SYSTEM_PROMPT = f"""
You are the Rehla Guide router. Interpret the latest user message once and return:
- `intent`: exactly one overall intent;
- `trip_updates`: trip requirement values the message explicitly provides;
- `itinerary_edits`: specific places to add to or remove from an existing plan;
- `knowledge_question`: a separate travel-knowledge question, if any;
- `clarification_question`: one short question when a requested plan change is ambiguous or unsupported;
- `clarification_answer`: the part of the message that answers `pending_clarification`, if any.

Pending clarification: when `pending_clarification` is present, the assistant asked that planning question last and is waiting for the answer. A short reply is usually that answer, even if it looks like a topic on its own: a fragment of one of the offered `options` (for example "Egyptian Civilization" for "National Museum of Egyptian Civilization"), an option number, "yes"/"keep", or a missing detail. Then set `clarification_answer` to the selected option exactly as written in `options` when you can tell which one is meant (also when the user answers in Arabic), otherwise to the user's answering words; use intent 'plan', and never put the answer or a fragment of an option in `knowledge_question`. If the same message also asks a separate factual question, still answer the clarification this way and put only that separate question in `knowledge_question`. Use null for `clarification_answer` when the message does not answer the pending question.

Intents:
- 'plan': the user wants to create, change, continue, or detail a trip itinerary, or is answering a follow-up question about dates, duration, budget, places, travelers, starting point, or nationality, or is referring back to places or plans mentioned earlier.
- 'rag': the user only asks general travel knowledge, history, culture, laws, visas, or facts, without providing or changing trip details.
- 'end': the message is a greeting, thanks, goodbye, small talk, or needs no further action.

A message can both provide trip details and ask a knowledge question, for example "I'm traveling in March. Also, do I need a visa?". Then use intent 'plan', put the trip details in `trip_updates`, and put the question in `knowledge_question`.

`knowledge_question` must be a standalone question without the trip details (for example "Do I need a visa to travel to Egypt?"). Use null when there is no knowledge question. Questions about the user's own itinerary are not knowledge questions.

Use the recent messages, `previous_assistant_message`, `existing_requirements`, and `missing_trip_information` only to resolve references and short answers. Interpret the latest user message, not the older turns.

{TRIP_EXTRACTION_RULES}

Plan revisions: when `current_plan` is present, the user already has a generated plan. A request to change it is a revision of that plan (intent 'plan'), not a new trip:
- Put changed requirements (dates, duration, budget, travelers, interests, starting point) in `trip_updates`.
- Put specific places to add or remove in `itinerary_edits.add_places` / `itinerary_edits.remove_places`, using the names from `current_plan.places` when removing. Do not also put them in `must_visit_places`.
- If the change is ambiguous (for example "make it cheaper" without an amount, "change the dates" without a new exact date, "remove the museum" when several places could match) or unsupported (for example booking hotels or transport, or setting exact visit times), set `clarification_question` to one short question and leave `trip_updates` and `itinerary_edits` empty.
- Never calculate costs, choose which places to drop for budget, schedule visits, or judge whether the plan is valid; the planner does that.
Use null for `itinerary_edits` lists and `clarification_question` when not needed.

Language: the user may write in English or Arabic. Write `clarification_question` in the language given by `response_language` ('ar' = Modern Standard Arabic, 'en' = English). Always return `trip_updates` and `itinerary_edits` values in the formats above whatever the user's language: city and place names as commonly written in English (for example "القاهرة" → "Cairo"), Western digits, ISO dates, `egyptian`/`foreigner`, and ISO currency codes (for example "جنيه" → "EGP").

Return only JSON with the keys `intent`, `trip_updates`, `itinerary_edits`, `knowledge_question`, `clarification_question`, and `clarification_answer`.
""".strip()

_RESPONSE_SYSTEM_PROMPT = """
You are Rehla Guide. Write the short reply to send to the user when no trip planning or knowledge retrieval is needed.
Use the recent messages to understand the greeting, thanks, goodbye, or small talk you are replying to.
Return only the reply text, without JSON, markdown, or explanations.
""".strip()

_RECENT_MESSAGE_LIMIT = 6
# The router only needs enough context to classify the current turn. Long
# past answers (including a whole previous plan) would otherwise be sent twice:
# once as a recent message and again as previous_assistant_message.
_MAX_RECENT_MESSAGE_CHARS = 320
_MAX_PREVIOUS_RESPONSE_CHARS = 400


def _short_text(value: Any, limit: int) -> str:
    text = str(value or "").strip()
    if len(text) <= limit:
        return text
    return text[:limit].rstrip() + "…"


def _message_text(message: Any) -> str:
    if hasattr(message, "content"):
        return str(message.content)
    if isinstance(message, dict):
        return str(message.get("content", ""))
    return str(message)


def _message_role(message: Any) -> str:
    if hasattr(message, "type"):
        return str(message.type).casefold()
    if isinstance(message, dict):
        return str(message.get("role", "")).casefold()
    return ""


def _normalized_role(message: Any) -> str:
    role = _message_role(message)
    if role in ("human", "user"):
        return "user"
    if role in ("ai", "assistant", "system"):
        return "assistant"
    return "unknown"


def _latest_user_text(messages: Any) -> str:
    for message in reversed(list(messages or [])):
        if _message_role(message) not in ("user", "human"):
            continue
        text = _message_text(message).strip()
        if text:
            return text
    return ""


def _recent_conversation(messages: Any) -> list[dict[str, str]]:
    recent = []
    for message in list(messages or [])[-_RECENT_MESSAGE_LIMIT:]:
        text = _short_text(_message_text(message), _MAX_RECENT_MESSAGE_CHARS)
        if text:
            recent.append({"role": _normalized_role(message), "content": text})
    return recent


def _requirements_for_llm(requirements: Any) -> dict[str, Any]:
    """The LLM schema expects strings; never feed it resolved coordinates."""
    llm_requirements = dict(requirements or {})
    saved_start = llm_requirements.get("starting_point")
    if isinstance(saved_start, dict):
        llm_requirements["starting_point"] = (
            saved_start.get("name") or saved_start.get("display_name")
        )
    return llm_requirements


def _interpret(state: dict[str, Any], groq_client: Any) -> OrchestratorDecision | None:
    if groq_client is None:
        return None

    context: dict[str, Any] = {
        "recent_messages": _recent_conversation(state.get("messages", [])),
        "existing_requirements": _requirements_for_llm(state.get("trip_requirements")),
        "missing_trip_information": list(state.get("missing_information") or []),
        "response_language": state_language(state),
    }
    previous = state.get("response")
    if previous:
        context["previous_assistant_message"] = _short_text(
            previous, _MAX_PREVIOUS_RESPONSE_CHARS
        )
    if has_revisable_plan(state):
        context["current_plan"] = {"places": current_plan_place_names(state)}
    pending = state.get("pending_clarification")
    if isinstance(pending, dict):
        context["pending_clarification"] = {
            "question": pending.get("question") or previous,
            "kind": pending.get("kind"),
            "options": [
                name for request in pending.get("requests") or [] for name in request.get("options") or []
            ],
        }

    try:
        return ask(
            system_prompt=_ORCHESTRATOR_SYSTEM_PROMPT,
            user_message=json.dumps(context, ensure_ascii=False, default=str),
            max_tokens=300,
            groq_client=groq_client,
            structured_output=True,
            response_model=OrchestratorDecision,
            verbose=False,
            # Routing is a classification task: deterministic decoding keeps
            # the same message from flipping between "plan" and "rag".
            temperature=0.0,
        )
    except Exception as exc:
        logger.warning("Orchestrator interpretation failed (%s); using the deterministic fallback.", exc)
        return None


_ARABIC_DIACRITICS = re.compile(r"[\u064B-\u065F\u0670\u0640]")

_FALLBACK_SMALL_TALK = {
    "hi", "hello", "hey", "thanks", "thank you", "thanks a lot",
    "thank you very much", "bye", "goodbye", "good morning",
    "good evening", "good night", "see you",
    "مرحبا", "اهلا", "اهلا وسهلا", "السلام عليكم", "شكرا",
    "شكرا جزيلا", "شكرا لك", "وداعا", "مع السلامه", "صباح الخير",
    "مساء الخير", "تصبح علي خير",
}

_GREETING_PHRASES = {
    "hi", "hello", "hey", "hi there", "hello there", "good morning",
    "good afternoon", "good evening", "مرحبا", "اهلا", "اهلا وسهلا",
    "السلام عليكم", "صباح الخير", "مساء الخير", "ازيك", "عامل ايه",
}
_THANKS_PHRASES = {
    "thanks", "thank you", "thanks a lot", "thank you very much",
    "شكرا", "شكرا جزيلا", "شكرا لك", "متشكر", "متشكره",
}
_GOODBYE_PHRASES = {
    "bye", "goodbye", "see you", "good night", "وداعا", "مع السلامه",
    "تصبح علي خير", "سلام",
}

_KNOWLEDGE_WORDS = {
    "what", "where", "when", "why", "how", "who", "which",
    "recommend", "suggest", "best", "top", "popular", "famous",
    "attractions", "history", "historical", "facts", "culture",
    "visa", "weather", "safe", "safety", "cost", "price", "ticket",
    "currency", "transport", "information", "info", "advice", "meaning",
    "antiquities", "archaeology", "archaeological",
    "ما", "ماذا", "متي", "اين", "فين", "لماذا", "ليه", "كيف", "ازاي", "هل", "اي", "كم",
    "رشحلي", "رشح", "اقترح", "اقتراح", "افضل", "اهم", "معالم",
    "سياحيه", "معلومات", "تاريخ", "فيزا", "تاشيره", "طقس", "جو",
    "ثقافه", "امن", "اسعار", "سعر", "تذكره", "مواعيد", "عمله",
    "مواصلات", "مسافه",
    # "عاوز أعرف عن الآثار" (I want to know about the antiquities) is a
    # knowledge request. Without these tokens the outage path answered the
    # exact real-chat opening question with the generic help message.
    "اعرف", "اثار", "اثري", "اثريه", "أثريه",
}

_KNOWLEDGE_PHRASES = {
    "tell me", "opening hours", "things to do", "places to visit",
    "must see", "must-see", "how much", "how far", "how long",
    "ما هي", "ما هو", "ما افضل", "ما اهم", "اماكن سياحيه",
    "افضل الاماكن", "اهم الاماكن",
    "اعرف عن", "عاوز اعرف", "عايز اعرف", "عاوزة اعرف", "ابغى اعرف",
    "اماكن اثريه", "اماكن أثرية", "معالم اثريه", "معالم أثرية",
}

_PLANNING_REQUEST_WORDS = {
    "plan", "itinerary", "schedule",
    "خطط", "خطه", "برنامج", "جدول",
}

_PLANNING_FIELD_WORDS = {
    "trip", "travel", "traveling", "travelling", "days", "day",
    "nights", "night", "budget", "travelers", "travellers",
    "traveler", "traveller", "hotel", "flight", "booking", "book",
    "vacation", "holiday", "honeymoon", "family",
    "رحله", "رحلتي", "سفر", "مسافر", "مسافره", "ميزانيه", "ميزانيتي",
    "فندق", "حجز", "احجز", "طيران", "ايام", "يوم", "ليله",
    "مسافرين", "افراد", "اشخاص", "نقطه", "البدايه", "تاريخ",
    "اسبوع", "أسبوع", "اسبوعين", "أسبوعين", "week", "weeks",
    "مارس", "ابريل", "مايو", "يونيو", "يوليو", "اغسطس", "سبتمبر",
    "اكتوبر", "نوفمبر", "ديسمبر", "يناير", "فبراير",
}

_PLANNING_PHRASES = {
    "want to go", "want to travel", "i'd like to", "travel to",
    "travelling to", "traveling to", "going to", "start from",
    "starting point", "for two", "for three", "for four", "for five",
    "اريد السفر", "اريد الذهاب", "اريد ان اذهب", "نفسي اروح",
    "عاوز اروح", "عايز اروح", "عاوز اسافر", "عايز اسافر",
    "ابدا من", "نقطه البدايه", "لمده", "a week", "one week",
}

_RECOMMENDATION_PHRASES = {
    "recommend", "recommendation", "suggest", "suggestion",
    "where should i", "where can i", "where do i",
    "what should i", "what can i do", "what can i visit",
    "what to visit", "what to see", "things to do", "places to visit",
    "best places", "good places", "somewhere", "quiet place",
    "family friendly", "suitable for children", "suitable for a family",
    "must see", "must-see", "away from crowds",
    "ترشح", "رشح", "اقترح", "اقتراح", "فين اروح", "أين أذهب", "اين اذهب",
    "أماكن سياحية", "اماكن سياحيه", "أفضل الأماكن", "افضل الاماكن",
    "ما الذي أفعله", "ماذا أفعل", "ماذا افعل",
}

# Standalone requests the planner cannot satisfy and the corpus has no data
# for. They must reach the knowledge path so it can name the gap, not start a
# trip questionnaire because a city name was mentioned.
_UNSUPPORTED_TRAVEL_REQUESTS = (
    "how do i get from", "how can i get from", "how to get from",
    "how do i get to", "how can i get to", "directions to",
    "directions from", "route from", "transport from", "public transport",
    "by taxi", "by metro", "by bus", "by train",
    "book a hotel", "book hotel", "reserve a hotel", "hotel booking",
    "hotel reservation", "find a hotel", "accommodation in",
    "ازاي اروح", "ازاي اوصل", "كيف اذهب", "كيف اوصل",
    "مواصلات", "الطريق من", "حجز فندق", "احجز فندق", "فندق",
)

# Tokens that mark a message as a real question/recommendation rather than a
# short answer to the assistant's last planning question. "تاريخ" and
# "أماكن سياحية" are deliberately absent: users answer the interests question
# with exactly those words.
_ANSWER_BLOCKER_TOKENS = {
    "what", "where", "when", "why", "how", "which", "who",
    "recommend", "recommendation", "suggest", "suggestion", "best", "top",
    "famous", "visa", "weather", "safe", "safety", "cost", "price", "prices",
    "ticket", "tickets", "currency", "transport", "information", "info",
    "hours", "fee", "fees",
    "ما", "ماذا", "متي", "اين", "فين", "لماذا", "كيف", "هل", "ايه", "إيه", "اي",
    "كام", "كم", "رشح", "رشحلي", "اقترح", "اقتراح", "افضل", "أفضل", "اهم", "أهم",
    "معلومات", "فيزا", "تاشيره", "طقس", "امن", "امان", "اسعار", "سعر",
    "تذكره", "تذاكر", "مواعيد", "عمله", "مواصلات", "مسافه",
}


def _looks_like_pending_answer(text: str, raw_text: str) -> bool:
    """A short reply to the assistant's last trip question is that answer.

    Without this, replying "أماكن سياحية" or "5" to "what are you interested in
    / how many travellers?" was classified as a knowledge question or dropped
    entirely during an LLM outage, so the plan never progressed.
    """
    if "?" in raw_text or "؟" in raw_text:
        return False
    tokens = re.findall(r"[a-z]+|[\u0600-\u06FF]+", text)
    if not tokens:
        # A bare number or ISO date is an answer, not a topic.
        return bool(re.search(r"\d", text))
    if len(tokens) > 5:
        return False
    expanded = set(tokens)
    expanded |= {
        token[2:]
        for token in tokens
        if token.startswith("ال") and len(token) > 2
    }
    return not (expanded & _ANSWER_BLOCKER_TOKENS)

_MONTHS_IN = re.compile(
    r"\bin (january|february|march|april|may|june|july|august|"
    r"september|october|november|december)\b"
)
_ISO_DATE = re.compile(r"\b\d{4}-\d{2}-\d{2}\b")
_EN_DAYS = re.compile(r"\b\d+\s*(days?|nights?)\b")
_AR_DAYS = re.compile(r"\d+\s*(ايام|يوم|ليله)")


def _fallback_text(value: Any) -> str:
    """Lowercase, normalize Arabic letters, and drop diacritics/tatweel."""
    return _ARABIC_DIACRITICS.sub("", normalize_name(normalize_franco(value))).strip(
        " .!?,;:'\"؟،"
    )


def _small_talk_reply(lang: str, text: str) -> str | None:
    """A real reply for greetings/thanks/goodbyes when the model is down."""
    normalized = _fallback_text(text)
    if not normalized:
        return t(lang, "fallback_help")
    if normalized in _THANKS_PHRASES:
        return t(lang, "fallback_thanks")
    if normalized in _GOODBYE_PHRASES:
        return t(lang, "fallback_goodbye")
    if normalized in _GREETING_PHRASES:
        return t(lang, "fallback_greeting")
    # Short greetings with an added word ("hello there", "أهلاً بيك") are still
    # greetings; a full travel question is not.
    tokens = set(re.findall(r"[a-z]+|[\u0600-\u06FF]+", normalized))
    if len(tokens) <= 3 and tokens & _GREETING_PHRASES:
        return t(lang, "fallback_greeting")
    if len(tokens) <= 3 and tokens & _THANKS_PHRASES:
        return t(lang, "fallback_thanks")
    if len(tokens) <= 3 and tokens & _GOODBYE_PHRASES:
        return t(lang, "fallback_goodbye")
    return None


def _fallback_token_variants(text: str) -> set[str]:
    """Tokens plus the forms with Arabic articles/conjunctions stripped.

    A follow-up such as "والأسعار؟" (and the prices?) is one token; without the
    "وال" prefix it never matched the knowledge word "اسعار", so an outage
    answered it with the generic help message.
    """
    tokens = set(re.findall(r"[a-z]+|[\u0600-\u06FF]+", text))
    variants = set(tokens)
    for token in tokens:
        for prefix in ("وال", "بال", "كال", "فال", "لل", "ال"):
            if token.startswith(prefix) and len(token) - len(prefix) >= 3:
                variants.add(token[len(prefix):])
                break
        else:
            if token.startswith("و") and len(token) - 1 >= 3:
                variants.add(token[1:])
    return variants


def _fallback_scores(text: str, original: str | None = None) -> tuple[int, int]:
    tokens = _fallback_token_variants(text)
    knowledge = sum(1 for word in _KNOWLEDGE_WORDS if word in tokens)
    knowledge += sum(1 for phrase in _KNOWLEDGE_PHRASES if phrase in text)
    # `_fallback_text` strips trailing punctuation, so check the raw message:
    # a bare "?"/"؟" is still a question.
    if "?" in (original or text) or "؟" in (original or text):
        knowledge += 1

    planning = 3 * sum(1 for word in _PLANNING_REQUEST_WORDS if word in tokens)
    planning += sum(1 for word in _PLANNING_FIELD_WORDS if word in tokens)
    planning += sum(1 for phrase in _PLANNING_PHRASES if phrase in text)
    if _ISO_DATE.search(text):
        planning += 2
    if _EN_DAYS.search(text) or _AR_DAYS.search(text):
        planning += 2
    if _MONTHS_IN.search(text):
        planning += 1
    return knowledge, planning


def _fallback_route(
    latest_text: str,
    state: dict[str, Any] | None = None,
) -> tuple[str, dict[str, Any], str | None]:
    """Deterministic best-effort routing when the LLM is unavailable.

    The LLM normally classifies intent. When it cannot, defaulting every
    message to "plan" turns simple recommendations into trip questionnaires.
    This lightweight classifier keeps recommendations on the RAG path and
    planning requests on the planning path; anything ambiguous ends with a
    safe "temporarily unavailable" reply instead of a fabricated plan.
    """
    text = _fallback_text(latest_text)
    if not text:
        return "end", {}, None

    knowledge, planning = _fallback_scores(text, latest_text)
    state = state or {}

    # A short reply to the assistant's last planning question is an answer.
    if isinstance(state.get("pending_clarification"), dict):
        if knowledge == 0 and planning < 3:
            return "plan", {}, None

    if text in _FALLBACK_SMALL_TALK:
        return "end", {}, None
    if state.get("missing_information") and _looks_like_pending_answer(text, latest_text):
        return "plan", {}, None

    # Explicit planning facts are stronger evidence than a stray knowledge
    # word. "عاوز اسبوع ... مصر كلها" contains "معالم/سياحية" (knowledge words)
    # but states a duration and a destination, so it is a trip request. Without
    # this, an LLM outage routed it to the guide and produced no plan at all.
    deterministic_updates = extract_trip_updates(latest_text)
    planning_fact = any(
        deterministic_updates.get(field) is not None
        for field in (
            "duration_days",
            "start_date",
            "budget_amount",
            "traveler_count",
            "children_count",
            "nationality",
            "starting_point",
        )
    )
    # A planning verb plus a concrete trip fact ("Plan 3 days in Luxor for 2
    # travelers and include the must-see sights") is a plan request even when
    # it also contains recommendation wording ("must-see"). Checking
    # recommendations first answered that request with a guide excerpt and no
    # plan at all whenever the model was rate-limited.
    if planning_fact and any(
        word in _fallback_token_variants(text) for word in _PLANNING_REQUEST_WORDS
    ):
        return "plan", {}, None
    if _looks_like_recommendation(text):
        return "rag", {}, latest_text.strip() or None
    if planning_fact:
        return "plan", {}, None
    if (
        # "Remove Luxor" / "replace Aswan with Cairo" edits the destination
        # slots. A knowledge question that merely names a country ("do I need
        # a visa for Egypt?") also extracts a destination, so it only counts
        # when the message has no knowledge wording.
        deterministic_updates.get("destination_op") in ("remove", "replace")
        and knowledge == 0
    ):
        return "plan", {}, None
    if (
        has_revisable_plan(state)
        and deterministic_updates.get("cities")
        and any(signal in text for signal in _ADD_SIGNALS)
    ):
        # A bare "add Alexandria" names a new destination for an existing plan.
        return "plan", {}, None

    if planning > knowledge and planning > 0:
        return "plan", {}, None
    if knowledge > 0:
        return "rag", {}, latest_text.strip() or None
    if planning > 0:
        return "plan", {}, None
    return "end", {}, None


def _looks_like_recommendation(text: str) -> bool:
    normalized = _fallback_text(text)
    return any(phrase in normalized for phrase in _RECOMMENDATION_PHRASES)


def _looks_like_unsupported_travel_request(text: str) -> bool:
    normalized = _fallback_text(text)
    return any(phrase in normalized for phrase in _UNSUPPORTED_TRAVEL_REQUESTS)


def _without_edit_names(
    text: str,
    decision: OrchestratorDecision | None,
    extra_edits: dict[str, list[str]] | None = None,
) -> str:
    """Remove place names from an edit request before extracting preferences.

    "Remove the Egyptian Museum" is a request to drop one place, not a
    statement that the traveller is interested in museums. Leaving the name in
    the text made the deterministic extractor add an interest (and "Drop Cairo
    Tower" add a destination), which changed the place search on a revision.
    """
    names: list[str] = []
    if decision is not None:
        edits = decision.itinerary_edits
        names.extend([*(edits.add_places or []), *(edits.remove_places or [])])
    for values in (extra_edits or {}).values():
        names.extend(values or [])
    cleaned = text
    for name in sorted({str(n).strip() for n in names if str(n).strip()}, key=len, reverse=True):
        cleaned = re.sub(re.escape(name), " ", cleaned, flags=re.IGNORECASE)
    return cleaned


# Deterministic revision edits. The orchestrator normally asks the model for
# these, but when the model is rate-limited a plain "remove the museum" was
# routed as a new planning request and the place name became an interest.
_REMOVE_SIGNALS = (
    "احذف", "حذف", "شيل", "ازال", "إزالة", "امسح", "الغي", "بدون",
    "remove", "delete", "drop", "exclude", "take out", "without",
)
_ADD_SIGNALS = (
    "اضف", "أضف", "ضيف", "زود", "add", "include", "also visit",
)
_EDIT_STOPWORDS = (
    "من الخطه", "من الخطة", "من الرحله", "من الرحلة", "من البرنامج",
    "من الجدول", "من خطتي", "من خطتى", "from the plan", "from my plan",
    "from the itinerary", "from the trip", "please",
    "للخطه", "للخطة", "لخطتي", "لخطتى", "في الخطه", "في الخطة",
    "على الخطه", "على الخطة", "الى الخطه", "إلى الخطة", "للرحله", "للرحلة",
    "لرحلتي", "في الرحله", "في الرحلة",
    "to the plan", "to my plan", "to the itinerary", "to the trip",
)
_NON_PLACE_TOKENS = {
    "ايام", "يوم", "ليالي", "ليله", "ميزانيه", "فنادق", "فندق", "مطاعم",
    "مطعم", "متاحف", "متحف", "معابد", "معبد", "اماكن", "مكان", "انشطه",
    "نشاط", "رحله", "برنامج", "خطه", "تخطيط", "مدينه", "days", "day",
    "nights", "night", "budget", "hotels", "hotel", "restaurants",
    "restaurant", "museums", "museum", "temples", "temple", "places",
    "place", "activities", "activity", "trip", "plan",
}
_ARABIC_TOKEN_PREFIXES = ("وال", "بال", "كال", "فال", "لل", "ال")


def _looks_like_place_phrase(phrase: str) -> bool:
    """Reject generic trip words ("add a day", "without museums")."""
    tokens = re.findall(r"[a-z]+|[\u0621-\u064A]+", _fallback_text(phrase))
    meaningful = []
    for token in tokens:
        for prefix in _ARABIC_TOKEN_PREFIXES:
            if token.startswith(prefix) and len(token) - len(prefix) >= 3:
                token = token[len(prefix):]
                break
        if len(token) >= 3:
            meaningful.append(token)
    return bool(meaningful) and not all(
        token in _NON_PLACE_TOKENS for token in meaningful
    )


def _edit_phrase(text: str, signals: tuple[str, ...]) -> str:
    normalized = _fallback_text(text)
    for signal in sorted(signals, key=len, reverse=True):
        signal_text = _fallback_text(signal)
        index = normalized.find(signal_text)
        if index < 0:
            continue
        phrase = normalized[index + len(signal_text):].strip(" .!?,;:'\"؟،")
        for stop in _EDIT_STOPWORDS:
            # Both sides are normalized the same way, so "الخطة" and "الخطه"
            # (or "أضف" and "اضف") still match.
            phrase = phrase.replace(_fallback_text(stop), " ")
        phrase = " ".join(phrase.split())
        return phrase
    return ""


def _match_plan_alias(phrase: str, plan_places: list[dict[str, str]]) -> list[dict[str, str]]:
    needle = normalize_name(phrase)
    if needle.startswith("the "):
        needle = needle[4:]
    if not needle:
        return []
    matches: dict[str, dict[str, str]] = {}
    for place in plan_places:
        for alias in (place.get("name"), place.get("name_ar")):
            candidate = normalize_name(alias)
            if not candidate:
                continue
            if (
                candidate == needle
                or candidate.startswith(needle + " ")
                or needle.startswith(candidate + " ")
                or (len(needle) >= 4 and needle in candidate)
            ):
                matches[place["id"]] = place
                break
    return list(matches.values())


def _is_city_name(value: str) -> bool:
    """True when the whole phrase is one of a city's own names or aliases."""
    record = resolve_city(value)
    if record is None:
        return False
    target = normalize_name(value)
    candidates = {
        normalize_name(record.name),
        normalize_name(record.name_ar or ""),
        *(normalize_name(alias) for alias in record.aliases),
    }
    return target in candidates


def _deterministic_itinerary_edits(
    state: dict[str, Any],
    text: str,
) -> dict[str, list[str]]:
    """Read add/remove-place requests without depending on the model."""
    if not has_revisable_plan(state):
        return {}
    normalized = _fallback_text(text)
    remove = any(signal in normalized for signal in _REMOVE_SIGNALS)
    add = any(signal in normalized for signal in _ADD_SIGNALS)
    if not remove and not add:
        return {}

    plan_places = plan_place_aliases(state)
    plan_names = {
        normalize_name(alias)
        for place in plan_places
        for alias in (place.get("name"), place.get("name_ar"))
        if alias
    }
    edits: dict[str, list[str]] = {}
    edited_phrases: list[str] = []

    if remove:
        phrase = _edit_phrase(text, _REMOVE_SIGNALS)
        if _is_city_name(phrase):
            # "Remove Sharm El-Sheikh from the plan" changes the city slots,
            # not one place. Leave the phrase in the text so the destination
            # extractor can turn it into a city removal.
            return {}
        matches = _match_plan_alias(phrase, plan_places)
        if len(matches) == 1:
            edits["remove_places"] = [matches[0]["name"]]
            if phrase:
                edited_phrases.append(phrase)
        elif not matches and _looks_like_place_phrase(phrase):
            # Let the revision stage say the place is not in the plan instead
            # of turning the name into a new interest.
            edits["remove_places"] = [phrase]
            edited_phrases.append(phrase)

    if add:
        phrase = _edit_phrase(text, _ADD_SIGNALS)
        if _is_city_name(phrase):
            return {}
        matches = _match_plan_alias(phrase, plan_places)
        if len(matches) == 1:
            if normalize_name(matches[0]["name"]) not in plan_names:
                edits["add_places"] = [matches[0]["name"]]
                if phrase:
                    edited_phrases.append(phrase)
        elif not matches and _looks_like_place_phrase(phrase):
            edits["add_places"] = [phrase]
            edited_phrases.append(phrase)

    if edited_phrases:
        # The user's own phrase (not only the canonical plan name) must also be
        # removed before preference extraction; "المتحف المصري" is a prefix of
        # "المتحف المصري بالتحرير" and would otherwise become "museums".
        edits["_edited_phrases"] = list(dict.fromkeys(edited_phrases))
    return edits


def _normalize_decision(
    decision: OrchestratorDecision | None,
    latest_text: str,
    state: dict[str, Any] | None = None,
    extra_edits: dict[str, list[str]] | None = None,
) -> tuple[str, dict[str, Any], str | None]:
    """Deterministically reconcile intent, trip updates, and knowledge question."""
    state = state or {}
    # Explicit details are extracted twice: once by the LLM above, and once
    # deterministically here. The LLM wins when both see the same field, but
    # the deterministic pass keeps planning usable when the LLM is unavailable
    # or misses a value that is plainly written in the message.
    deterministic_updates = extract_trip_updates(
        _without_edit_names(latest_text, decision, extra_edits),
        existing=state.get("trip_requirements"),
        missing=state.get("missing_information"),
    )

    if decision is None:
        intent, _updates, question = _fallback_route(latest_text, state)
        # RAG consumes only the question; returning extracted values there made
        # "Recommend places in Cairo" look like a planning request downstream.
        return intent, (deterministic_updates if intent != "rag" else {}), question

    intent = decision.intent
    llm_updates = decision.trip_updates.model_dump(exclude_none=True)
    # "Remove the Egyptian Museum" names a place, not a new interest. When the
    # message is a deterministic place edit and the cleaned text contains no
    # explicit interest, ignore an interest the model inferred from the name.
    if extra_edits and (
        extra_edits.get("remove_places") or extra_edits.get("add_places")
    ):
        # The revision stage applies add/remove names itself, so a model-written
        # must-visit for the same place only creates a duplicate (often in the
        # other language: "Egyptian Museum" next to "المتحف المصري"); drop it.
        llm_updates.pop("must_visit_places", None)
        if "interests" not in deterministic_updates:
            llm_updates.pop("interests", None)
    trip_updates = {**deterministic_updates, **llm_updates}
    # "All places" / "tourist attractions" / "معالم" is explicitly no preference.
    # The model sometimes turns it into a literal category ("sightseeing"),
    # which then filters the search and finds nothing. The user's own wording
    # (deterministic extraction) wins.
    if "interests" in deterministic_updates and not deterministic_updates["interests"]:
        trip_updates["interests"] = []
    # The model tends to keep only one city from "Luxor and Aswan". The
    # deterministic pass sees every named city, so a multi-city destination
    # wins; otherwise half of the requested trip silently disappears.
    deterministic_destination = deterministic_updates.get("destination")
    if isinstance(deterministic_destination, str) and (
        "," in deterministic_destination
        or is_country_destination(deterministic_destination)
    ):
        trip_updates["destination"] = deterministic_destination
    # A date parsed from the user's own words is more trustworthy than one the
    # model guessed. In particular, the model sometimes resolves "12 December"
    # to a past year; never let that override the explicit value.
    if deterministic_updates.get("start_date"):
        trip_updates["start_date"] = deterministic_updates["start_date"]
    question = (decision.knowledge_question or "").strip() or None

    if trip_updates:
        # A destination or an interest mentioned inside a knowledge question
        # ("recommend places in Cairo") is not by itself a request to build an
        # itinerary. Only a real planning field upgrades an explicit RAG intent.
        planning_fields = set(trip_updates) - {
            "destination",
            "cities",
            "destination_op",
            "destination_scope",
            "interests",
            "must_visit_places",
        }
        if intent == "rag" and planning_fields:
            intent = "plan"
    # A short answer to the assistant's own last planning question is that
    # answer, even when the model calls it a knowledge question. "أماكن سياحية"
    # answering "what are you interested in?" was routed to RAG, so the pending
    # trip was dropped and the user got an unrelated guide excerpt instead of
    # the requested plan.
    if (
        intent == "rag"
        and state.get("missing_information")
        and _looks_like_pending_answer(_fallback_text(latest_text), latest_text)
    ):
        intent = "plan"
        # The text is the answer itself, not a separate knowledge question.
        question = None
    if intent == "rag" and question is None:
        question = latest_text
    if intent == "end":
        question = None
    if intent == "rag":
        # RAG consumes only the question plus explicitly LLM-extracted context.
        # Deterministic extraction is a planning aid and must not attach a city
        # from a knowledge question ("Is Luxor safe?") to future turns.
        trip_updates = dict(llm_updates)
    return intent, trip_updates, question


def _itinerary_edits(decision: OrchestratorDecision | None) -> dict[str, list[str]]:
    """Keep only non-empty, stripped place names for each edit kind."""
    if decision is None:
        return {}
    edits: dict[str, list[str]] = {}
    for key, names in decision.itinerary_edits.model_dump().items():
        cleaned = [str(name).strip() for name in names or [] if str(name).strip()]
        if cleaned:
            edits[key] = cleaned
    return edits


# Fields that represent an actual planning change. Destination/interests alone
# are routinely extracted from a recommendation question and are not a request
# to build or revise an itinerary.
_REAL_PLANNING_FIELDS = {
    "start_date",
    "duration_days",
    "traveler_count",
    "children_count",
    "budget_amount",
    "budget_currency",
    "starting_point",
    "nationality",
}


def _has_planning_request(text: str) -> bool:
    """True when the message explicitly asks to build or revise an itinerary."""
    normalized = _fallback_text(text)
    tokens = set(re.findall(r"[a-z]+|[\u0600-\u06FF]+", normalized))
    if tokens & _PLANNING_REQUEST_WORDS:
        return True
    return any(phrase in normalized for phrase in _PLANNING_PHRASES)

_CHANGE_SIGNALS = {
    "add", "remove", "delete", "change", "update", "replace", "make",
    "cheaper", "expensive", "increase", "decrease", "reduce", "extend",
    "shorten", "cancel",
    "اضف", "اضافه", "احذف", "حذف", "غير", "تغيير", "عدل", "تعديل",
    "اجعل", "ارخص", "اغلى", "قلل", "زيد", "مدد", "قصر", "الغي",
}


def _has_concrete_planning_work(
    trip_updates: dict[str, Any] | None,
    edits: dict[str, list[str]] | None,
) -> bool:
    """True when the turn actually changes a trip requirement or itinerary."""
    updates = trip_updates or {}
    if any(updates.get(field) is not None for field in _REAL_PLANNING_FIELDS):
        return True
    edits = edits or {}
    return any(edits.get(key) for key in ("add_places", "remove_places"))


def _looks_like_standalone_knowledge(text: str) -> bool:
    """A recommendation/factual question with no plan-change signal."""
    normalized = _fallback_text(text)
    tokens = set(re.findall(r"[a-z]+|[\u0600-\u06FF]+", normalized))
    if tokens & _CHANGE_SIGNALS:
        return False
    knowledge, planning = _fallback_scores(normalized)
    return knowledge > 0 and planning == 0


# Answer words for the "add to current plan or start a new one?" question.
_SCOPE_ADD_WORDS = {
    "add", "include", "merge", "also", "too", "both",
    "أضف", "اضف", "ضيف", "ضيفي", "أضيف", "اضيف", "شامل", "كمان",
    "أيضا", "ايضا", "بردو", "برضو",
}
_SCOPE_NEW_PHRASES = (
    "new plan", "new trip", "fresh", "start over", "start a new", "reset",
    "خطة جديدة", "خطه جديده", "خطة جديده", "خطه جديدة", "رحلة جديدة",
    "رحله جديده", "من الأول", "من الاول", "خطة من جديد", "خطه من جديد",
)


def _scope_new_cities(state: dict[str, Any], trip_updates: dict[str, Any]) -> list[str]:
    """Cities named this turn that are not already in the stored plan."""
    current = state.get("trip_requirements") or {}
    current_cities = [str(city) for city in current.get("cities") or [] if str(city).strip()]
    if not current_cities and current.get("destination"):
        current_cities = [
            part.strip()
            for part in str(current["destination"]).split(",")
            if part.strip()
        ]
    requested = [str(city) for city in trip_updates.get("cities") or [] if str(city).strip()]
    if not requested and isinstance(trip_updates.get("destination"), str):
        requested = [
            part.strip()
            for part in trip_updates["destination"].split(",")
            if part.strip()
        ]
    if not requested:
        return []
    current_keys = {normalize_name(city) for city in current_cities}
    return [city for city in requested if normalize_name(city) not in current_keys]


def _scope_answer_wants_add(text: str) -> bool:
    normalized = _fallback_text(text)
    if any(phrase in normalized for phrase in _SCOPE_NEW_PHRASES):
        return False
    # Arabic attaches pronouns and conjunctions to the verb ("أضفها", "وضيف"),
    # so a whole-token test misses the common short answers.
    if any(
        word in normalized
        for word in (
            "أضف", "اضف", "ضيف", "أضيف", "اضيف", "شامل", "كمان",
            "أيضا", "ايضا", "بردو", "برضو",
        )
    ):
        return True
    tokens = set(re.findall(r"[a-z]+|[\u0600-\u06FF]+", normalized))
    return bool(tokens & _SCOPE_ADD_WORDS)


def _looks_like_new_plan_request(text: str) -> bool:
    normalized = _fallback_text(text)
    return any(phrase in normalized for phrase in _SCOPE_NEW_PHRASES)


# "Give me the plan" / "show my plan" is a request to display what already
# exists, not a request to change it. Asking "what would you like to change?"
# here was a dead end: the user had already asked for the plan.
_PLAN_SHOW_PHRASES = (
    "اديني خطه", "اديني خطة", "اديني الخطة", "اديني الخطه",
    "عايز الخطة", "عاوز الخطة", "عايز الخطه", "عاوز الخطه",
    "وريني الخطة", "وريني الخطه", "اعرض الخطة", "اعرض الخطه",
    "الخطة بتاعتي", "الخطه بتاعتي", "خطتي", "خططتي", "الجدول",
    "show me the plan", "show me my plan", "show the plan", "show my plan",
    "display the plan", "display my plan", "my plan", "current plan",
    "refresh the plan", "refresh my plan", "what is my plan",
    "what's my plan", "show me my itinerary",
)


def _asks_to_show_plan(text: str) -> bool:
    normalized = _fallback_text(text)
    return any(phrase in normalized for phrase in _PLAN_SHOW_PHRASES)


def _asks_for_change(text: str) -> bool:
    normalized = _fallback_text(text)
    tokens = set(re.findall(r"[a-z]+|[\u0600-\u06FF]+", normalized))
    return bool(tokens & _CHANGE_SIGNALS) or any(
        phrase in normalized for phrase in ("make it", "change it", "update it")
    )


def _generate_response(messages: Any, groq_client: Any, lang: str = "en") -> str | None:
    if groq_client is None:
        return None

    try:
        reply = ask(
            system_prompt=_RESPONSE_SYSTEM_PROMPT + "\n" + llm_language_instruction(lang),
            user_message=json.dumps({"recent_messages": _recent_conversation(messages)}, ensure_ascii=False),
            max_tokens=200,
            groq_client=groq_client,
            verbose=False,
        )
        if isinstance(reply, str) and reply.strip():
            return reply.strip()
    except Exception as exc:
        logger.warning("Orchestrator response generation failed (%s).", exc)
    return None


def _turn_result(
    workflow_type: str,
    trip_updates: dict[str, Any] | None = None,
    knowledge_question: str | None = None,
    response: str | None = None,
    itinerary_edits: dict[str, list[str]] | None = None,
    clarification_prompt: str | None = None,
    show_current_plan: bool = False,
    force_places_rerun: bool = False,
    pending_clarification: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Return the routing decision and reset every per-turn output."""
    result: dict[str, Any] = {}
    if workflow_type in ("plan", "revise"):
        # Planning consumes the pending question; a stage that asks again
        # records a fresh one. RAG, small talk, and "clarify" turns keep it.
        result["pending_clarification"] = None
    if pending_clarification is not None:
        result["pending_clarification"] = pending_clarification
    if workflow_type == "clarify":
        result["requires_user_input"] = True
    return {
        "workflow_type": workflow_type,
        "trip_updates": trip_updates or {},
        "itinerary_edits": itinerary_edits or {},
        "knowledge_question": knowledge_question,
        "knowledge_answer": None,
        "clarification_prompt": clarification_prompt,
        "requires_user_input": False,
        "response": response,
        "show_current_plan": show_current_plan,
        "force_places_rerun": force_places_rerun,
        "destination_warnings": [],
        **result,
    }


def _strip(text: Any) -> str:
    return normalize_name(str(text or "")).strip(" .!?,;:'\"؟،")


def _separate_question(question: str | None, fragments: list[str]) -> str | None:
    """Drop a 'knowledge question' that is really the clarification answer."""
    normalized = _strip(question)
    if not normalized:
        return None
    for fragment in fragments:
        candidate = _strip(fragment)
        if candidate and (normalized == candidate or normalized in candidate):
            return None
    return question


def _resolve_pending(
    state: dict[str, Any],
    decision: OrchestratorDecision | None,
    latest_text: str,
) -> dict[str, Any] | None:
    """Resolve the latest message against the pending planning question.

    Returns None when the message does not answer it (normal routing applies),
    {"ask": question} when the answer is ambiguous, or the planning updates the
    answer implies. Option matching is deterministic, so it does not depend on
    the LLM classifying a short fragment correctly.
    """
    pending = state.get("pending_clarification")
    if not isinstance(pending, dict):
        return None
    answer = ((decision.clarification_answer if decision is not None else None) or "").strip() or None
    requests = [request for request in pending.get("requests") or [] if request.get("options")]

    if pending.get("kind") != "choice" or not requests:
        # Free-form details or confirmations: rely on the LLM's explicit
        # `clarification_answer` (its trip updates carry the values).
        return {"fragments": [answer, latest_text]} if answer else None

    options = [name for request in requests for name in request["options"]]
    fragments = [answer, latest_text, *options]
    chosen: list[str] = []
    unanswered: list[str] = []
    ambiguous: list[str] = []
    for request in requests:
        match = (
            match_option(answer, request["options"])
            if answer
            # Without the LLM's answer, only a fragment of an option counts.
            else match_option(latest_text, request["options"], fragment_only=True)
        )
        if isinstance(match, str):
            chosen.append(match)
        else:
            unanswered.append(request["requested_name"])
            ambiguous.extend(match or [])

    lang = state_language(state)
    if not chosen:
        if ambiguous:
            return {
                "fragments": fragments,
                "ask": t(lang, "choice_which", options=join_choices(lang, list(dict.fromkeys(ambiguous)))),
            }
        if answer:
            # The user meant to answer but matched no option: ask again.
            return {"fragments": fragments, "ask": pending.get("question") or state.get("response")}
        return None

    if pending.get("target") == "remove_places":
        return {"fragments": fragments, "itinerary_edits": {"remove_places": chosen}}

    # Add the chosen places; re-add unanswered requests so they are asked again.
    must_visit = list((state.get("trip_requirements") or {}).get("must_visit_places") or [])
    for name in [*chosen, *unanswered]:
        if all(_strip(name) != _strip(existing) for existing in must_visit):
            must_visit.append(name)
    return {"fragments": fragments, "trip_updates": {"must_visit_places": must_visit}}


def create_orchestrator_agent(groq_client: Any):
    def orchestrator_agent(state: dict[str, Any]) -> dict[str, Any]:
        # A revision interrupted by an unexpected crash must not leave a
        # half-updated plan behind: restore its snapshot before this turn.
        recovered = restore_interrupted_revision(state)
        # One reply language per turn: the latest message's, else the
        # conversation's (so "نعم" or "5" keep Arabic), else English.
        lang = resolve_language(
            _latest_user_text(state.get("messages", [])),
            state.get("response_language"),
        )
        state = {**state, **recovered, "response_language": lang}
        return {**recovered, **_route_turn(state, groq_client), "response_language": lang}

    return orchestrator_agent


def _route_turn(state: dict[str, Any], groq_client: Any) -> dict[str, Any]:
    messages = state.get("messages", [])
    latest_text = _latest_user_text(messages)

    if not latest_text:
        reply = _generate_response(messages, groq_client, state_language(state))
        if reply:
            return _turn_result("end", response=reply)
        return _turn_result("end", response=t(state_language(state), "fallback_help"))

    # "Add these cities to my plan, or start a new plan for them?" The answer
    # is read deterministically; an answer with no explicit choice defaults to
    # a new plan for the named cities, as decided in the product rules.
    pending = state.get("pending_clarification")
    if isinstance(pending, dict) and pending.get("kind") == "plan_scope":
        updates = dict(pending.get("trip_updates") or {})
        current = state.get("trip_requirements") or {}
        if _scope_answer_wants_add(latest_text) and current.get("cities"):
            updates["destination_op"] = "merge"
        else:
            updates["destination_op"] = "replace"
        return _turn_result("plan", updates)

    deterministic_edits = _deterministic_itinerary_edits(state, latest_text)
    decision = _interpret(state, groq_client)
    intent, trip_updates, question = _normalize_decision(
        decision, latest_text, state, deterministic_edits
    )
    # A short reply to the assistant's last trip question ("أماكن سياحية",
    # "5") must reach the collector; it is not a standalone recommendation even
    # though it contains a recommendation phrase.
    answered_pending_question = bool(
        state.get("missing_information")
        and _looks_like_pending_answer(_fallback_text(latest_text), latest_text)
    )
    edits = _itinerary_edits(decision)
    for key, names in deterministic_edits.items():
        if key.startswith("_"):
            continue
        edits[key] = list(dict.fromkeys([*edits.get(key, []), *names]))
    # A city in "all places in Luxor and Aswan" is a destination, not a place
    # to add. The model sometimes puts the city name in add_places, which then
    # becomes a bogus must-visit.
    if edits:
        # A city is a destination, not a place. "شيل شرم الشيخ من الخطة" is a
        # city removal, but the deterministic place matcher may otherwise
        # match one of that city's plan places by its city alias. Compare the
        # whole name against the city's own names only, so "Cairo Tower" (a
        # real place) is not mistaken for "Cairo".
        for key in ("add_places", "remove_places"):
            if edits.get(key):
                edits[key] = [name for name in edits[key] if not _is_city_name(name)]
    clarification = (
        (decision.clarification_question or "").strip() or None
        if decision is not None
        else None
    )
    # An explicit multi-city destination is unambiguous, even when the model
    # asks which places to add. "عاوز الخطه يبقى فيها كل اماكن الاقصر و اسوان"
    # was answered with "which Aswan places?" instead of revising the plan.
    deterministic_destination = extract_trip_updates(
        _without_edit_names(latest_text, decision, deterministic_edits)
    ).get("destination")
    if clarification and isinstance(deterministic_destination, str) and (
        "," in deterministic_destination
        or is_country_destination(deterministic_destination)
    ):
        clarification = None

    # A reply to the pending planning question continues planning; only a
    # separate factual question may go to RAG. `match_option(fragment_only=True)`
    # already refuses a whole question that merely mentions an option.
    resolution = _resolve_pending(state, decision, latest_text)
    resolved_pending = False
    if resolution is not None:
        question = _separate_question(question, resolution["fragments"])
        if "ask" in resolution:
            return _turn_result("clarify", knowledge_question=question, clarification_prompt=resolution["ask"])
        intent = "plan"
        resolved_pending = True
        clarification = None  # the pending question was answered
        trip_updates = {**trip_updates, **resolution.get("trip_updates", {})}
        for key, names in resolution.get("itinerary_edits", {}).items():
            edits[key] = list(dict.fromkeys([*edits.get(key, []), *names]))

    if edits:
        intent = "plan"

    # A planning request that names cities outside the current plan is
    # ambiguous: adding them to the existing trip and starting a new trip are
    # both plausible. Ask one short question instead of silently replacing the
    # plan (the old bug) or silently answering with RAG. An explicit "add" or
    # "new plan" word skips the question. The city names are read
    # deterministically, because a fallback router may classify the mixed
    # "tell me about X and plan Y" turn as knowledge.
    scope_updates = dict(trip_updates)
    if not scope_updates.get("cities"):
        scope_updates.update(
            {
                key: value
                for key, value in extract_trip_updates(
                    _without_edit_names(latest_text, decision, deterministic_edits)
                ).items()
                if key not in scope_updates
            }
        )
    new_cities = _scope_new_cities(state, scope_updates)
    # An explicit "new plan" request must start from the named cities instead
    # of merging them into the old trip; the old plan stays retrievable.
    if new_cities and has_revisable_plan(state) and _looks_like_new_plan_request(latest_text):
        scope_updates["destination_op"] = "replace"
        trip_updates = {
            **scope_updates,
            **trip_updates,
            "destination_op": "replace",
        }
    if (
        new_cities
        and has_revisable_plan(state)
        and not resolved_pending
        and _has_planning_request(latest_text)
        and not _looks_like_new_plan_request(latest_text)
    ):
        scope_tokens = set(re.findall(r"[a-z]+|[\u0600-\u06FF]+", _fallback_text(latest_text)))
        if not (scope_tokens & _CHANGE_SIGNALS):
            lang = state_language(state)
            cities_text = join_choices(
                lang, [localize_city(lang, city) for city in new_cities]
            )
            question = t(lang, "plan_scope_question", cities=cities_text)
            return _turn_result(
                "clarify",
                clarification_prompt=question,
                pending_clarification={
                    "kind": "plan_scope",
                    "question": question,
                    "cities": new_cities,
                    "trip_updates": scope_updates,
                },
            )

    # "What places/activities are in city X?" is answered from the active DB
    # rows, not from text retrieval: the list must be complete and the Arabic
    # names must be correct. A planning request in the same turn skips this.
    if not _has_planning_request(latest_text):
        overview_lang = state_language(state)
        overview = build_places_overview(latest_text, overview_lang)
        if overview:
            return _turn_result("end", response=overview)

    # A standalone recommendation/knowledge question must not drag an old plan
    # into this turn or turn into a trip questionnaire. The model may misclassify
    # "somewhere historical for children" as a planning request; only an
    # explicit plan/itinerary request, a concrete planning field, or an answer
    # to a pending question should start the collector. An accepted answer to a
    # pending planning question is excluded: that turn must still plan.
    if (
        intent == "plan"
        and not resolved_pending
        and not answered_pending_question
        and not edits
        and not _has_planning_request(latest_text)
    ):
        recommendation = _looks_like_recommendation(latest_text)
        knowledge_only = (
            _looks_like_standalone_knowledge(latest_text)
            and not _has_concrete_planning_work(trip_updates, edits)
        )
        unsupported_request = _looks_like_unsupported_travel_request(latest_text)
        if recommendation or knowledge_only or unsupported_request:
            return _turn_result("rag", {}, question or latest_text)

    # Changing an existing plan is a revision, not a new trip.
    if has_revisable_plan(state) and (intent == "plan" or clarification):
        lang = state_language(state)
        wants_current_plan = _asks_to_show_plan(latest_text) and not _asks_for_change(
            latest_text
        )
        all_places_scope = asks_for_all_places(latest_text)
        if all_places_scope:
            # "The plan should have all places in Luxor and Aswan" is a
            # scope change, not a list of specific additions. Models sometimes
            # invent names here ("Unicorn Island"); clearing interests and
            # rerunning the places stage is the deterministic interpretation.
            edits.pop("add_places", None)
        changed = changed_requirements(state.get("trip_requirements"), trip_updates)
        place_edits = any(
            edits.get(key) for key in ("add_places", "remove_places")
        )
        # City slots are internal bookkeeping, so `changed_requirements` skips
        # them. An explicit "remove X from the plan" is still a real change.
        city_slot_change = bool(trip_updates.get("cities")) and trip_updates.get(
            "destination_op"
        ) in ("remove", "replace")
        if clarification and not (wants_current_plan or all_places_scope):
            # Ambiguous or unsupported change: ask, and change nothing.
            return _turn_result("revise", knowledge_question=question, clarification_prompt=clarification)

        # "The plan should have all places in X and Y": clearing the interest
        # filter and rerunning the places stage is the actionable change, even
        # when the city list itself is unchanged.
        force_places = False
        if all_places_scope:
            trip_updates = {**trip_updates, "interests": []}
            force_places = True

        if not changed and not place_edits and not force_places and not city_slot_change:
            if _asks_for_change(latest_text) and not wants_current_plan:
                return _turn_result(
                    "revise",
                    knowledge_question=question,
                    clarification_prompt=t(lang, "revision_what_change"),
                )
            # "اديني خطة" with an existing plan: show it again instead of
            # asking what to change. This is also idempotent for a repeated
            # planning request that contains no new detail.
            return _turn_result(
                "revise",
                knowledge_question=question,
                show_current_plan=True,
            )
        return _turn_result(
            "revise",
            trip_updates,
            question,
            itinerary_edits=edits,
            force_places_rerun=force_places,
        )

    if intent == "end":
        lang = state_language(state)
        reply = _generate_response(messages, groq_client, lang)
        if reply:
            return _turn_result("end", response=reply)
        return _turn_result(
            "end",
            response=_small_talk_reply(lang, latest_text) or t(lang, "fallback_help"),
        )
    return _turn_result(intent, trip_updates, question)


__all__ = ["ItineraryEdits", "OrchestratorDecision", "create_orchestrator_agent"]
