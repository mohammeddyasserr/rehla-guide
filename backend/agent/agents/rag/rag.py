import logging
import re

from agent.i18n import llm_language_instruction, state_language, t
from agent.llm import ask
from agent.tools.rag_tool import rag_tool
from rag.diagnostics import log_debug
from rag.relevance import (
    document_heading,
    document_label,
    document_text,
    english_text,
    mentions_famous_place,
    place_match_score,
    query_topics,
    readable_content,
    section_of,
    unsupported_topic,
)
from rag.query_expansion import detect_query_cities

logger = logging.getLogger(__name__)

# The knowledge base has no records for these topics; when a question asks
# about one and retrieval cannot find it, the answer must name the gap.
_TOPIC_NAMES = {
    "visa": ("visas", "التأشيرات"),
    "weather": ("weather", "الطقس"),
    "safety": ("safety", "الأمان"),
    "restaurant": ("restaurants", "المطاعم"),
    "hotel": ("hotel bookings", "حجز الفنادق"),
    "transport": ("transport", "المواصلات"),
}


RAG_TOOLS_SCHEMA = [
    {
        "type": "function",
        "function": {
            "name": "rag_tool",
            "description": "Retrieve relevant travel knowledge for a user question.it use hybrid retrieval with both dense and sparse search.",
            "parameters": {
                "type": "object",
                "properties": {
                    "query": {
                        "type": "string",
                        "description": "A clear standalone search query.",
                    },
                    "top_k": {
                        "type": "integer",
                        "description": "Maximum number of documents to return.",
                        "default": 5,
                    },
                    "dense_top_k": {
                        "type": "integer",
                        "description": "Maximum number of documents to return from dense retrieval.",
                        "default": 5,
                    },
                    "sparse_top_k": {
                        "type": "integer",
                        "description": "Maximum number of documents to return from sparse retrieval.",
                        "default": 5,
                    },
                },
                "required": ["query"],
            },
        },
    }
]


RAG_SYSTEM_PROMPT = """
You are RehlaAI's travel knowledge assistant.

Answer the user's question using only the retrieved evidence included in this
prompt. The evidence is the only source you may use.

- Cover every part of the question, but do not pad the answer.
- Prefer specific names, durations, prices, and opening hours that appear in
  the evidence.
- Do not mention internal document IDs, scores, or retrieval details.
- If the evidence is insufficient for part of the question, say so clearly.
  Never invent facts, places, prices, dates, or sources.
- Use short paragraphs or bullet lists, with one place per bullet when listing
  several places.
- The latest question may be a short follow-up (for example "prices",
  "opening hours", "الأسعار", "المواعيد"); resolve it against the conversation
  history and the evidence.

When you answer in Arabic:
- Use the established Arabic names, not word-for-word translations of English names.
- If a source gives an Arabic name in parentheses, use that Arabic name.
- Keep an English name in parentheses only when it helps the reader.
- Glossary (use these exact forms): Necropolis = جبانة; Great Sphinx = أبو الهول;
  Great Pyramid = الهرم الأكبر; Step Pyramid = الهرم المدرج; Saqqara = سقارة;
  Dahshur = دهشور; Menkaure = منقرع; Khafre = خفرع; Khufu = خوفو;
  wonder = عجيبة; Fourth Dynasty = الأسرة الرابعة; Giza = الجيزة
  (never حلوان, which is a different city); complex = مجموعة.
""".strip()


def _message_text(message):
    if hasattr(message, "content"):
        return str(message.content)
    if isinstance(message, dict):
        return str(message.get("content", ""))
    return str(message)


def _message_role(message):
    role = getattr(message, "type", None)
    if role:
        return str(role)
    if isinstance(message, dict):
        return str(message.get("role") or "")
    return ""


# A follow-up such as "prices" or "الأسعار" has no topic of its own. Retrieving
# on the raw text returned documents about unrelated cities, so the previous
# user question is added to the search query when the message is short and
# clearly asks about a detail of what was just discussed.
_FOLLOWUP_HINTS = (
    "price", "prices", "cost", "costs", "ticket", "tickets", "fee", "fees",
    "opening", "hours", "open", "close", "closes", "timing",
    "سعر", "أسعار", "اسعار", "السعر", "تذكرة", "تذاكر", "التذاكر",
    "مواعيد", "المواعيد", "مفتوح", "يقفل", "يفتح", "الوقت",
)

# Words that describe *what* is being asked, not *which place*. If anything
# else survives, the message names its own topic and must not inherit the
# previous question's city ("كم سعر تذكرة معبد الكرنك؟" after an Alexandria
# answer used to retrieve Alexandria because it was misread as a follow-up).
_FOLLOWUP_NOISE = {
    "price", "prices", "cost", "costs", "ticket", "tickets", "fee", "fees",
    "opening", "hours", "open", "close", "closes", "closed", "timing", "time",
    "what", "when", "where", "how", "why", "which", "is", "are", "does", "do",
    "can", "the", "for", "about", "and", "also", "more", "please", "it", "its",
    "this", "that", "there", "entry", "entrance",
    "want", "know", "tell", "show", "give", "list", "details", "detail",
    "info", "information", "need", "like", "would", "could", "you", "me", "my",
    "عاوز", "عايز", "عايزه", "اريد", "أريد", "اعرف", "أعرف", "ممكن", "معلومات",
    "تفاصيل", "عرفني", "قولي", "وريني", "ابغى", "أبغى", "محتاج",
    "سعر", "سعرها", "سعره", "أسعار", "اسعار", "السعر", "تكلفة", "تكلفه",
    "تذكرة", "تذكره", "تذاكر", "التذاكر", "رسوم", "مواعيد", "المواعيد",
    "ساعات", "يفتح", "تفتح", "يقفل", "يغلق", "مفتوح", "مغلق", "الوقت",
    "كم", "متى", "هل", "ايه", "إيه", "كيف", "لماذا", "فين", "وين", "عن",
    "وعن", "في", "من", "الى", "إلى", "على", "مع", "هو", "هي", "هذا", "هذه",
    "ذلك", "تلك", "هناك", "لو", "سمحت", "من فضلك", "ايضا", "أيضا", "و",
    "اجانب", "أجانب", "الاجانب", "الأجانب", "اجنبي", "أجنبي", "مصري",
    "مصريين", "المصري", "المصريين", "بالغ", "بالغين", "البالغ", "البالغين",
    "طالب", "طلاب", "الطالب", "الطلاب", "طفل", "اطفال", "أطفال", "الطفل",
    "الاطفال", "الأطفال", "foreigner", "foreigners", "adult", "adults",
    "student", "students", "child", "children", "egyptian", "egyptians",
    "متحف", "المتحف", "معبد", "المعبد", "معابد", "المعابد", "مكان", "المكان",
    "places", "place", "museum", "museums", "temple", "temples", "يوم",
    "الجمعه", "جمعه", "السبت", "سبت", "الاحد", "احد", "الاثنين", "اثنين",
    "الثلاثاء", "ثلاثاء", "الاربعاء", "اربعاء", "الخميس", "خميس",
    "friday", "saturday", "sunday", "monday", "tuesday",
    "wednesday", "thursday", "today", "tomorrow", "اليوم", "غدا", "غداً",
}


def _fold_arabic_token(token: str) -> str:
    folded = token.replace("ة", "ه").replace("أ", "ا").replace("إ", "ا").replace("آ", "ا")
    for prefix in ("وال", "بال", "كال", "فال", "ال", "و"):
        if folded.startswith(prefix) and len(folded) - len(prefix) >= 2:
            folded = folded[len(prefix):]
            break
    return folded


def _has_own_topic(text: str) -> bool:
    for token in re.findall(r"[^\W_]+", str(text or "").casefold()):
        if len(token) < 3:
            continue
        if token in _FOLLOWUP_NOISE or _fold_arabic_token(token) in _FOLLOWUP_NOISE:
            continue
        return True
    return False


def _is_short_followup(text: str) -> bool:
    folded = str(text or "").casefold()
    tokens = re.findall(r"[^\W_]+", folded)
    if len(tokens) > 9:
        return False
    if detect_query_cities(text):
        return False
    if mentions_famous_place(text):
        return False
    if _has_own_topic(text):
        return False
    return any(hint in folded for hint in _FOLLOWUP_HINTS)


def _previous_user_text(conversation) -> str:
    for message in reversed(conversation or []):
        if _message_role(message) in {"human", "user"}:
            text = _message_text(message).strip()
            if text:
                return text
    return ""


def _contextual_question(latest_text: str, conversation) -> str:
    if not _is_short_followup(latest_text):
        return latest_text
    previous = _previous_user_text(conversation)
    if not previous:
        return latest_text
    return f"{latest_text} (follow-up to: {previous})"


_AR_TERM_FIXES = (
    (re.compile(r"محرقة"), "جبانة"),
    (re.compile(r"مدينة\s+موت"), "جبانة"),
    (re.compile(r"\s*\(نكروبوليس\)"), ""),
    (re.compile(r"الحرباء\s+الكبرى"), "أبو الهول"),
    (re.compile(r"العج[َِ]?ز\s+الوحيد"), "العجيبة الوحيدة"),
    (re.compile(r"العجبة"), "العجيبة"),
    (re.compile(r"الوحي\s+الوحيدة"), "العجيبة الوحيدة"),
    (re.compile(r"الهرم\s+الأكبر\s+العجيبة"), "الهرم الأكبر هو العجيبة"),
    (re.compile(r"منعفي"), "منقرع"),
    (re.compile(r"السقارة"), "سقارة"),
    (re.compile(r"الصحراء\s*\(Saqqara\)"), "سقارة (Saqqara)"),
    (re.compile(r"حول\s+الصهريج"), "حول الصحراء"),
    (re.compile(r"سنفر\b"), "سنفرو"),
    (re.compile(r"أنشد\s+من"), "أهدأ من"),
    (re.compile(r"مكبة"), "جبانة"),
    # Giza is routinely mistranslated as Helwan (حلوان), a different city.
    (re.compile(r"حلوان\s*\(Giza\)"), "الجيزة (Giza)"),
    (re.compile(r"أهرامات\s+حلوان"), "أهرامات الجيزة"),
    (re.compile(r"مدينة\s+الموقع:\s*حلوان"), "مدينة الموقع: الجيزة"),
    (re.compile(r"منجمًا\s+من\s+مواقع"), "مجموعة من مواقع"),
    (re.compile(r"مستوى\s+المجهود"), "مستوى الجهد"),
    # The model occasionally slips a Chinese label into an Arabic price table.
    (re.compile(r"成人\s*المصري"), "البالغ المصري"),
    (re.compile(r"成人"), "بالغ"),
)


def _fix_arabic_terms(answer: str) -> str:
    """Correct known word-for-word mistranslations of Egyptian place terms."""
    fixed = str(answer or "")
    for pattern, replacement in _AR_TERM_FIXES:
        fixed = pattern.sub(replacement, fixed)
    return fixed


# The model does not need the full corpus text in each tool reply; it needs the
# evidence. Full documents stay in `retrieval_results` for citations, while the
# model receives a deduplicated, size-capped payload. This halves the token
# cost (the raw result duplicated every document in `documents` and `results`),
# which matters on Groq's 7000 input-tokens-per-minute free tier.
RAG_TOOL_MAX_DOCS = 8
RAG_TOOL_MAX_DOC_CHARS = 900
RAG_TOOL_MAX_TOTAL_CHARS = 6500
# Retrieval now happens once per question. This bound keeps the prompt well
# under Groq's 7000 input-tokens-per-minute limit (a four-round agentic loop
# used to exceed it with 413 Request too large).
RAG_TURN_TOOL_CHARS = 7000


def _compact_tool_result(result, max_total_chars=RAG_TOOL_MAX_TOTAL_CHARS):
    """A small, non-duplicated result payload for the LLM."""
    documents = []
    seen = set()
    total = 0
    budget = max(0, int(max_total_chars))
    for document in result.get("results") or []:
        doc_id = str(document.get("doc_id") or "")
        if not doc_id or doc_id in seen:
            continue
        seen.add(doc_id)
        content = str(document.get("content") or "").strip()
        remaining = budget - total
        if remaining <= 0:
            break
        limit = min(RAG_TOOL_MAX_DOC_CHARS, remaining)
        if len(content) > limit:
            content = content[:limit].rstrip() + "…"
        documents.append(
            {
                "doc_id": doc_id,
                "collection": document.get("collection"),
                "section": document.get("section"),
                "metadata": document.get("metadata") or {},
                "content": content,
            }
        )
        total += len(content)
        if len(documents) >= RAG_TOOL_MAX_DOCS:
            break
    return {
        "query": result.get("query"),
        "methods_used": result.get("methods_used") or [],
        "documents": documents,
    }


def _format_evidence(compact_result, lang: str = "en") -> str:
    """Render compact retrieval documents as prompt-ready evidence."""
    blocks = []
    for document in compact_result.get("documents") or []:
        content = str(document.get("content") or "").strip()
        if not content:
            continue
        if lang != "ar":
            # The model should not see Arabic text in an English turn: it
            # copies bilingual names and Arabic-only chunks into the answer.
            if section_of(document) == "practical":
                content = readable_content(document, "en")
            else:
                content = english_text(content)
            if not content:
                continue
        label = document_label(document, lang)
        blocks.append(f"[{label}] {content}")
    return "\n\n".join(blocks)


def _failed(error, lang="en"):
    return {
        "knowledge_answer": t(lang, "rag_failed"),
        "agent_results": {
            "rag": {
                "status": "failed",
                "error": error,
            }
        },
    }


# ---------------------------------------------------------------------------
# Grounding guard
#
# The retrieval prompt already says "use only the retrieved context", but a
# model can still mix in world knowledge (the reported "Turin Collection" at the
# Grand Egyptian Museum). The guard below checks capitalized names and numbers
# in the draft against the retrieved evidence. Unsupported details trigger one
# rewrite; if the rewrite is still ungrounded, the offending sentences are
# removed so the user never receives an unverified claim.
# ---------------------------------------------------------------------------

_GROUNDING_STOPWORDS = {
    "the", "this", "that", "these", "those", "it", "its", "in", "on", "at",
    "for", "with", "from", "and", "but", "or", "if", "when", "while",
    "after", "before", "you", "your", "we", "our", "they", "their", "there",
    "here", "what", "which", "who", "how", "why", "where", "a", "an", "as",
    "by", "to", "of", "is", "are", "was", "were", "be", "been", "can",
    "could", "should", "would", "may", "might", "will", "please", "note",
    "day", "days", "trip", "plan", "important", "total", "budget", "cost",
    "price", "visit", "open", "closed", "museum", "temple", "egypt", "cairo",
    "luxor", "aswan", "giza", "alexandria", "also", "however", "first",
    "second", "third", "next", "then", "finally", "today", "tomorrow",
    "morning", "evening", "night", "yes", "no", "not", "all", "some",
    "many", "most", "more", "less", "other", "another", "each", "every",
}

_CAPITALIZED_PHRASE = re.compile(r"\b[A-Z][a-zA-Z]{2,}(?:\s+[A-Z][a-zA-Z]{2,})*\b")
_NUMBER_CLAIM = re.compile(r"(?<![\d:])\b\d{2,}(?:[.,]\d+)?(?![\d:])")
_CLAIM_TOKEN = re.compile(r"[A-Za-z\u0600-\u06FF]{3,}")


def _evidence_text(retrieval_results) -> str:
    parts = []
    for result in retrieval_results:
        for document in result.get("results") or []:
            parts.append(str(document.get("content") or ""))
    return "\n".join(parts).casefold()


_ENTITY_STOPWORDS = _GROUNDING_STOPWORDS | {
    "do", "did", "am", "be", "been", "have", "has", "had", "may",
    "might", "must", "want", "need", "looking", "recommend", "suggest",
    "tell", "show", "give", "please", "somewhere", "historical",
    "suitable", "children", "family", "families", "capital",
}


def _uncovered_entity(question: str, documents) -> str | None:
    """A capitalized name in the question that the evidence never mentions.

    Retrieval always returns *some* Egyptian chunk, so a general question such
    as "What is the capital of France?" used to be answered with Cairo. If the
    question names an entity that is absent from every retrieved document, the
    honest answer is that the guide does not cover it.
    """
    evidence = " ".join(
        str(document_text(document)) for document in documents
    ).casefold()
    if not evidence:
        return None
    for match in _CAPITALIZED_PHRASE.finditer(str(question or "")):
        tokens = [
            token
            for token in re.findall(r"[A-Za-z]{3,}", match.group(0))
            if token.casefold() not in _ENTITY_STOPWORDS
        ]
        if not tokens:
            continue
        missing = [token for token in tokens if token.casefold() not in evidence]
        if missing:
            return " ".join(missing)
    return None


def _unsupported_claims(answer: str, evidence: str, question: str = "") -> list[str]:
    """Capitalized names / multi-digit numbers in the draft that are not in evidence."""
    if not evidence:
        return []
    allowed = evidence + "\n" + str(question or "").casefold()
    claims: list[str] = []
    seen: set[str] = set()

    for match in _CAPITALIZED_PHRASE.finditer(str(answer or "")):
        phrase = match.group(0)
        tokens = [
            token
            for token in re.findall(r"[A-Za-z\u0600-\u06FF]+", phrase)
            if token.casefold() not in _GROUNDING_STOPWORDS
        ]
        if not tokens:
            continue
        # A single capitalized word at the start of a sentence is ordinary
        # grammar ("Visa requirements..."), not a named entity.
        prefix = str(answer or "")[: match.start()].rstrip()
        if len(tokens) == 1 and (not prefix or prefix[-1] in ".?!:\n"):
            continue
        missing = [token for token in tokens if token.casefold() not in allowed]
        if not missing:
            continue
        claim = " ".join(tokens).casefold()
        if claim not in seen:
            seen.add(claim)
            claims.append(phrase)

    for match in _NUMBER_CLAIM.finditer(str(answer or "")):
        number = match.group(0).replace(",", "")
        normalized_allowed = allowed.replace(",", "")
        if number in normalized_allowed:
            continue
        if number not in seen:
            seen.add(number)
            claims.append(match.group(0))
    return claims


def _rewrite_grounded(answer: str, claims: list[str], evidence: str, groq_client, lang: str):
    """One rewrite that removes unsupported names/numbers. None on failure."""
    system_prompt = (
        "Rewrite the draft answer so that every proper name, number, price, date, "
        "and factual claim is supported by the evidence below. Remove any detail "
        "that is not present in the evidence. Keep the same language and structure. "
        "Do not add new facts. If the evidence is insufficient, say so plainly. "
        "Return only the rewritten answer, without commentary. "
        + llm_language_instruction(lang)
    )
    user_message = (
        "Unsupported details to remove: " + ", ".join(claims) + "\n\n"
        "Evidence:\n" + evidence[:6000] + "\n\n"
        "Draft:\n" + answer
    )
    try:
        rewritten = ask(
            system_prompt,
            user_message,
            max_tokens=1200,
            groq_client=groq_client,
            verbose=False,
        )
    except Exception as exc:
        log_debug(logger, "grounding rewrite failed: %s", exc)
        return None
    return rewritten.strip() if isinstance(rewritten, str) and rewritten.strip() else None


def _remove_unsupported_sentences(answer: str, claims: list[str]) -> tuple[str, int]:
    """Drop only the sentences that contain an unsupported claim."""
    if not claims:
        return answer, 0
    lowered_claims = [claim.casefold() for claim in claims if claim]
    kept = []
    removed = 0
    # Markdown list items and paragraphs are separated by blank lines; keep
    # both boundaries so the remaining text stays readable.
    for block in re.split(r"(\n\s*\n)", str(answer or "")):
        lines = block.split("\n") if block.strip() else [block]
        kept_lines = []
        for line in lines:
            stripped = line.lstrip("*-• ").casefold()
            if any(claim in stripped for claim in lowered_claims):
                removed += 1
                continue
            kept_lines.append(line)
        kept.append("\n".join(kept_lines))
    return "".join(kept).strip(), removed


def _citations_from_results(retrieval_results) -> list[dict]:
    citations = []
    seen_doc_ids = set()
    for result in retrieval_results:
        for document in result.get("results", []):
            doc_id = str(document.get("doc_id") or "")
            if not doc_id or doc_id in seen_doc_ids:
                continue
            seen_doc_ids.add(doc_id)
            metadata = document.get("metadata") or {}
            citations.append({
                "query": result.get("query"),
                "doc_id": doc_id,
                "collection": document.get("collection"),
                "section": document.get("section"),
                "score": document.get("score"),
                "source_type": document.get("source_type"),
                "source": document.get("source") or {},
                "title": metadata.get("title"),
                "place_name": metadata.get("place_name"),
                "place_name_ar": metadata.get("name_arabic"),
                "excerpt": (document.get("content") or "")[:400],
            })
    return citations


_GENERIC_FIRST_LINES = (
    "suitable for:",
    "interests:",
    "things to do",
    "visit rules",
    "effort level",
    "nearby places",
    "coordinates:",
    "highlights:",
    "description:",
    "best ",
    "الوصف",
    "أنشطة",
    "الوصف :",
)


def _passage_text(document: dict, lang: str = "en") -> str | None:
    """One readable bullet, without exposing internal document IDs."""
    raw = str(document.get("content") or "").strip()
    # Itinerary chunks are JSON with place ids, which reads badly as a passage.
    # Practical chunks are JSON too, but readable_content renders those.
    if raw.startswith(("{", "[")) and section_of(document) != "practical":
        return None
    body = readable_content(document, lang)
    if not body:
        return None
    heading = document_heading(document, lang)
    if not heading:
        return f"- {body}"
    return f"- **{heading}**: {body}"


def _answer_language_mismatch(answer: str, lang: str) -> bool:
    """True when a reply is mostly in the wrong language.

    The model occasionally answers an Arabic question in English despite the
    language instruction. That is worse than a terse grounded excerpt, so the
    caller swaps in the extractive answer for the requested language.
    """
    text = str(answer or "")
    arabic = len(re.findall(r"[\u0600-\u06FF]", text))
    latin = len(re.findall(r"[A-Za-z]", text))
    if lang == "ar":
        return arabic < 5 or latin > max(20, arabic * 2)
    if lang == "en":
        return arabic > latin
    return False


def _extractive_answer(retrieval_results, lang: str) -> str:
    """A grounded, non-generated answer used when the LLM is unavailable."""
    # The knowledge base has no visa/weather/safety records. Retrieval still
    # returns the nearest city overviews, so name the gap instead of printing
    # unrelated cities as if they answered the question.
    main_query = str(
        (retrieval_results[0] if retrieval_results else {}).get("query") or ""
    )
    gap = unsupported_topic(
        main_query,
        [
            document
            for result in retrieval_results
            for document in (result.get("results") or [])
        ],
    )
    if gap:
        return t(
            lang,
            "rag_topic_missing",
            topic=_TOPIC_NAMES[gap][1 if lang == "ar" else 0],
        )

    candidates: list[str] = []
    seen = set()
    seen_passages: set[str] = set()
    for result in retrieval_results:
        documents = list(result.get("results") or [])
        query = str(result.get("query") or "")
        # A price/hours question about one monument should not pad the answer
        # with other cities' monuments. Keep only the best-matching place when
        # the question names a place and no city (a city question wants the
        # city's whole shortlist).
        if documents and not detect_query_cities(query):
            scores = [place_match_score(document, query) for document in documents]
            top = max(scores)
            if top >= 3:
                documents = [
                    document
                    for document, score in zip(documents, scores)
                    if score == top
                ]
        for document in documents:
            doc_id = str(document.get("doc_id") or "")
            if not doc_id or doc_id in seen:
                continue
            seen.add(doc_id)
            passage = _passage_text(document, lang)
            if not passage:
                continue
            passage_key = passage.casefold()
            if passage_key in seen_passages:
                continue
            seen_passages.add(passage_key)
            candidates.append(passage)
    if not candidates:
        return t(lang, "rag_empty")
    # An Arabic answer should not be padded with mostly-English source chunks
    # when the same evidence has Arabic versions. Keep relevance order inside
    # each language group.
    if lang == "ar":
        candidates.sort(
            key=lambda passage: 0
            if len(re.findall(r"[\u0600-\u06FF]", passage)) >= 10
            else 1
        )
    passages = candidates[:3]
    # A price question must not be answered with hours alone: if the selected
    # passages contain no monetary amount, say the price is unknown instead of
    # leaving the user to guess.
    query = str((retrieval_results[0] if retrieval_results else {}).get("query") or "")
    body = "\n".join(passages)
    if (
        "prices" in query_topics(query)
        and not re.search(
            r"(EGP|USD|SAR|AED|EUR|GBP|جنيه|ريال|درهم|دولار|[$€£])",
            body,
            re.IGNORECASE,
        )
    ):
        passages.append("- " + t(lang, "rag_price_unknown"))
    return (
        t(lang, "rag_extract_intro")
        + "\n\n"
        + "\n".join(passages)
        + "\n\n"
        + t(lang, "rag_extract_outro")
    )


def rag_agent(state, groq_client=None, embedder=None):
    lang = state_language(state)
    messages = state.get("messages", [])

    if not messages:
        return _failed("No conversation messages found.", lang)

    groq_client = groq_client # or state.get("groq_client")
    if groq_client is None:
        return _failed("A Groq client was not provided.", lang)

    conversation = messages[:-1]
    # Answer only the separate knowledge question the orchestrator extracted,
    # not the whole message (which may also carry trip details).
    latest_text = (state.get("knowledge_question") or "").strip() or _message_text(messages[-1])
    search_text = _contextual_question(latest_text, conversation)

    # A concrete "what is in city X?" question is a database lookup, not a
    # text-generation task. Answer it from the active places/activities so the
    # list is complete and no retrieval internals leak into Arabic replies.
    from agent.tools.place_overview import build_places_overview

    overview = build_places_overview(search_text, lang)
    if overview:
        return {
            "knowledge_answer": overview,
            "rag_answer": [{"original_question": latest_text, "answer": overview}],
            "rag_citations": [],
            "agent_results": {
                "rag": {
                    "status": "database",
                    "citation_count": 0,
                }
            },
        }

    # Keep the prompt small: the most recent turns are enough to resolve a
    # follow-up, and long assistant answers otherwise push the request over
    # Groq's per-minute token limit.
    recent_history = conversation[-6:]
    history_text = "\n".join(
        f"{_message_role(message) or message.__class__.__name__}: "
        f"{_message_text(message)[:800]}"
        for message in recent_history
    )

    user_message = (
        f"Conversation history:\n{history_text or 'None'}\n\n"
        f"Latest question:\n{search_text}"
    )

    retrieval_results = []
    retrieval_error = None
    try:
        retrieval_results.append(
            rag_tool(
                embedder=embedder or state.get("embedder"),
                query=search_text,
                top_k=10,
                dense_top_k=10,
                sparse_top_k=10,
            )
        )
    except Exception as exc:
        retrieval_error = exc
        log_debug(logger, "RAG retrieval failed: %s", exc)

    if retrieval_error is not None and not retrieval_results:
        return _failed(str(retrieval_error), lang)

    # The knowledge base has no visa/weather/safety records. Check this before
    # the empty-retrieval branch: a visa question often retrieves nothing, and
    # "not covered" is more honest and useful than a generic outage message.
    documents = [
        document
        for result in retrieval_results
        for document in (result.get("results") or [])
    ]
    gap = unsupported_topic(search_text, documents)
    if gap:
        gap_answer = t(
            lang,
            "rag_topic_missing",
            topic=_TOPIC_NAMES[gap][1 if lang == "ar" else 0],
        )
        log_debug(logger, "unsupported RAG topic %s; returning the gap message", gap)
        return {
            "knowledge_answer": gap_answer,
            "rag_answer": [{
                "original_question": latest_text,
                "answer": gap_answer,
            }],
            "rag_citations": [],
            "agent_results": {
                "rag": {
                    "status": "gap",
                    "topic": gap,
                    "citation_count": 0,
                }
            },
        }

    uncovered = _uncovered_entity(search_text, documents)
    if uncovered:
        scope_answer = t(lang, "rag_not_covered")
        log_debug(logger, "question names uncovered entity %r; refusing to guess", uncovered)
        return {
            "knowledge_answer": scope_answer,
            "rag_answer": [{
                "original_question": latest_text,
                "answer": scope_answer,
            }],
            "rag_citations": [],
            "agent_results": {
                "rag": {
                    "status": "gap",
                    "topic": "uncovered",
                    "citation_count": 0,
                }
            },
        }

    if not any(result.get("results") for result in retrieval_results):
        # Retrieval returned nothing. Never let the model answer a travel
        # question from an empty context: say the knowledge base is unavailable
        # instead of guessing.
        empty_answer = t(lang, "rag_empty")
        log_debug(
            logger,
            "no documents retrieved; returning the empty-knowledge message",
        )
        return {
            "knowledge_answer": empty_answer,
            "rag_answer": [{
                "original_question": latest_text,
                "answer": empty_answer,
            }],
            "rag_citations": [],
            "agent_results": {
                "rag": {
                    "status": "empty",
                    "citation_count": 0,
                }
            },
        }

    # Retrieval is done once, deterministically. The model receives compact
    # evidence and answers without tools. The earlier agentic loop could spend
    # several rounds on one question, exceed Groq's 7000-token request limit
    # (413) and occasionally emit an invalid tool name; a single grounded call
    # is cheaper, faster, and cannot loop.
    evidence_prompt = "\n\n".join(
        _format_evidence(_compact_tool_result(result), lang)
        for result in retrieval_results
    )
    system_prompt = (
        RAG_SYSTEM_PROMPT
        + "\n\nRetrieved evidence (the only source you may use):\n"
        + evidence_prompt
        + "\n\n"
        + llm_language_instruction(lang)
    )

    try:
        answer = ask(
            system_prompt=system_prompt,
            user_message=user_message,
            max_tokens=1200,
            groq_client=groq_client,
            verbose=True,
        )
    except Exception as exc:
        log_debug(logger, "RAG generation failed (%s); using the extractive fallback", exc)
        answer = _extractive_answer(retrieval_results, lang)
        citations = _citations_from_results(retrieval_results)
        return {
            "knowledge_answer": answer,
            "rag_answer": [{"original_question": latest_text, "answer": answer}],
            "rag_citations": citations,
            "agent_results": {
                "rag": {
                    "status": "fallback",
                    "error": str(exc),
                    "citation_count": len(citations),
                }
            },
        }

    # A sub-query can surface the same document as another sub-query. A source
    # is one source, so list each document once (keeping the first sub-query
    # that retrieved it). Without this, a multi-part answer could repeat every
    # document once per tool call and send 40+ duplicate citations to the UI.
    citations = _citations_from_results(retrieval_results)

    # Correct known word-for-word Arabic mistranslations before the grounding
    # check, so the guard sees the final wording.
    answer = _fix_arabic_terms(answer)

    # Grounding guard: a draft that names collections/places or numbers that
    # are absent from the retrieved evidence is rewritten once, then pruned.
    evidence = _evidence_text(retrieval_results)
    unsupported = _unsupported_claims(answer, evidence, search_text)
    if unsupported:
        log_debug(logger, "unsupported claims in RAG answer: %s", unsupported)
        rewritten = _rewrite_grounded(answer, unsupported, evidence, groq_client, lang)
        if rewritten:
            answer = _fix_arabic_terms(rewritten)
            unsupported = _unsupported_claims(answer, evidence, search_text)
        if unsupported:
            answer, removed = _remove_unsupported_sentences(answer, unsupported)
            answer = _fix_arabic_terms(answer)
            if not answer:
                answer = _extractive_answer(retrieval_results, lang)
            elif removed:
                answer = answer + "\n\n" + t(lang, "rag_grounding_removed")

    # A reply must be in the language the user wrote in. If the model drifted,
    # fall back to the grounded extractive answer rather than shipping English
    # text to an Arabic conversation (or vice versa).
    if _answer_language_mismatch(answer, lang):
        log_debug(logger, "answer language mismatch; using extractive fallback")
        answer = _extractive_answer(retrieval_results, lang)
    elif lang == "en":
        # Even a short Arabic parenthetical copied from a source is wrong in
        # an English reply. Prefer the cleaned draft; fall back if nothing
        # readable remains.
        answer = english_text(answer) or _extractive_answer(retrieval_results, lang)

    return {
        "knowledge_answer": answer,
        "rag_answer": [{
                "original_question": latest_text,
                "answer": answer,
            }],
        "rag_citations": citations,
        "agent_results": {
            "rag": {
                "status": "success",
                "citation_count": len(citations),
            }
        }
    }


def create_rag_agent(groq_client=None, embedder=None):
    def rag_agent_node(state):
        # Only writes knowledge_answer/rag_answer; trip progress and the
        # collector's clarification state are left untouched.
        return rag_agent(state, groq_client=groq_client, embedder=embedder)

    return rag_agent_node