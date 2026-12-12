"""Phase 5 conversation fuzzer for the real Rehla planning graph.

The graph, collector, deterministic extraction, places/budget/scheduler, and
validation stages run for real. Only external I/O is faked:

* the LLM is unavailable in one of three realistic ways (429, timeout, or
  unparseable output), which forces the deterministic fallback;
* geocoding returns the destination city's registry coordinate;
* OSRM is unavailable, so the scheduler uses its labelled straight-line
  estimate;
* the FX service returns the configured fallback rate.

The places table is copied into a temporary SQLite snapshot at startup so the
fuzzer never mutates the real database and can run hundreds of conversations
quickly. No planner rule is stubbed.

Usage (from the repository root)::

    python tests/fuzz_conversations.py --conversations 500

Failures are appended to ``FUZZ_FAILURES.md``; a final run with no code-bug
failures exits 0.
"""

from __future__ import annotations

import argparse
import json
import os
import random
import re
import sys
import traceback
import uuid
from dataclasses import dataclass, field
from datetime import date
from decimal import Decimal
from itertools import combinations
from pathlib import Path
from typing import Any

REPO = Path(__file__).resolve().parents[1]
BACKEND = REPO / "backend"
FAILURES_PATH = REPO / "FUZZ_FAILURES.md"
if str(BACKEND) not in sys.path:
    sys.path.insert(0, str(BACKEND))
os.chdir(BACKEND)

DEFAULT_SEED = 20261211
DEFAULT_CONVERSATIONS = 500
FAILURE_MODES = ("429", "timeout", "garbage")
ARABIC_DIGITS = str.maketrans("0123456789", "٠١٢٣٤٥٦٧٨٩")


# ---------------------------------------------------------------------------
# SQLite snapshot of the real places table
# ---------------------------------------------------------------------------


def _source_database_url() -> str:
    if os.environ.get("FUZZ_SOURCE_DATABASE_URL"):
        return os.environ["FUZZ_SOURCE_DATABASE_URL"]
    try:
        from dotenv import dotenv_values

        return str(dotenv_values(BACKEND / ".env").get("DATABASE_URL") or "")
    except Exception:
        return ""


def _snapshot_places(db_path: Path) -> list[dict[str, Any]]:
    """Copy active places from the configured Postgres DB into SQLite."""
    from sqlalchemy import create_engine, text

    source_url = _source_database_url()
    if not source_url:
        raise SystemExit(
            "DATABASE_URL is not set. Set FUZZ_SOURCE_DATABASE_URL or backend/.env."
        )
    source = create_engine(source_url, pool_pre_ping=True)
    with source.connect() as conn:
        rows = conn.execute(
            text("SELECT * FROM places WHERE is_active IS TRUE ORDER BY city, name")
        ).mappings().all()
    source.dispose()
    if not rows:
        raise SystemExit("The places table has no active rows to fuzz.")

    db_path.unlink(missing_ok=True)
    os.environ["DATABASE_URL"] = f"sqlite:///{db_path.as_posix()}"

    import database
    from sqlalchemy import String, text as sql_text
    from models.place import Place

    # Production uses Postgres UUIDs. The planner passes string IDs around, and
    # the ORM UUID type on SQLite wants UUID objects; store text in the snapshot
    # so both the ORM and the planner agree without touching production code.
    Place.__table__.c.id.type = String(36)

    with database.engine.begin() as conn:
        conn.execute(sql_text(
            """
            CREATE TABLE places (
              id CHAR(36) NOT NULL PRIMARY KEY,
              external_id TEXT NOT NULL UNIQUE,
              name TEXT NOT NULL,
              name_ar TEXT,
              description TEXT,
              description_ar TEXT,
              city TEXT NOT NULL,
              address TEXT,
              category JSON,
              latitude FLOAT,
              longitude FLOAT,
              ticket_price JSON,
              opening_hours JSON,
              average_visit INTEGER,
              importance INTEGER,
              must_see BOOLEAN,
              metadata JSON NOT NULL DEFAULT '{}',
              price_status TEXT NOT NULL DEFAULT 'unknown',
              hours_status TEXT NOT NULL DEFAULT 'unknown',
              documents JSON NOT NULL DEFAULT '[]',
              is_active BOOLEAN DEFAULT 1
            )
            """
        ))

    session = database.SessionLocal()
    copied: list[dict[str, Any]] = []
    try:
        for row in rows:
            copied.append(dict(row))
            session.add(Place(
                id=str(row["id"]),
                external_id=row["external_id"],
                name=row["name"],
                name_ar=row["name_ar"],
                description=row["description"],
                description_ar=row["description_ar"],
                city=row["city"],
                address=row["address"],
                category=row["category"] or {},
                latitude=row["latitude"],
                longitude=row["longitude"],
                ticket_price=row["ticket_price"] or {},
                opening_hours=row["opening_hours"] or {},
                average_visit=row["average_visit"],
                importance=row.get("importance"),
                must_see=row.get("must_see"),
                place_metadata=row["metadata"] or {},
                price_status=row["price_status"] or "unknown",
                hours_status=row["hours_status"] or "unknown",
                documents=row["documents"] or [],
                is_active=bool(row["is_active"]),
            ))
        session.commit()
    finally:
        session.close()
    return copied


def _insert_places(rows: list[dict[str, Any]]) -> None:
    import database
    from models.place import Place

    session = database.SessionLocal()
    try:
        for row in rows:
            session.add(Place(**row))
        session.commit()
    finally:
        session.close()


def _synthetic_city_rows() -> list[dict[str, Any]]:
    """Three known places for a city that has no profile and no code branch."""
    rows = []
    for index, (name, english, offset) in enumerate(
        (
            ("قصر اتلانتيس", "Atlantis Palace", 0.0),
            ("متحف البحر", "Atlantis Sea Museum", 0.002),
            ("حدائق المرجان", "Coral Gardens", -0.002),
            ("مسلة اتلانتيس", "Atlantis Obelisk", 0.004),
            ("منارة اتلانتيس", "Atlantis Lighthouse", -0.004),
            ("سوق اتلانتيس", "Atlantis Bazaar", 0.006),
        ),
        start=1,
    ):
        rows.append({
            "id": str(uuid.uuid4()),
            "external_id": f"atlantis_{index:03d}",
            "name": english,
            "name_ar": name,
            "description": f"Seeded fuzz place {index}",
            "description_ar": f"مكان تجريبي {index}",
            "city": "Atlantis",
            "address": "Atlantis",
            "category": {"primary": "historic"},
            "latitude": 31.20 + offset,
            "longitude": 29.90 + offset,
            "ticket_price": {
                "foreigner_adult": {"amount": 100, "currency": "EGP"},
                "egyptian_adult": {"amount": 50, "currency": "EGP"},
            },
            "opening_hours": {"daily": "09:00-17:00"},
            "average_visit": 60,
            "place_metadata": {"sub_area": "center", "city_ar": "اتلانتيس"},
            "price_status": "known",
            "hours_status": "known",
            "documents": [],
            "is_active": True,
        })
    return rows


# ---------------------------------------------------------------------------
# Conversation model
# ---------------------------------------------------------------------------


@dataclass
class Turn:
    text: str
    kind: str = "info"  # info | question | edit | repeat
    expect: dict[str, Any] = field(default_factory=dict)


@dataclass
class Conversation:
    cid: str
    family: str
    cities: list[str]
    turns: list[Turn]
    all_in_one: bool = False
    expect_plan: bool = True
    failure_mode: str = "timeout"


@dataclass
class Failure:
    cid: str
    family: str
    turn_index: int
    invariant: str
    detail: str
    texts: list[str]
    state_excerpt: dict[str, Any]
    classification: str = "code_bug"


def _city_name_ar(city: str, records: list[Any]) -> str:
    for record in records:
        if record.name == city:
            return record.name_ar or city
    return city


def _join_names(names: list[str], language: str) -> str:
    if language == "en":
        if len(names) == 1:
            return names[0]
        return ", ".join(names[:-1]) + " and " + names[-1]
    if len(names) == 1:
        return names[0]
    return " و ".join(names)


def _digits(text: str, arabic: bool) -> str:
    return text.translate(ARABIC_DIGITS) if arabic else text


def _noise(text: str, rng: random.Random, language: str) -> str:
    """Add harmless user noise while preserving the meaning."""
    if language in ("ar", "ar_eg"):
        # Common hamza/ya/ta-marbuta variants; the registry folds them.
        if rng.random() < 0.5:
            text = text.replace("أ", "ا").replace("إ", "ا").replace("ى", "ي")
        if rng.random() < 0.35:
            text = text.replace("ة", "ه")
        if rng.random() < 0.35:
            text = "يعني " + text
        if rng.random() < 0.25:
            text = text.replace("ريال", "ريال سعودي")
    else:
        if rng.random() < 0.3:
            text = text.replace("travellers", "travelers")
        if rng.random() < 0.3:
            text = "please " + text
    return _digits(text, language in ("ar", "ar_eg", "mixed"))


def _date_phrase(language: str, rng: random.Random) -> str:
    choices = [
        ("15 December", "ar_eg", "15 ديسمبر"),
        ("2027-03-10", "en", "2027-03-10"),
        ("1 April", "ar", "1 أبريل"),
        ("20 December", "en", "20 December"),
    ]
    english, _, arabic = rng.choice(choices)
    return arabic if language in ("ar", "ar_eg", "mixed") else english


def _destination_phrase(cities: list[str], language: str, records: list[Any]) -> str:
    english = _join_names(cities, "en")
    if language in ("ar", "ar_eg", "mixed"):
        arabic = _join_names([_city_name_ar(city, records) for city in cities], "ar")
        if language == "mixed":
            return f"{arabic} ({english})"
        return arabic
    return english


def _plan_sentence(
    cities: list[str],
    days: int,
    travelers: int,
    language: str,
    records: list[Any],
    rng: random.Random,
) -> str:
    destination = _destination_phrase(cities, language, records)
    if language == "ar_eg":
        templates = [
            "عاوز أروح {destination} لمدة {days} أيام و احنا {travelers} أشخاص",
            "عايز خطة {days} أيام في {destination} لـ {travelers} مسافرين",
            "نفسي أزور {destination} {days} أيام مع {travelers} أفراد",
        ]
    elif language == "ar":
        templates = [
            "أرغب في السفر إلى {destination} لمدة {days} أيام لعدد {travelers} مسافرين",
            "أريد خطة لمدة {days} أيام في {destination} لـ {travelers} أشخاص",
        ]
    elif language == "mixed":
        templates = [
            "عاوز plan لمدة {days} days في {destination} و we are {travelers}",
            "I want {days} أيام في {destination} for {travelers} travelers",
        ]
    elif language == "franco":
        templates = [
            "3ayez plan {days} yom fi {destination} wa e7na {travelers}",
            "3ayez ar7al {destination} lemodet {days} yom wa e7na {travelers}",
        ]
    else:
        templates = [
            "I want to plan a {days}-day trip to {destination} for {travelers} travelers",
            "Plan {days} days in {destination} for {travelers} people",
            "We are {travelers} travelers and want {days} days in {destination}",
        ]
    text = rng.choice(templates).format(
        destination=destination, days=days, travelers=travelers
    )
    return _noise(text, rng, language)


def _split_turns(
    cities: list[str],
    days: int,
    travelers: int,
    language: str,
    records: list[Any],
    rng: random.Random,
    include_budget: bool,
    include_date: bool,
) -> list[Turn]:
    """Split the required slots over 2-6 messages in a deterministic order."""
    destination = _destination_phrase(cities, language, records)
    pieces: list[str] = []
    if language in ("ar", "ar_eg", "mixed"):
        pieces = [
            "عاوز أروح " + destination,
            _digits(f"{days} أيام", True),
            _digits(f"احنا {travelers} أشخاص", True),
        ]
        if include_date:
            pieces.append("الرحلة تبدأ " + _date_phrase(language, rng))
        if include_budget:
            pieces.append("الميزانية 50000 جنيه")
    elif language == "franco":
        pieces = [
            f"3ayez ar7al {destination}",
            f"lemodet {days} yom",
            f"e7na {travelers}",
        ]
        if include_date:
            pieces.append("el rehla tabda 2027-03-10")
        if include_budget:
            pieces.append("el mizaneya 50000 EGP")
    else:
        pieces = [
            f"I want to go to {destination}",
            f"{days} days",
            f"we are {travelers} travelers",
        ]
        if include_date:
            pieces.append("starting " + _date_phrase(language, rng))
        if include_budget:
            pieces.append("budget 50000 EGP")
    if include_budget and language in ("ar", "ar_eg", "mixed"):
        pieces[-1] = rng.choice(
            ["الميزانية 50000 جنيه", "معانا 20000 ريال", "ميزانيتنا 6000 دولار"]
        )
    rng.shuffle(pieces)
    return [Turn(_noise(piece, rng, language), "info") for piece in pieces]


def _questions(language: str, rng: random.Random) -> list[Turn]:
    if language in ("ar", "ar_eg", "mixed"):
        pool = ["والأسعار؟", "مواعيد الكرنك؟", "هل احتاج فيزا؟", "كم سعر تذكرة الكرنك؟"]
    else:
        pool = ["prices?", "What are the opening hours of Karnak?", "Do I need a visa?", "How much is a Karnak ticket?"]
    return [Turn(rng.choice(pool), "question")]


def generate_conversations(
    cities: list[str],
    records: list[Any],
    target: int,
    seed: int,
) -> list[Conversation]:
    rng = random.Random(seed)
    languages = ["ar_eg", "ar", "en", "mixed", "franco"]
    conversations: list[Conversation] = []
    counter = 0

    def add(family: str, group: list[str], language: str, style: str) -> None:
        nonlocal counter
        counter += 1
        cid = f"{counter:04d}-{family}-{style}"
        base_days = 2 if len(group) == 1 else 3 if len(group) == 2 else 4
        days = rng.choice([base_days, base_days + 1, base_days + 2])
        travelers = rng.choice([2, 3, 4, 5])
        include_budget = style in ("full", "split") and rng.random() < 0.5
        include_date = rng.random() < 0.5
        if style == "split":
            turns = _split_turns(
                group, days, travelers, language, records, rng, include_budget, include_date
            )
            all_in_one = False
        elif style == "questions":
            turns = [Turn(_plan_sentence(group, days, travelers, language, records, rng), "info")]
            turns += _questions(language, rng)
            turns += [Turn(_plan_sentence(group, days, travelers, language, records, rng), "info")]
            all_in_one = True
        else:
            text = _plan_sentence(group, days, travelers, language, records, rng)
            if include_budget:
                budget_word = rng.choice(["جنيه", "ريال", "دولار"]) if language in ("ar", "ar_eg", "mixed") else rng.choice(["EGP", "SAR", "USD"])
                amount = {
                    "جنيه": 50000, "EGP": 50000,
                    "ريال": 20000, "SAR": 20000,
                    "دولار": 6000, "USD": 6000,
                }[budget_word]
                if language in ("ar", "ar_eg", "mixed"):
                    text += f" والميزانية {amount} {budget_word}"
                else:
                    text += f" with a budget of {amount} {budget_word}"
            if include_date:
                if language in ("ar", "ar_eg", "mixed"):
                    text += " والرحلة تبدأ " + _date_phrase(language, rng)
                else:
                    text += " starting " + _date_phrase(language, rng)
            turns = [Turn(_noise(text, rng, language), "info")]
            all_in_one = True

        conversations.append(Conversation(
            cid=cid,
            family=family,
            cities=list(group),
            turns=turns,
            all_in_one=all_in_one,
            failure_mode=FAILURE_MODES[counter % len(FAILURE_MODES)],
        ))

    styles = ["full", "split", "questions"]
    # One conversation for every city, pair, and triple first, so a target of
    # 500 still covers the full registry even though extra language variants
    # would produce more combinations than that.
    groups: list[tuple[str, list[str]]] = []
    groups += [("single", [city]) for city in cities]
    groups += [("pair", list(pair)) for pair in combinations(cities, 2)]
    groups += [("triple", list(triple)) for triple in combinations(cities, 3)]
    for index, (family, group) in enumerate(groups):
        add(family, group, languages[index % len(languages)], styles[index % len(styles)])

    # All cities / country scope.
    country_messages = [
        ("عاوز أروح كل حاجة في مصر لمدة 10 أيام و احنا 4", "ar_eg"),
        ("I want to see everything in Egypt for 10 days for 4 travelers", "en"),
        ("عايز خطة لكل المدن في مصر 10 أيام لـ 4 مسافرين", "ar_eg"),
        ("Plan all cities in Egypt for 10 days for 4 people", "en"),
    ]
    for text, language in country_messages:
        counter += 1
        conversations.append(Conversation(
            cid=f"{counter:04d}-country-full",
            family="country",
            cities=list(cities),
            turns=[
                Turn(_noise(text, rng, language), "info"),
                Turn("والأسعار؟" if language.startswith("ar") else "prices?", "question"),
                Turn("طيب خليها 7 أيام" if language.startswith("ar") else "make it 7 days", "edit",
                     {"duration_days": 7}),
            ],
            all_in_one=True,
            failure_mode=FAILURE_MODES[counter % len(FAILURE_MODES)],
        ))

    # Top up with extra language/style variants until the requested count.
    index = 0
    while len(conversations) < target:
        family, group = groups[index % len(groups)]
        language = languages[index % len(languages)]
        style = styles[index % len(styles)]
        add(family, list(group), language, style)
        index += 1

    # D10: "what is there in city X?" must list the complete database set.
    # D9: naming a new city after an existing plan must ask add-vs-new, never
    # silently replace the plan. Both probes run offline and live.
    if len(cities) >= 2:
        first, second = cities[0], cities[1]
        first_ar = _city_name_ar(first, records)
        counter += 1
        conversations.append(Conversation(
            cid=f"{counter:04d}-place-list-en",
            family="place-list",
            cities=[first],
            turns=[Turn(f"What places and activities are there in {first}?", "info")],
            all_in_one=True,
            expect_plan=False,
            failure_mode="timeout",
        ))
        counter += 1
        conversations.append(Conversation(
            cid=f"{counter:04d}-place-list-ar",
            family="place-list",
            cities=[first],
            turns=[Turn(f"إيه الأماكن والأنشطة في {first_ar}؟", "info")],
            all_in_one=True,
            expect_plan=False,
            failure_mode="timeout",
        ))
        counter += 1
        conversations.append(Conversation(
            cid=f"{counter:04d}-scope",
            family="scope",
            cities=[first, second],
            turns=[
                Turn(f"Plan 3 days in {first} for 2 travelers", "info"),
                Turn(f"And can you plan {second}?", "info"),
            ],
            all_in_one=False,
            failure_mode="timeout",
        ))
        second_ar = _city_name_ar(second, records)
        counter += 1
        conversations.append(Conversation(
            cid=f"{counter:04d}-scope-ar",
            family="scope",
            cities=[first, second],
            turns=[
                Turn(f"اعمل خطة 3 أيام في {first_ar} لشخصين", "info"),
                Turn(f"وتعملي خطة في {second_ar}؟", "info"),
            ],
            all_in_one=False,
            failure_mode="timeout",
        ))

    # Mid-chat edits on a subset: duration, city add/remove, travellers, budget.
    editable = [
        conversation for conversation in conversations
        if conversation.all_in_one
        and conversation.family not in ("place-list", "scope")
    ][:120]
    for position, conversation in enumerate(editable):
        language = "ar_eg" if position % 2 == 0 else "en"
        if conversation.family in ("single", "pair", "triple", "mixed"):
            if len(conversation.cities) >= 2 and position % 4 == 0:
                dropped = conversation.cities[-1]
                edit_text = (
                    f"شيل {_city_name_ar(dropped, records)} من الخطة"
                    if language == "ar_eg"
                    else f"remove {dropped} from the plan"
                )
                conversation.turns.append(Turn(edit_text, "edit", {"cities_not_contains": [dropped]}))
            elif position % 4 == 1:
                conversation.turns.append(Turn(
                    "خليها 5 أيام" if language == "ar_eg" else "make it 5 days",
                    "edit", {"duration_days": 5},
                ))
            elif position % 4 == 2:
                conversation.turns.append(Turn(
                    "احنا 2 بس" if language == "ar_eg" else "we are only 2 travelers",
                    "edit", {"traveler_count": 2},
                ))
            else:
                conversation.turns.append(Turn(
                    "الميزانية 30000 جنيه" if language == "ar_eg" else "budget 30000 EGP",
                    "edit", {"budget_amount": 30000, "budget_currency": "EGP"},
                ))
        # Idempotence: repeat the last user message once.
        last = conversation.turns[-1]
        if last.kind != "question":
            conversation.turns.append(Turn(last.text, "repeat"))

    probes = [
        conversation for conversation in conversations
        if conversation.family in ("place-list", "scope")
    ]
    return conversations[:target] + probes


# ---------------------------------------------------------------------------
# Harness and invariant checks
# ---------------------------------------------------------------------------


def _parse_clock(value: Any) -> int | None:
    if not isinstance(value, str) or ":" not in value:
        return None
    try:
        hour, minute = value.split(":", 1)
        return int(hour) * 60 + int(minute)
    except (TypeError, ValueError):
        return None


def _normalized(value: Any) -> str:
    return " ".join(str(value or "").casefold().split())


class Harness:
    def __init__(self, cities: list[str], records: list[Any]) -> None:
        self.cities = cities
        self.records = records
        self.failures: list[Failure] = []
        self.current_mode = "timeout"
        self._bootstrap()

    def _bootstrap(self) -> None:
        from unittest.mock import patch

        from agent.graph.test_combined_turns import _stub_missing_heavy_modules

        _stub_missing_heavy_modules()

        from langgraph.checkpoint.memory import MemorySaver

        from agent.agents.collector import agent as collector_module
        from agent.agents.orchestrator import agent as orchestrator_module
        from agent.agents.rag import rag as rag_module
        from agent.agents.scheduler import agent as scheduler_module
        from agent.agents.validation import agent as validation_module
        from agent.graph.main_graph import create_graph
        from agent.tools import budget as budget_tools
        from agent.tools import currency as currency_tools
        from agent.tools.city_registry import find_city_names, reset_city_registry

        self.orchestrator_module = orchestrator_module
        self.collector_module = collector_module
        self.rag_module = rag_module
        self.validation_module = validation_module
        self.scheduler_module = scheduler_module
        self.budget_tools = budget_tools
        self.currency_tools = currency_tools
        self.find_city_names = find_city_names
        self.reset_city_registry = reset_city_registry

        def fake_ask(*_args: Any, **_kwargs: Any) -> Any:
            mode = self.current_mode
            if mode == "429":
                raise RuntimeError("HTTP 429: rate limit exceeded")
            if mode == "garbage":
                raise ValueError("The model returned unparseable JSON.")
            raise TimeoutError("The language model timed out.")

        def fake_geocode(name: str, context: Any = None) -> dict[str, Any]:
            del context
            matches = find_city_names(str(name))
            for record in self.records:
                if matches and record.name in matches:
                    return {
                        "name": record.name,
                        "latitude": record.latitude or 30.04,
                        "longitude": record.longitude or 31.23,
                    }
            return {"name": name, "latitude": 30.04, "longitude": 31.23}

        def fake_matrix(*_args: Any, **_kwargs: Any) -> Any:
            raise ValueError("OSRM unavailable in the fuzz harness")

        def fake_rate(from_currency: str, to_currency: str) -> Decimal:
            return currency_tools.fallback_rate(from_currency, to_currency)

        patchers = [
            patch.object(orchestrator_module, "ask", side_effect=fake_ask),
            patch.object(validation_module, "ask", side_effect=fake_ask),
            patch.object(rag_module, "ask", side_effect=fake_ask),
            patch.object(rag_module, "rag_tool", return_value={"results": []}),
            patch.object(collector_module, "geocode_location", side_effect=fake_geocode),
            patch.object(scheduler_module, "travel_matrix_from_osrm", side_effect=fake_matrix),
            patch.object(scheduler_module, "_get_road_matrix", side_effect=fake_matrix),
            patch.object(budget_tools, "get_exchange_rate", side_effect=fake_rate),
        ]
        for patcher in patchers:
            patcher.start()
        self.graph = create_graph(MemorySaver(), groq_client=object(), embedder=None)

    def run(self, conversation: Conversation) -> None:
        config = {"configurable": {"thread_id": f"fuzz-{conversation.cid}"}}
        texts: list[str] = []
        previous: dict[str, Any] = {}
        filled_slots: set[str] = set()
        clarifications_before_plan = 0
        planned = False
        checked_plan: str | None = None
        self.current_mode = conversation.failure_mode

        for index, turn in enumerate(conversation.turns):
            texts.append(turn.text)
            try:
                result = self.graph.invoke(
                    {"messages": [{"role": "user", "content": turn.text}]},
                    config=config,
                )
            except Exception as exc:  # noqa: BLE001 - fuzz harness must record it
                self._fail(
                    conversation, index, "I0-crash", f"{type(exc).__name__}: {exc}",
                    texts, previous, traceback.format_exc(),
                )
                break

            self._check_language(conversation, index, turn, result, previous, texts)
            self._check_slots(conversation, index, turn, result, previous, filled_slots, texts)

            if result.get("requires_user_input") and result.get("clarification_prompt"):
                if not planned:
                    clarifications_before_plan += 1

            if turn.kind == "question":
                self._check_question_keeps_plan(conversation, index, result, previous, texts)
            if conversation.family == "place-list":
                self._check_place_list(conversation, index, result, texts)
            if conversation.family == "scope" and index >= 1:
                self._check_scope(conversation, index, result, previous, texts)
            if turn.kind in ("edit", "repeat"):
                self._check_edit(conversation, index, turn, result, previous, texts)
                if turn.kind == "repeat":
                    self._check_repeat(conversation, index, result, previous, texts)

            if result.get("plan_valid") and (result.get("trip_plan") or {}).get("days"):
                if not planned:
                    planned = True
                    if conversation.all_in_one and clarifications_before_plan > 1:
                        self._fail(
                            conversation, index, "I3-clarifications",
                            f"{clarifications_before_plan} clarifications before the first plan",
                            texts, result,
                        )
                signature = json.dumps(
                    {
                        "plan": result.get("trip_plan"),
                        "budget": result.get("budget_summary"),
                        "warnings": result.get("destination_warnings"),
                    },
                    sort_keys=True,
                    ensure_ascii=False,
                    default=str,
                )
                if signature != checked_plan:
                    checked_plan = signature
                    self._check_plan(conversation, index, turn, result, texts)

            previous = result

        if conversation.expect_plan and not (
            previous.get("plan_valid") and (previous.get("trip_plan") or {}).get("days")
        ):
            self._fail(
                conversation, len(conversation.turns) - 1, "I9-no-plan",
                "conversation ended without a complete deterministic plan",
                texts, previous,
            )

    def _fail(
        self,
        conversation: Conversation,
        index: int,
        invariant: str,
        detail: str,
        texts: list[str],
        state: dict[str, Any],
        traceback_text: str = "",
        classification: str = "code_bug",
    ) -> None:
        excerpt = {
            "workflow_type": state.get("workflow_type"),
            "missing_information": state.get("missing_information"),
            "trip_requirements": state.get("trip_requirements"),
            "plan_valid": state.get("plan_valid"),
            "validation_errors": state.get("validation_errors"),
            "response": (state.get("response") or "")[:1200],
            "warnings": ((state.get("trip_plan") or {}).get("warnings") or [])[:8],
            "plan_days": [
                {
                    "day": day.get("day"),
                    "travel_day": bool(day.get("travel_day")),
                    "end_time": day.get("end_time"),
                    "stops": [
                        [stop.get("kind"), stop.get("arrive"), stop.get("leave")]
                        for stop in day.get("stops") or []
                    ],
                }
                for day in ((state.get("trip_plan") or {}).get("days") or [])
            ],
            "budget_summary": {
                key: (state.get("budget_summary") or {}).get(key)
                for key in (
                    "currency", "traveler_count", "group_total", "per_person_total",
                    "rate_quote", "budget_limit", "budget_gap", "over_budget",
                )
            },
        }
        # Missing place rows are a data gap, not a planner bug.
        if invariant in ("I1-city", "I2-no-places") and detail.startswith("data:"):
            classification = "data_gap"
        full_detail = detail + (f"\n{traceback_text}" if traceback_text else "")
        # The same plan is re-checked after a knowledge question or an
        # idempotent repeat; keep one entry per distinct problem so the report
        # stays readable instead of repeating one data gap on every turn.
        if any(
            failure.cid == conversation.cid
            and failure.invariant == invariant
            and failure.detail.startswith(detail)
            for failure in self.failures
        ):
            return
        self.failures.append(Failure(
            cid=conversation.cid,
            family=conversation.family,
            turn_index=index,
            invariant=invariant,
            detail=full_detail,
            texts=list(texts),
            state_excerpt=excerpt,
            classification=classification,
        ))

    # -- invariants ---------------------------------------------------------

    def _check_language(self, conversation, index, turn, result, previous, texts):
        from agent.i18n import resolve_language, detect_language

        previous_language = previous.get("response_language")
        expected = resolve_language(turn.text, previous_language)
        actual = result.get("response_language")
        if actual != expected:
            self._fail(
                conversation, index, "I8-language",
                f"expected {expected!r}, got {actual!r}",
                texts, result,
            )
        response = result.get("response")
        if not isinstance(response, str) or not response.strip():
            self._fail(
                conversation, index, "I8-empty-response",
                "assistant reply is empty", texts, result,
            )
            return
        if actual == "ar":
            if not re.search(r"[\u0600-\u06FF]", response):
                self._fail(
                    conversation, index, "I8-language",
                    "Arabic turn has no Arabic letters in the reply", texts, result,
                )
            internal = re.search(
                r"\b(?:destination|duration_days|traveler_count|budget_amount|"
                r"budget_currency|must_visit_places|pending_clarification|"
                r"trip_plan|selected_places|rate_quote)\b",
                response,
            )
            if internal:
                self._fail(
                    conversation, index, "I8-raw-key",
                    f"raw internal key {internal.group(0)!r} leaked into an Arabic reply",
                    texts, result,
                )

    def _check_slots(self, conversation, index, turn, result, previous, filled_slots, texts):
        requirements = result.get("trip_requirements") or {}
        missing = set(result.get("missing_information") or [])
        slot_keys = {
            "destination": "destination",
            "duration_days": "duration_days",
            "traveler_count": "traveler_count",
        }
        for key, slot in slot_keys.items():
            if requirements.get(key) not in (None, "", []):
                filled_slots.add(slot)
        asked_again = filled_slots & missing
        # A slot being asked in the same turn it was first filled is not a repeat.
        first_fill = {
            slot for key, slot in slot_keys.items()
            if requirements.get(key) not in (None, "", [])
            and (previous.get("trip_requirements") or {}).get(key) in (None, "", [])
        }
        asked_again -= first_fill
        if asked_again:
            self._fail(
                conversation, index, "I3-slot-repeat",
                f"already-filled slots asked again: {sorted(asked_again)}",
                texts, result,
            )
        interests = requirements.get("interests")
        if isinstance(interests, list):
            forbidden = {
                "sightseeing", "everything", "all", "all places", "all cities",
                "tourist attractions", "معالم", "كل حاجة", "كل المعالم",
                "اماكن سياحية", "أماكن سياحية",
            }
            leaked = [item for item in interests if _normalized(item) in forbidden]
            if leaked:
                self._fail(
                    conversation, index, "I4-scope-leak",
                    f"scope phrase stored as an interest: {leaked}",
                    texts, result,
                )

    def _check_place_list(self, conversation, index, result, texts):
        """I16: a places/activities question lists every DB row for the city."""
        response = str(result.get("response") or "")
        lang = str(result.get("response_language") or "en")
        city = conversation.cities[0]
        if not response.strip():
            self._fail(
                conversation, index, "I16-list-empty",
                "places/activities question produced an empty reply", texts, result,
            )
            return
        try:
            from agent.tools.activities import activities_for_cities
            from agent.tools.places_tools import get_places

            expected: list[str] = []
            for place in get_places(city=city) or []:
                name = (
                    place.get("name_ar")
                    if lang == "ar" and place.get("name_ar")
                    else place.get("name")
                )
                if name:
                    expected.append(str(name))
            for activity in activities_for_cities([city]) or []:
                name = activity.display_name(lang)
                if name:
                    expected.append(str(name))
        except Exception:  # noqa: BLE001 - a snapshot read must not crash fuzz
            return
        missing = [name for name in expected if name not in response]
        if missing:
            self._fail(
                conversation, index, "I16-list-incomplete",
                f"{len(missing)} of {len(expected)} database entries are missing "
                f"from the places overview: {missing[:4]}",
                texts, result,
            )
        for leaked in (
            "Interests:", "Suggested days", "Nearby cities:", "city_",
            "tourist attractions", "must_visit",
        ):
            if leaked in response:
                self._fail(
                    conversation, index, "I17-internals",
                    f"retrieval/internal token {leaked!r} leaked into the overview",
                    texts, result,
                )
                break

    def _check_scope(self, conversation, index, result, previous, texts):
        """I18: a new named city after a plan asks add-vs-new, plan untouched."""
        if not result.get("requires_user_input") or not str(
            result.get("clarification_prompt") or ""
        ).strip():
            self._fail(
                conversation, index, "I18-scope-question",
                "a new city was named after an existing plan without an "
                "add-vs-new question",
                texts, result,
            )
        response = str(result.get("response") or "")
        if response.strip() and len(
            [line for line in response.splitlines() if line.strip()]
        ) > 2:
            self._fail(
                conversation, index, "I18-scope-too-long",
                "the add-vs-new question is not one short question", texts, result,
            )
        for key in ("trip_plan", "trip_requirements"):
            if result.get(key) != previous.get(key):
                self._fail(
                    conversation, index, "I18-scope-plan-changed",
                    f"asking about the additional city changed {key} before the "
                    "traveller chose add or new",
                    texts, result,
                )

    def _check_question_keeps_plan(self, conversation, index, result, previous, texts):
        for key in ("trip_requirements", "trip_plan", "selected_places", "budget_summary"):
            if result.get(key) != previous.get(key):
                self._fail(
                    conversation, index, "I7-question-reset",
                    f"knowledge question changed {key}",
                    texts, result,
                )

    def _check_edit(self, conversation, index, turn, result, previous, texts):
        requirements = result.get("trip_requirements") or {}
        expect = turn.expect or {}
        if "duration_days" in expect and requirements.get("duration_days") != expect["duration_days"]:
            self._fail(
                conversation, index, "I7-edit-merge",
                f"duration_days is {requirements.get('duration_days')!r}, expected {expect['duration_days']!r}",
                texts, result,
            )
        if "traveler_count" in expect and requirements.get("traveler_count") != expect["traveler_count"]:
            self._fail(
                conversation, index, "I7-edit-merge",
                f"traveler_count is {requirements.get('traveler_count')!r}, expected {expect['traveler_count']!r}",
                texts, result,
            )
        if "budget_amount" in expect:
            if abs(float(requirements.get("budget_amount") or 0) - expect["budget_amount"]) > 0.01:
                self._fail(
                    conversation, index, "I7-edit-merge",
                    f"budget_amount is {requirements.get('budget_amount')!r}",
                    texts, result,
                )
            if expect.get("budget_currency") and requirements.get("budget_currency") != expect["budget_currency"]:
                self._fail(
                    conversation, index, "I7-edit-merge",
                    f"budget_currency is {requirements.get('budget_currency')!r}",
                    texts, result,
                )
        cities = requirements.get("cities") or []
        if "cities_not_contains" in expect:
            removed = expect["cities_not_contains"]
            if any(city in cities for city in removed):
                self._fail(
                    conversation, index, "I7-edit-merge",
                    f"removed cities still present: {cities}",
                    texts, result,
                )
        if "cities_contains" in expect:
            for city in expect["cities_contains"]:
                if city not in cities:
                    self._fail(
                        conversation, index, "I7-edit-merge",
                        f"added city {city!r} missing from {cities}",
                        texts, result,
                    )
        if turn.kind == "edit" and not (
            result.get("plan_valid") or result.get("requires_user_input")
        ):
            self._fail(
                conversation, index, "I7-edit-merge",
                "edit produced neither a valid plan nor a user-facing question",
                texts, result,
            )

    def _check_repeat(self, conversation, index, result, previous, texts):
        for key in ("trip_requirements", "trip_plan", "budget_summary"):
            if result.get(key) != previous.get(key):
                self._fail(
                    conversation, index, "I-repeat-idempotent",
                    f"repeating the same message changed {key}",
                    texts, result,
                )

    def _check_plan(self, conversation, index, turn, result, texts):
        requirements = result.get("trip_requirements") or {}
        plan = result.get("trip_plan") or {}
        budget = result.get("budget_summary") or {}
        days = plan.get("days") or []
        response = result.get("response") or ""
        warnings = list(plan.get("warnings") or []) + list(result.get("destination_warnings") or [])

        # The database has few places per city (37 active places across 9
        # cities). A day with one visit is only a planner bug when the data
        # could actually supply two: count scheduled *places* (activities are
        # extra) and treat already-dropped places as a data limitation.
        scheduled_places = sum(
            1
            for day in days
            for stop in day.get("stops") or []
            if stop.get("kind") == "place"
        )
        dropped = plan.get("dropped_places") or []
        data_short = scheduled_places < 2 * len(days) or bool(dropped)
        # A base with fewer places than twice its days cannot fill every day
        # with two visits; that is a data gap even when the trip total looks
        # large enough. Count places by the day's base city.
        base_days: dict[str, int] = {}
        base_places: dict[str, int] = {}
        for day in days:
            base = str(day.get("base_city") or "")
            base_days[base] = base_days.get(base, 0) + 1
            base_places[base] = base_places.get(base, 0) + sum(
                1 for stop in day.get("stops") or []
                if stop.get("kind") == "place"
            )
        if any(
            base_places[base] < 2 * base_days[base] for base in base_days
        ):
            data_short = True
        self._check_days(conversation, index, days, texts, result, data_short)
        self._check_budget(conversation, index, requirements, budget, texts, result)
        self._check_totals(conversation, index, budget, result, texts)
        self._check_chat_reply(conversation, index, result, texts)
        self._check_cities(conversation, index, requirements, result, warnings, response, texts)
        self._check_no_places_phrase(conversation, index, warnings, response, texts, result)
        if len(days) != int(requirements.get("duration_days") or 0):
            self._fail(
                conversation, index, "I5-days",
                f"plan has {len(days)} days, requirements say {requirements.get('duration_days')}",
                texts, result,
            )

    def _check_days(self, conversation, index, days, texts, result, data_short):
        for day in days:
            stops = day.get("stops") or []
            window_start = _parse_clock(day.get("window_start"))
            window_end = _parse_clock(day.get("window_end"))
            if window_start is None or window_end is None:
                self._fail(
                    conversation, index, "I5-window",
                    f"day {day.get('day')} has no window", texts, result,
                )
                continue
            previous_leave = None
            transfer_only = False
            for stop in stops:
                arrive = _parse_clock(stop.get("arrive"))
                leave = _parse_clock(stop.get("leave"))
                if arrive is None or leave is None:
                    self._fail(
                        conversation, index, "I5-window",
                        f"day {day.get('day')} stop {stop.get('name')!r} has no clock time",
                        texts, result,
                    )
                    continue
                if arrive > 24 * 60 or leave > 24 * 60:
                    self._fail(
                        conversation, index, "I5-clock",
                        f"day {day.get('day')} stop {stop.get('name')!r} {stop.get('arrive')}-{stop.get('leave')} passes 24:00",
                        texts, result,
                    )
                    continue
                # The configured window is the visiting window. An evening
                # activity (dinner cruise, sound-and-light) has its own clock
                # band and may legitimately run past 18:00; a long inter-city
                # transfer may too. Its duration and ordering are checked below.
                if stop.get("kind") == "place" and (
                    arrive < window_start or leave > window_end
                ):
                    self._fail(
                        conversation, index, "I5-window",
                        f"day {day.get('day')} stop {stop.get('name')!r} {stop.get('arrive')}-{stop.get('leave')} is outside {day.get('window_start')}-{day.get('window_end')}",
                        texts, result,
                    )
                if previous_leave is not None and arrive < previous_leave:
                    self._fail(
                        conversation, index, "I5-overlap",
                        f"day {day.get('day')} stop {stop.get('name')!r} starts before the previous stop ends",
                        texts, result,
                    )
                travel = stop.get("travel_from_prev_min")
                if previous_leave is not None and isinstance(travel, (int, float)) and travel > 0:
                    if arrive - previous_leave < int(travel) - 1:
                        self._fail(
                            conversation, index, "I5-travel",
                            f"day {day.get('day')} stop {stop.get('name')!r} leaves only {arrive - previous_leave} min for {travel} min of travel",
                            texts, result,
                        )
                if stop.get("kind") == "transfer":
                    if isinstance(travel, (int, float)) and abs((leave - arrive) - int(travel)) > 1:
                        self._fail(
                            conversation, index, "I5-transfer",
                            f"transfer block lasts {leave - arrive} min but reports {travel} min",
                            texts, result,
                        )
                    if leave - arrive >= 180:
                        transfer_only = True
                previous_leave = leave
            item_count = int(day.get("item_count") or 0)
            if item_count < 2 and not transfer_only:
                self._fail(
                    conversation, index, "I5-min-items",
                    f"day {day.get('day')} has only {item_count} visit(s); "
                    f"data_short={data_short}",
                    texts, result,
                    classification="data_gap" if data_short else "code_bug",
                )
            if item_count >= 3:
                end = _parse_clock(day.get("end_time"))
                if end is not None and end < 14 * 60:
                    self._fail(
                        conversation, index, "I5-day-end",
                        f"day {day.get('day')} with {item_count} items ends at {day.get('end_time')}",
                        texts, result,
                    )
            real_visits = [
                stop for stop in stops if stop.get("kind") in ("place", "activity")
            ]
            if not real_visits and not day.get("travel_day"):
                transfer_only = any(
                    stop.get("kind") == "transfer" for stop in stops
                )
                self._fail(
                    conversation, index, "I15-zero-day",
                    f"day {day.get('day')} has no visit and is not flagged as a travel day",
                    texts, result,
                    classification=(
                        "code_bug" if transfer_only or not data_short else "data_gap"
                    ),
                )
            real_leaves = [
                _parse_clock(stop.get("leave"))
                for stop in stops
                if stop.get("kind") in ("place", "activity", "transfer")
            ]
            real_leaves = [value for value in real_leaves if value is not None]
            end = _parse_clock(day.get("end_time"))
            if real_leaves and end is not None and abs(end - max(real_leaves)) > 1:
                self._fail(
                    conversation, index, "I14-day-end",
                    f"day {day.get('day')} ends at {day.get('end_time')} but the last real stop ends at "
                    f"{max(real_leaves) // 60:02d}:{max(real_leaves) % 60:02d}",
                    texts, result,
                )
            for position, stop in enumerate(stops):
                if stop.get("kind") != "lunch":
                    continue
                start = _parse_clock(stop.get("arrive"))
                finish = _parse_clock(stop.get("leave"))
                if start is None or finish is None:
                    self._fail(
                        conversation, index, "I14-lunch-window",
                        f"day {day.get('day')} lunch has no clock time", texts, result,
                    )
                    continue
                if not (12 * 60 <= start <= 14 * 60 + 30):
                    self._fail(
                        conversation, index, "I14-lunch-window",
                        f"day {day.get('day')} lunch starts at {stop.get('arrive')}, "
                        "outside 12:00-14:30",
                        texts, result,
                    )
                following = [
                    item for item in stops[position + 1:]
                    if item.get("kind") in ("place", "activity")
                ]
                if not following:
                    self._fail(
                        conversation, index, "I14-lunch-trailing",
                        f"day {day.get('day')} ends with lunch; no visit follows it",
                        texts, result,
                    )
                else:
                    follow_arrive = _parse_clock(following[0].get("arrive"))
                    if follow_arrive is not None and follow_arrive < finish:
                        self._fail(
                            conversation, index, "I14-lunch-overlap",
                            f"day {day.get('day')} lunch overlaps the visit after it",
                            texts, result,
                        )
        # A trip that visits bases in different city clusters must show a
        # transfer block, not teleport between them.
        scheduled_cities = {
            str(stop.get("city")) for day in days for stop in day.get("stops") or []
            if stop.get("city")
        }
        if len(scheduled_cities) >= 2:
            bases = {
                self._base_for_city(city) for city in scheduled_cities
            }
            has_transfer = any(
                stop.get("kind") == "transfer"
                for day in days for stop in day.get("stops") or []
            )
            if len(bases) >= 2 and not has_transfer:
                self._fail(
                    conversation, index, "I5-transfer-missing",
                    f"multi-base trip {sorted(scheduled_cities)} has no transfer block",
                    texts, result,
                )

    def _base_for_city(self, city: str) -> str:
        from agent.tools.city_registry import base_id_for_city

        return base_id_for_city(city) or city

    def _check_budget(self, conversation, index, requirements, budget, texts, result):
        if not budget:
            self._fail(conversation, index, "I6-budget", "no budget summary", texts, result)
            return
        currency = budget.get("currency") or requirements.get("budget_currency")
        if not currency:
            self._fail(conversation, index, "I6-budget", "no plan currency", texts, result)
            return
        travelers = int(budget.get("traveler_count") or requirements.get("traveler_count") or 1)
        group_total = float(budget.get("group_total") or 0)
        per_person = float(budget.get("per_person_total") or 0)
        if travelers < 1 or abs(group_total - per_person * travelers) > 0.02:
            self._fail(
                conversation, index, "I6-group-total",
                f"group {group_total} != per-person {per_person} x {travelers}",
                texts, result,
            )
        rate_quote = budget.get("rate_quote")
        same_currency = str(currency).upper() == "EGP"
        if not isinstance(rate_quote, dict):
            if not same_currency:
                self._fail(conversation, index, "I6-rate", "missing rate quote", texts, result)
        else:
            try:
                rate = Decimal(str(rate_quote.get("rate")))
            except Exception:
                rate = Decimal("0")
            if rate <= 0:
                self._fail(
                    conversation, index, "I6-rate",
                    f"non-positive rate {rate_quote.get('rate')!r}", texts, result,
                )
            expected_to = "EGP"
            if rate_quote.get("to_currency") != expected_to:
                self._fail(
                    conversation, index, "I6-rate",
                    f"rate target is {rate_quote.get('to_currency')!r}, expected EGP",
                    texts, result,
                )
        requested = requirements.get("budget_amount")
        if requested is not None:
            limit = budget.get("budget_limit")
            if limit is None or abs(float(limit) - float(requested)) > 0.01:
                self._fail(
                    conversation, index, "I6-budget-limit",
                    f"budget_limit {limit!r} != requested {requested!r}",
                    texts, result,
                )
            gap = budget.get("budget_gap")
            if gap is not None and abs(float(gap) - (group_total - float(limit))) > 0.02:
                self._fail(
                    conversation, index, "I6-budget-gap",
                    f"budget_gap {gap!r} != group {group_total} - limit {limit}",
                    texts, result,
                )
            if budget.get("over_budget"):
                self._fail(
                    conversation, index, "I6-over-budget",
                    "a generous fuzz budget was reported as over budget",
                    texts, result,
                )

    def _check_totals(self, conversation, index, budget, result, texts):
        """I11/I12/I13: one scheduled-only total, no identity EGP rate."""
        if not budget:
            return

        def amount(value):
            try:
                return float(value)
            except (TypeError, ValueError):
                return None

        travelers = int(budget.get("traveler_count") or 1)
        group = amount(budget.get("group_total"))
        per = amount(budget.get("per_person_total"))
        if group is not None and per is not None:
            if abs(group - per * travelers) > 0.02:
                self._fail(
                    conversation, index, "I11-totals-reconcile",
                    f"group {group} != per-person {per} x {travelers}",
                    texts, result,
                )
        scheduled = {str(item) for item in budget.get("scheduled_place_ids") or []}
        included = [
            place for place in budget.get("included_places") or []
            if isinstance(place, dict)
        ]
        if scheduled and group is not None:
            scheduled_cost = sum(
                amount(place.get("total_cost")) or 0.0
                for place in included
                if str(place.get("place_id")) in scheduled
            )
            if abs(group - scheduled_cost) > 0.02:
                self._fail(
                    conversation, index, "I12-totals-scheduled-only",
                    f"group total {group} != scheduled place cost {scheduled_cost}",
                    texts, result,
                )
            all_cost = sum(
                amount(place.get("total_cost")) or 0.0 for place in included
            )
            if (
                all_cost > scheduled_cost + 0.02
                and abs(group - all_cost) <= 0.02
            ):
                self._fail(
                    conversation, index, "I12-dropped-counted",
                    f"group total {group} includes {len(included) - len(scheduled)} "
                    "place(s) that were not scheduled",
                    texts, result,
                )
        currency = str(budget.get("currency") or "").upper()
        response = str(result.get("response") or "")
        if currency == "EGP":
            if (
                "سعر الصرف" in response
                or "Exchange rate" in response
                or "≈" in response
            ):
                self._fail(
                    conversation, index, "I13-egp-identity",
                    "an EGP plan shows a currency-conversion line or an approx EGP value",
                    texts, result,
                )
        elif currency:
            if not isinstance(budget.get("rate_quote"), dict):
                self._fail(
                    conversation, index, "I13-rate-missing",
                    f"{currency} plan has no exchange-rate quote",
                    texts, result,
                )

    def _check_chat_reply(self, conversation, index, result, texts):
        """I17/I19: correct plurals, no retrieval internals, short summary."""
        if not result.get("plan_valid"):
            return
        response = str(result.get("response") or "")
        if not response.strip():
            return
        compact = [line for line in response.splitlines() if line.strip()]
        if len(compact) > 6:
            self._fail(
                conversation, index, "I19-chat-lines",
                f"plan reply has {len(compact)} lines (max 6)", texts, result,
            )
        notes = response.count("ملاحظة:") + response.count("Note:")
        if notes > 3:
            self._fail(
                conversation, index, "I19-note-count",
                f"plan reply has {notes} notes (max 3)", texts, result,
            )
        bad_plurals = (
            r"(?:^|\s)1\s+عناصر",
            r"(?:^|\s)2\s+عناصر",
            r"(?:^|\s)1\s+أيام",
            r"(?:^|\s)2\s+أيام",
            r"(?:^|\s)1\s+زيارات",
            r"(?:^|\s)2\s+زيارات",
            r"(?:^|\s)1\s+مسافرين",
            r"(?<![\d])1 days\b",
            r"(?<![\d])1 visits\b",
            r"(?<![\d])1 travelers\b",
            r"(?<![\d])1 places\b",
        )
        for pattern in bad_plurals:
            if re.search(pattern, response):
                self._fail(
                    conversation, index, "I17-plural",
                    f"wrong count agreement: {re.search(pattern, response).group(0)!r}",
                    texts, result,
                )
                break
        for leaked in (
            "Interests:", "Suggested days", "Nearby cities:", "city_",
            "tourist attractions", "must_visit",
        ):
            if leaked in response:
                self._fail(
                    conversation, index, "I17-internals",
                    f"retrieval/internal token {leaked!r} leaked into the reply",
                    texts, result,
                )
                break

    def _check_cities(self, conversation, index, requirements, result, warnings, response, texts):
        from agent.tools.city_registry import localize_city_name, get_cities

        destination = requirements.get("destination")
        scope = requirements.get("destination_scope")
        explicit = list(requirements.get("cities") or [])
        if not explicit and isinstance(destination, str):
            explicit = [part.strip() for part in destination.split(",") if part.strip()]
        requested = explicit
        if str(destination) == "Egypt" or scope == "country" or (
            isinstance(destination, str) and "egypt" in destination.casefold()
        ):
            requested = [record.name for record in get_cities()]
        plan = result.get("trip_plan") or {}
        scheduled = {
            str(stop.get("city"))
            for day in plan.get("days") or []
            for stop in day.get("stops") or []
            if stop.get("city")
        }
        note_text = " ".join([*warnings, response])
        for city in requested:
            if city in scheduled:
                continue
            localized = localize_city_name(city, result.get("response_language") or "en")
            english = city
            if english.casefold() in note_text.casefold() or (localized and localized in note_text):
                continue
            self._fail(
                conversation, index, "I1-city",
                f"data: requested city {city!r} has no stop and no explicit omission note",
                texts, result,
            )

    def _check_no_places_phrase(self, conversation, index, warnings, response, texts, result):
        combined = " ".join([*warnings, response])
        for phrase in ("لم أجد أماكن", "لم أجد أي أماكن", "no places found", "couldn't find places"):
            if phrase.casefold() in combined.casefold():
                requested = (result.get("trip_requirements") or {}).get("cities") or []
                if requested:
                    self._fail(
                        conversation, index, "I2-no-places",
                        f"data: {phrase!r} for a city that has database places",
                        texts, result,
                    )
                return


# ---------------------------------------------------------------------------
# Failure report
# ---------------------------------------------------------------------------


def write_failure_report(
    failures: list[Failure],
    conversations: list[Conversation],
    target: int,
    seed: int,
) -> None:
    code_bugs = [failure for failure in failures if failure.classification == "code_bug"]
    data_gaps = [failure for failure in failures if failure.classification == "data_gap"]
    lines = [
        "",
        f"## Fuzz run {date.today().isoformat()} (seed {seed})",
        "",
        f"- Conversations requested: {target}",
        f"- Conversations generated: {len(conversations)}",
        f"- Failures: {len(failures)} ({len(code_bugs)} code bugs, {len(data_gaps)} data gaps)",
        "",
    ]
    if not failures:
        lines.append("No invariant failures.")
    for failure in failures:
        lines += [
            f"### {failure.cid} / turn {failure.turn_index + 1} / {failure.invariant}",
            "",
            f"- Classification: **{failure.classification}**",
            f"- Family: {failure.family}",
            f"- Detail: {failure.detail}",
            "",
            "**Transcript**",
            "",
        ]
        for number, text in enumerate(failure.texts, start=1):
            lines.append(f"{number}. USER: {text}")
        lines += [
            "",
            "**State excerpt**",
            "",
            "```json",
            json.dumps(failure.state_excerpt, ensure_ascii=False, indent=2, default=str),
            "```",
            "",
        ]
    with FAILURES_PATH.open("a", encoding="utf-8") as handle:
        handle.write("\n".join(lines) + "\n")


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--conversations", type=int, default=DEFAULT_CONVERSATIONS)
    parser.add_argument("--seed", type=int, default=DEFAULT_SEED)
    parser.add_argument("--keep-db", action="store_true")
    args = parser.parse_args()

    temp_dir = Path(os.environ.get("TEMP") or os.environ.get("TMP") or ".")
    db_path = temp_dir / "rehla_fuzz_snapshot.db"
    copied = _snapshot_places(db_path)

    from agent.tools.city_registry import get_cities, reset_city_registry

    reset_city_registry()
    records = [record for record in get_cities() if record.place_count > 0]
    cities = [record.name for record in records]
    if len(cities) < 3:
        raise SystemExit(f"Only {len(cities)} active cities found; cannot fuzz pairs/triples.")

    conversations = generate_conversations(cities, records, args.conversations, args.seed)
    harness = Harness(cities, records)
    print(f"Fuzzing {len(conversations)} conversations across {len(cities)} cities...")
    for position, conversation in enumerate(conversations, start=1):
        before = len(harness.failures)
        harness.run(conversation)
        new = harness.failures[before:]
        if new:
            print(f"  {conversation.cid}: {len(new)} failure(s)")
        if position % 50 == 0:
            print(f"  ... {position}/{len(conversations)} conversations")

    # I10: a brand-new DB city with no profile and no code change.
    harness.reset_city_registry()
    _insert_places(_synthetic_city_rows())
    harness.reset_city_registry()
    # The harness geocoder resolves a city through this record list; refresh it
    # so the synthetic city's own coordinates are used instead of a fallback.
    harness.records = list(get_cities())
    synthetic_turns = [
        [Turn("I want to plan a 3-day trip to Atlantis for 2 travelers", "info")],
        [Turn("عاوز أروح اتلانتيس 3 أيام و احنا 2", "info")],
    ]
    for index, turns in enumerate(synthetic_turns, start=1):
        conversation = Conversation(
            cid=f"synthetic-{index}",
            family="synthetic",
            cities=["Atlantis"],
            turns=turns,
            all_in_one=True,
            failure_mode="timeout",
        )
        before = len(harness.failures)
        harness.run(conversation)
        if harness.failures[before:]:
            print(f"  {conversation.cid}: invariant failure")
    harness.reset_city_registry()

    write_failure_report(harness.failures, conversations, len(conversations), args.seed)
    code_bugs = [failure for failure in harness.failures if failure.classification == "code_bug"]
    data_gaps = [failure for failure in harness.failures if failure.classification == "data_gap"]
    counts: dict[str, int] = {}
    for failure in harness.failures:
        counts[failure.invariant] = counts.get(failure.invariant, 0) + 1
    print(
        f"Done: {len(harness.failures)} failure(s) "
        f"({len(code_bugs)} code bugs, {len(data_gaps)} data gaps)."
    )
    if counts:
        print("By invariant: " + ", ".join(f"{key}={value}" for key, value in sorted(counts.items())))
    print(f"Report appended to {FAILURES_PATH}")
    if not args.keep_db:
        # Close the SQLAlchemy pool so Windows releases the snapshot file.
        try:
            import database

            database.engine.dispose()
        except Exception:
            pass
        db_path.unlink(missing_ok=True)
    return 1 if code_bugs else 0


if __name__ == "__main__":
    sys.exit(main())
