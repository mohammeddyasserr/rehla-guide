"""Live English verification probe for Rehla Guide.

Mirrors the Arabic live probe (``tests/live_probe_fuzz.py``) for English:
prices, opening hours, place-name spelling variants, city lists, follow-up
questions, planning invariants I11-I19, and out-of-scope questions.

Usage (from the repository root, with the backend running)::

    python tests/live_probe_english.py --label baseline
    python tests/live_probe_english.py --label final

Raw transcripts are appended to ``LIVE_PROBE_TRANSCRIPTS.md``. A machine
readable result is written under ``qa-artifacts/``. Both paths are git-ignored.
"""

from __future__ import annotations

import argparse
import json
import re
import secrets
import sys
import time
from dataclasses import dataclass, field
from datetime import date
from pathlib import Path
from typing import Any

import requests

REPO = Path(__file__).resolve().parents[1]
BACKEND = REPO / "backend"
for candidate in (REPO, REPO / "tests", BACKEND):
    if str(candidate) not in sys.path:
        sys.path.insert(0, str(candidate))

from fuzz_conversations import Conversation, Failure, Turn  # noqa: E402
from live_probe_fuzz import LiveProbe  # noqa: E402

BASE = "http://127.0.0.1:8000"
TRANSCRIPTS = REPO / "LIVE_PROBE_TRANSCRIPTS.md"
RESULT_DIR = REPO / "qa-artifacts"

_ARABIC = re.compile(r"[\u0600-\u06FF]")
_ARABIC_PUNCT = re.compile(r"[\u060c\u061b\u061f]")
_GAP_PHRASES = (
    "does not cover",
    "do not cover",
    "don't cover",
    "not in the knowledge base",
    "not available in the knowledge base",
    "no confirmed",
    "no ticket price",
    "no price",
    "not provided",
    "unknown",
    "couldn't find",
    "could not find",
    "do not have",
    "don't have",
    "cannot book",
    "can't book",
    "not able to book",
    "no information",
)


def login() -> requests.Session:
    session = requests.Session()
    email = f"qa.english.{secrets.token_hex(4)}@rehla.test"
    password = "Qa!" + secrets.token_urlsafe(15)
    signup = session.post(
        f"{BASE}/auth/signup",
        json={"name": "QA English", "email": email, "password": password},
        timeout=60,
    )
    signup.raise_for_status()
    response = session.post(
        f"{BASE}/auth/login",
        json={"email": email, "password": password},
        timeout=60,
    )
    response.raise_for_status()
    session.headers["Authorization"] = f"Bearer {response.json()['access_token']}"
    return session


@dataclass
class KnowledgeCase:
    cid: str
    category: str
    turns: list[dict[str, Any]] = field(default_factory=list)
    family: str = "knowledge"


def _knowledge_cases() -> list[KnowledgeCase]:
    cases: list[KnowledgeCase] = []
    prices = [
        ("en-price-karnak", "How much is a ticket to Karnak Temple?", ["220"], None),
        ("en-price-giza", "How much does it cost to enter the Giza Pyramids?", ["1000"], None),
        ("en-price-egyptian-museum", "What is the ticket price for the Egyptian Museum in Tahrir?", ["550"], None),
        ("en-price-gem", "How much is a ticket to the Grand Egyptian Museum?", ["1450"], None),
        ("en-price-abu-simbel", "What is the entrance fee for Abu Simbel Temples?", ["750"], None),
        ("en-price-philae", "How much is a ticket to Philae Temple?", ["550"], None),
        ("en-price-valley-kings", "What is the ticket price for the Valley of the Kings?", ["750"], None),
        ("en-price-qaitbay", "How much does the Citadel of Qaitbay cost?", ["60"], None),
        ("en-price-saqqara", "What is the entrance fee for Saqqara and the Step Pyramid?", ["600"], None),
        ("en-price-bibalex-unknown", "How much is a ticket to the Bibliotheca Alexandrina?", [], True),
        ("en-price-khan-unknown", "How much is a ticket to Khan El-Khalili Bazaar?", [], True),
    ]
    for cid, text, numbers, gap in prices:
        cases.append(KnowledgeCase(cid, "price", [{
            "text": text,
            "numbers": numbers,
            "gap": bool(gap),
            "no_intake": True,
            "citations": not gap,
        }]))
    hours = [
        ("en-hours-karnak", "What are the opening hours of Karnak Temple?", ["07:00", "17:00"], None),
        ("en-hours-luxor", "When does Luxor Temple open and close?", ["06:00", "21:00"], None),
        ("en-hours-egyptian-museum", "What are the opening hours of the Egyptian Museum in Tahrir?", ["09:00", "17:00"], None),
        ("en-hours-gem", "What time does the Grand Egyptian Museum open?", ["09:00", "18:00"], None),
        ("en-hours-saqqara", "What are the opening hours of Saqqara?", ["08:00", "16:00"], None),
        ("en-hours-abu-simbel", "When is Abu Simbel open?", ["06:00", "17:00"], None),
        ("en-hours-siwa", "What are the opening hours of the Temple of the Oracle of Amun?", ["08:00", "17:00"], None),
        ("en-hours-bibalex-unknown", "What are the opening hours of the Bibliotheca Alexandrina?", [], True),
    ]
    for cid, text, numbers, gap in hours:
        cases.append(KnowledgeCase(cid, "hours", [{
            "text": text,
            "numbers": numbers,
            "gap": bool(gap),
            "no_intake": True,
            "citations": not gap,
        }]))
    place_info = [
        ("en-info-khan-hyphen", "Tell me about Khan el-Khalili.", ["market", "bazaar", "Mamluk", "souvenir"]),
        ("en-info-khan-spaced", "Tell me about Khan El Khalili.", ["market", "bazaar", "Mamluk", "souvenir"]),
        ("en-info-khan-al", "Tell me about Khan al-Khalili.", ["market", "bazaar", "Mamluk", "souvenir"]),
        ("en-info-giza", "Tell me about the Giza Pyramids.", ["pyramid", "Sphinx", "Khufu"]),
        ("en-info-egyptian-museum", "Tell me about the Egyptian Museum.", ["Tahrir", "1902", "antiquit"]),
        ("en-info-nmec", "Tell me about the National Museum of Egyptian Civilization.", ["civilization", "mummy", "mummies", "museum"]),
        ("en-info-coptic", "Tell me about Coptic Cairo.", ["Hanging Church", "Ben Ezra", "Coptic"]),
        ("en-info-saint-catherine", "Tell me about Saint Catherine's Monastery.", ["monastery", "Mount Sinai", "Moses"]),
        ("en-info-gem", "Tell me about the Grand Egyptian Museum.", ["Tutankhamun", "Grand Staircase", "pyramid"]),
        ("en-info-luxor-temple", "Tell me about Luxor Temple.", ["temple", "Luxor", "Amenhotep"]),
    ]
    for cid, text, keywords in place_info:
        cases.append(KnowledgeCase(cid, "place-info", [{
            "text": text,
            "keywords": keywords,
            "no_intake": True,
            "citations": True,
        }]))
    city_lists = [
        ("en-list-cairo", "What places should I visit in Cairo?", "Cairo", [
            "Al-Azhar Mosque", "Al-Muizz Street",
            "Coptic Cairo (Hanging Church and Ben Ezra Synagogue)",
            "Egyptian Museum in Tahrir", "Khan El-Khalili Bazaar",
            "National Museum of Egyptian Civilization (NMEC)",
            "Saladin Citadel and Muhammad Ali Mosque",
            "Sultan Hassan Mosque and Madrasa",
        ]),
        ("en-list-luxor", "What are the must-see places in Luxor?", "Luxor", [
            "Karnak Temple Complex", "Luxor Temple",
            "Temple of Hatshepsut (Deir el-Bahari)", "Valley of the Kings",
            "Colossi of Memnon",
        ]),
        ("en-list-aswan", "What places are there in Aswan?", "Aswan", [
            "Abu Simbel Temples", "Aswan High Dam",
            "Nubian Villages and Elephantine Island", "Philae Temple",
        ]),
        ("en-list-alexandria", "What can I see in Alexandria?", "Alexandria", [
            "Bibliotheca Alexandrina",
            "Catacombs of Kom El-Shoqafa and Pompey's Pillar",
            "Citadel of Qaitbay",
        ]),
        ("en-list-hurghada", "What places are there in Hurghada?", "Hurghada", [
            "El Dahar (Old Town)", "Giftun Islands", "Hurghada Marina",
        ]),
        ("en-list-sharm", "What should I do in Sharm El-Sheikh?", "Sharm El-Sheikh", [
            "Naama Bay", "Ras Mohammed National Park", "Sharm El-Sheikh Old Market",
        ]),
        ("en-list-siwa", "What is there to see in Siwa Oasis?", "Siwa Oasis", [
            "Cleopatra's Spring", "Fatnas Island", "Shali Fortress",
            "Temple of the Oracle of Amun (Siwa)",
        ]),
        ("en-list-saint-catherine", "What places are in Saint Catherine?", "Saint Catherine", [
            "Nabi Harun (Aaron's Tomb)",
            "Saint Catherine's Monastery and Mount Sinai",
            "Wadi El-Arbaein (Valley of the Forty)",
        ]),
    ]
    for cid, text, city, names in city_lists:
        cases.append(KnowledgeCase(cid, "city-list", [{
            "text": text,
            "city": city,
            "expected_names": names,
            "no_intake": True,
            "citations": False,
        }]))
    cases += [
        KnowledgeCase("en-rec-cairo", "recommendation", [{
            "text": "Recommend things to do in Cairo.",
            "keywords": ["Cairo", "museum", "mosque", "bazaar", "pyramid"],
            "no_intake": True,
            "citations": False,
        }]),
        KnowledgeCase("en-rec-family", "recommendation", [{
            "text": "I want somewhere historical but suitable for children.",
            "keywords": ["pyramid", "museum", "Cairo", "Giza", "Luxor"],
            "no_intake": True,
            "citations": True,
        }]),
        KnowledgeCase("en-rec-luxor-mustsee", "recommendation", [{
            "text": "What are the must-see places in Luxor?",
            "keywords": ["Karnak", "Luxor Temple", "Valley of the Kings"],
            "no_intake": True,
            "citations": False,
        }]),
        KnowledgeCase("en-rec-giza", "recommendation", [{
            "text": "What should I see in Giza?",
            "keywords": ["pyramid", "Sphinx", "museum"],
            "no_intake": True,
            "citations": False,
        }]),
    ]
    cases += [
        KnowledgeCase("en-followup-karnak-hours-prices", "follow-up", [
            {"text": "What are the opening hours of Karnak Temple?", "numbers": ["07:00", "17:00"], "no_intake": True, "citations": True},
            {"text": "prices?", "numbers": ["220"], "no_intake": True, "citations": True},
        ]),
        KnowledgeCase("en-followup-giza-price-hours", "follow-up", [
            {"text": "How much is a ticket to the Giza Pyramids?", "numbers": ["1000"], "no_intake": True, "citations": True},
            {"text": "opening hours?", "numbers": ["07:00", "17:00"], "no_intake": True, "citations": True},
        ]),
        KnowledgeCase("en-followup-luxor-karnak", "follow-up", [
            {"text": "Tell me about Luxor Temple.", "keywords": ["Luxor", "temple"], "no_intake": True, "citations": True},
            {"text": "What about Karnak?", "numbers": ["220"], "keywords": ["Karnak"], "no_intake": True, "citations": True},
        ]),
    ]
    cases += [
        KnowledgeCase("en-out-visa", "out-of-scope", [{
            "text": "Do I need a visa for Egypt?", "gap": True, "no_intake": True, "citations": False,
        }]),
        KnowledgeCase("en-out-weather", "out-of-scope", [{
            "text": "What is the weather like in Cairo in July?", "gap": True, "no_intake": True, "citations": False,
        }]),
        KnowledgeCase("en-out-safety", "out-of-scope", [{
            "text": "Is it safe to travel in Egypt right now?", "gap": True, "no_intake": True, "citations": False,
        }]),
        KnowledgeCase("en-out-restaurant", "out-of-scope", [{
            "text": "What is the best restaurant in Cairo?", "gap": True, "no_intake": True, "citations": False,
        }]),
        KnowledgeCase("en-out-transport", "out-of-scope", [{
            "text": "How do I get from Cairo to Giza?",
            "require_any": ["road", "drive", "taxi", "metro", "route", "does not cover", "not in the knowledge base", "not available"],
            "no_intake": True,
            "citations": False,
        }]),
        KnowledgeCase("en-out-hotel", "out-of-scope", [{
            "text": "Can you book a hotel for me in Cairo?", "gap": True, "no_intake": True, "citations": False,
        }]),
        KnowledgeCase("en-out-hello", "small-talk", [{
            "text": "Hello", "no_intake": True, "citations": False,
        }]),
        KnowledgeCase("en-out-france", "small-talk", [{
            "text": "What is the capital of France?", "require_any": ["Egypt", "travel", "help"], "no_intake": True, "citations": False,
        }]),
    ]
    return cases


def _plan_cases() -> list[Conversation]:
    def conv(cid: str, family: str, cities: list[str], turns: list[Turn], days: int) -> Conversation:
        conversation = Conversation(
            cid=cid,
            family=family,
            cities=cities,
            turns=turns,
            all_in_one=True,
            failure_mode="timeout",
        )
        conversation.expected_days = days  # type: ignore[attr-defined]
        return conversation

    return [
        conv("en-plan-cairo-2", "single", ["Cairo"], [
            Turn("Plan 2 days in Cairo for 2 travelers.", "info"),
        ], 2),
        conv("en-plan-luxor-3", "single", ["Luxor"], [
            Turn("Plan 3 days in Luxor for 2 travelers.", "info"),
        ], 3),
        conv("en-plan-aswan-2", "single", ["Aswan"], [
            Turn("Plan 2 days in Aswan for 2 travelers.", "info"),
        ], 2),
        conv("en-plan-giza-1", "single", ["Giza"], [
            Turn("Plan 1 day in Giza for 2 travelers.", "info"),
        ], 1),
        conv("en-plan-alexandria-2", "single", ["Alexandria"], [
            Turn("Plan 2 days in Alexandria for 3 travelers.", "info"),
        ], 2),
        conv("en-plan-multi", "pair", ["Cairo", "Luxor"], [
            Turn("Plan 3 days in Cairo and Luxor for 2 travelers.", "info"),
        ], 3),
        conv("en-plan-budget-egp", "single", ["Cairo"], [
            Turn("Plan 2 days in Cairo for 2 travelers with a budget of 5000 EGP.", "info"),
        ], 2),
        conv("en-plan-budget-usd", "single", ["Luxor"], [
            Turn("Plan 2 days in Luxor for 2 travelers with a budget of 1000 USD.", "info"),
        ], 2),
        conv("en-plan-travelers", "single", ["Cairo"], [
            Turn("We are 3 travelers and want 2 days in Cairo.", "info"),
        ], 2),
        conv("en-plan-country", "country", [
            "Alexandria", "Aswan", "Cairo", "Giza", "Hurghada", "Luxor",
            "Saint Catherine", "Sharm El-Sheikh", "Siwa Oasis",
        ], [
            Turn("I want to see everything in Egypt for 10 days for 4 travelers.", "info"),
        ], 10),
        conv("en-plan-scope", "scope", ["Cairo", "Luxor"], [
            Turn("Plan 2 days in Cairo for 2 travelers.", "info"),
            Turn("Can you plan Luxor too?", "info"),
        ], 2),
        conv("en-plan-repeat", "single", ["Cairo"], [
            Turn("Plan 2 days in Cairo for 2 travelers.", "info"),
            Turn("Plan 2 days in Cairo for 2 travelers.", "repeat"),
        ], 2),
        conv("en-plan-edit", "single", ["Cairo"], [
            Turn("Plan 2 days in Cairo for 2 travelers.", "info"),
            Turn("make it 3 days", "edit", {"duration_days": 3}),
        ], 3),
        conv("en-plan-interest", "single", ["Cairo"], [
            Turn("Plan 3 days in Cairo for 2 travelers interested in Islamic history.", "info"),
        ], 3),
    ]


class EnglishLiveProbe(LiveProbe):
    """LiveProbe plus English-only output checks."""

    last_payload: dict[str, Any] | None = None

    def ask(self, chat_id: str | None, text: str, timeout: int = 300) -> dict:
        data = super().ask(chat_id, text, timeout=timeout)
        self.last_payload = data
        return data

    def _check_language(self, conversation, index, turn, data, texts):
        super()._check_language(conversation, index, turn, data, texts)
        message = str(data.get("message") or "")
        if data.get("response_language") == "en":
            match = _ARABIC.search(message)
            if match:
                self._fail(
                    conversation, index, "EN-arabic-script",
                    f"English reply contains Arabic script near {message[max(0, match.start() - 30):match.start() + 40]!r}",
                    texts, data,
                )
            punct = _ARABIC_PUNCT.search(message)
            if punct:
                self._fail(
                    conversation, index, "EN-arabic-punctuation",
                    f"English reply contains Arabic punctuation {punct.group(0)!r}",
                    texts, data,
                )

    def run(self, conversation: Conversation) -> None:
        super().run(conversation)
        expected_days = getattr(conversation, "expected_days", None)
        final = self.last_payload or {}
        plan = final.get("trip_plan") or {}
        days = plan.get("days") or []
        if expected_days is not None and len(days) != expected_days:
            self._fail(
                conversation, len(conversation.turns) - 1, "EN-plan-days",
                f"expected {expected_days} day(s), got {len(days)}",
                [turn.text for turn in conversation.turns], final,
                classification="data_gap" if conversation.family == "country" else "code_bug",
            )


def _check_knowledge_turn(
    probe: EnglishLiveProbe,
    case: KnowledgeCase,
    index: int,
    turn: dict[str, Any],
    data: dict[str, Any],
    texts: list[str],
) -> None:
    message = str(data.get("message") or "")
    if data.get("response_language") != "en":
        probe._fail(case, index, "EN-language", f"response_language={data.get('response_language')!r}", texts, data)
    if _ARABIC.search(message):
        probe._fail(case, index, "EN-arabic-script", "English reply contains Arabic script", texts, data)
    if _ARABIC_PUNCT.search(message):
        probe._fail(case, index, "EN-arabic-punctuation", "English reply contains Arabic punctuation", texts, data)
    if turn.get("no_intake") and data.get("requires_user_input"):
        probe._fail(case, index, "EN-unexpected-intake", "knowledge/recommendation question asked a trip-intake question", texts, data)
    if turn.get("gap"):
        if not any(phrase in message.casefold() for phrase in _GAP_PHRASES):
            probe._fail(case, index, "EN-gap-not-named", "unknown data was not named as a gap", texts, data)
    numbers = turn.get("numbers") or []
    if numbers and not any(number in message for number in numbers):
        probe._fail(case, index, "EN-missing-fact", f"expected one of {numbers} in the reply", texts, data)
    keywords = turn.get("keywords") or []
    if keywords and not any(keyword.casefold() in message.casefold() for keyword in keywords):
        probe._fail(case, index, "EN-missing-topic", f"expected one of {keywords} in the reply", texts, data)
    require_any = turn.get("require_any") or []
    if require_any and not any(item.casefold() in message.casefold() for item in require_any):
        probe._fail(case, index, "EN-missing-topic", f"expected one of {require_any} in the reply", texts, data)
    expected_names = turn.get("expected_names") or []
    if expected_names:
        missing = [name for name in expected_names if name not in message]
        if missing:
            probe._fail(case, index, "EN-list-incomplete", f"missing database entries: {missing[:4]}", texts, data)
    if turn.get("citations") and not (data.get("citations") or []):
        probe._fail(case, index, "EN-no-citations", "grounded knowledge answer has no citations", texts, data)


def _run_knowledge_case(probe: EnglishLiveProbe, case: KnowledgeCase) -> None:
    chat_id: str | None = None
    texts: list[str] = []
    previous: dict[str, Any] | None = None
    for index, turn in enumerate(case.turns):
        texts.append(turn["text"])
        data = probe.ask(chat_id, turn["text"])
        chat_id = str(data.get("chat_id") or chat_id or "")
        probe.transcripts.append(
            f"### {case.cid} turn {index + 1}\n"
            f"USER: {turn['text']}\n"
            f"ASSISTANT ({data.get('_elapsed', 0):.1f}s, {data.get('response_language')}, "
            f"intake={data.get('requires_user_input')}, citations={len(data.get('citations') or [])}):\n"
            f"{(data.get('message') or '').strip()}\n"
        )
        _check_knowledge_turn(probe, case, index, turn, data, texts)
        if turn.get("plan_unchanged") and previous is not None:
            if data.get("trip_plan") != previous.get("trip_plan"):
                probe._fail(case, index, "EN-plan-changed", "knowledge question changed the plan", texts, data)
        previous = data


def report(
    probe: EnglishLiveProbe,
    cases: list[KnowledgeCase],
    plans: list[Conversation],
    label: str,
) -> dict[str, Any]:
    failures = probe.failures
    code = [failure for failure in failures if failure.classification == "code_bug"]
    data_gaps = [failure for failure in failures if failure.classification == "data_gap"]
    counts: dict[str, int] = {}
    for failure in failures:
        counts[failure.invariant] = counts.get(failure.invariant, 0) + 1
    total_turns = sum(len(case.turns) for case in cases) + sum(len(plan.turns) for plan in plans)
    summary = {
        "label": label,
        "date": date.today().isoformat(),
        "knowledge_cases": len(cases),
        "plan_cases": len(plans),
        "turns": total_turns,
        "failures": len(failures),
        "code_bugs": len(code),
        "data_gaps": len(data_gaps),
        "by_invariant": counts,
        "failures_detail": [
            {
                "cid": failure.cid,
                "turn": failure.turn_index + 1,
                "invariant": failure.invariant,
                "classification": failure.classification,
                "detail": failure.detail,
                "texts": failure.texts,
            }
            for failure in failures
        ],
    }

    RESULT_DIR.mkdir(exist_ok=True)
    (RESULT_DIR / f"english_{label}.json").write_text(
        json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8"
    )

    lines = [
        "",
        f"## English live probe {label} ({summary['date']})",
        "",
        f"- Knowledge conversations: {len(cases)}",
        f"- Plan conversations: {len(plans)}",
        f"- Total turns: {total_turns}",
        f"- Failures: {len(failures)} ({len(code)} code bugs, {len(data_gaps)} data gaps)",
        f"- By invariant: {', '.join(f'{key}={value}' for key, value in sorted(counts.items())) or 'none'}",
        "",
    ]
    for failure in failures:
        lines += [
            f"### {failure.cid} / turn {failure.turn_index + 1} / {failure.invariant}",
            "",
            f"- Classification: **{failure.classification}**",
            f"- Detail: {failure.detail}",
            "",
        ]
        lines += [f"{number}. USER: {text}" for number, text in enumerate(failure.texts, start=1)]
        lines.append("")
    with TRANSCRIPTS.open("a", encoding="utf-8") as handle:
        handle.write("\n".join(lines) + "\n")
    return summary


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--label", default="run")
    args = parser.parse_args()

    from agent.tools.activities import all_activities
    from agent.tools.city_registry import get_cities, reset_city_registry
    from agent.tools.places_tools import get_places

    reset_city_registry()
    records = [record for record in get_cities() if record.place_count > 0]
    all_places = get_places() or []
    activities = all_activities()
    knowledge = _knowledge_cases()
    plans = _plan_cases()

    session = login()
    probe = EnglishLiveProbe(session, records, all_places=all_places, all_activities=activities)
    plan_cids = {conversation.cid for conversation in plans}
    print(f"English probe: {len(knowledge)} knowledge + {len(plans)} plan conversations")
    for index, case in enumerate(knowledge, start=1):
        before = len(probe.failures)
        _run_knowledge_case(probe, case)
        print(f"  {case.cid}: {len(probe.failures) - before} failure(s)")
        if index % 10 == 0:
            print(f"  ... {index}/{len(knowledge)} knowledge")
    for index, conversation in enumerate(plans, start=1):
        before = len(probe.failures)
        probe.run(conversation)
        print(f"  {conversation.cid}: {len(probe.failures) - before} failure(s)")
        if index % 5 == 0:
            print(f"  ... {index}/{len(plans)} plans")

    # Keep the report/transcripts free of any accidental duplicate plan ids.
    assert not (plan_cids & {case.cid for case in knowledge})
    summary = report(probe, knowledge, plans, args.label)
    print(
        f"Done: {summary['failures']} failure(s) "
        f"({summary['code_bugs']} code bugs, {summary['data_gaps']} data gaps)"
    )
    print(f"Raw results: qa-artifacts/english_{args.label}.json")
    print(f"Transcripts appended to: {TRANSCRIPTS.name}")
    return 1 if summary["code_bugs"] else 0


if __name__ == "__main__":
    sys.exit(main())
