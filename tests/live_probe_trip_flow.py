"""Live Phase 5 trip-flow replay against the running backend.

Replays the exact real-chat session (T1-T7) that exposed the routing and
scheduling regressions, plus fresh sessions for "everything in Egypt", a
one-message "all cities" request, and mid-plan knowledge questions. Every raw
assistant reply is printed so the report can quote it unchanged.

Usage (from the repository root, with the backend running)::

    python tests/live_probe_trip_flow.py
"""

from __future__ import annotations

import argparse
import secrets
import sys
import time
from pathlib import Path

import requests

REPO = Path(__file__).resolve().parents[1]
BASE = "http://127.0.0.1:8000"
TRANSCRIPTS: list[str] = []


def emit(line: str = "") -> None:
    """Print and keep the line for the UTF-8 transcript file."""
    TRANSCRIPTS.append(line)
    print(line)


def login() -> requests.Session:
    session = requests.Session()
    email = f"qa.tripflow.{secrets.token_hex(4)}@rehla.test"
    password = "Qa!" + secrets.token_urlsafe(15)
    session.post(
        f"{BASE}/auth/signup",
        json={"name": "QA Trip Flow", "email": email, "password": password},
        timeout=60,
    ).raise_for_status()
    response = session.post(
        f"{BASE}/auth/login",
        json={"email": email, "password": password},
        timeout=60,
    )
    response.raise_for_status()
    session.headers["Authorization"] = f"Bearer {response.json()['access_token']}"
    return session


class Flow:
    def __init__(self, session: requests.Session) -> None:
        self.session = session
        self.chat_id: str | None = None
        self.sequence = 0

    def new_chat(self) -> None:
        self.chat_id = None

    def ask(self, label: str, message: str) -> dict:
        self.sequence += 1
        payload = {"message": message}
        if self.chat_id:
            payload["chat_id"] = self.chat_id
        started = time.monotonic()
        response = self.session.post(f"{BASE}/chats", json=payload, timeout=300)
        elapsed = time.monotonic() - started
        if response.status_code >= 400:
            emit(f"\n--- {label} FAILED {response.status_code}: {response.text[:500]}")
            return {}
        data = response.json()
        self.chat_id = str(data.get("chat_id") or self.chat_id or "")
        plan = data.get("trip_plan") or {}
        cities = [
            day.get("base_city")
            for day in plan.get("days") or []
            if day.get("base_city")
        ]
        dropped = [
            item.get("name") if isinstance(item, dict) else str(item)
            for item in plan.get("dropped_places") or []
        ]
        stops = [
            stop.get("name")
            for day in plan.get("days") or []
            for stop in day.get("stops") or []
            if stop.get("kind") == "place"
        ]
        emit(f"\n--- {label} ({elapsed:.1f}s) chat={self.chat_id}")
        emit(f"USER: {message}")
        emit(
            f"META: language={data.get('response_language')} "
            f"requires_user_input={data.get('requires_user_input')} "
            f"plan_days={len(plan.get('days') or [])} cities={cities} "
            f"warnings={len(data.get('warnings') or [])} "
            f"places={len(stops)} dropped={dropped}"
        )
        emit("ASSISTANT:")
        emit(str(data.get("message") or "").strip())
        return data


def plan_signature(data: dict) -> str:
    plan = data.get("trip_plan") or {}
    return "|".join(
        f"{day.get('day')}:{day.get('base_city')}:"
        + ",".join(stop.get("name") or "" for stop in day.get("stops") or [])
        for day in plan.get("days") or []
    )


def exact_session(flow: Flow) -> None:
    flow.new_chat()
    emit("\n" + "=" * 78)
    emit("EXACT REAL-CHAT SESSION (T1-T7)")
    emit("=" * 78)
    turns = [
        ("T1", "عاوز اعرف عن الاماكن الاثريه في الاقصر"),
        ("T2", "طيب عاوز تظبطلي رحله لمده يومين كاملين في الاقصر و اسوان"),
        (
            "T3",
            "15 ديسمبر و احنا 4 و احنا من السعوديه الميزانيه 1000 ريال و عاوز اشوف كل المعالم السياحيه في الاقصر و اسوان",
        ),
        ("T4", "عاوز اعرف عن الاماكن الاثريه في الاقصر و اسوان"),
        ("T5", "اديني خطه لمده 3 ايام بالاماكن الي اروحها و ايه الانشطه الي اعملها"),
        ("T6", "اديني خطه لمده 3 ايام بالاماكن الي اروحها و ايه الانشطه الي اعملها"),
        ("T7", "طيب انا عاوز الخطه يبقى فيها كل اماكن الاقصر و اسوان"),
    ]
    for label, message in turns:
        flow.ask(label, message)


def country_followups(flow: Flow) -> None:
    flow.new_chat()
    emit("\n" + "=" * 78)
    emit("FRESH SESSION: everything in Egypt, answered one by one")
    emit("=" * 78)
    first = flow.ask("E1", "عاوز اروح كل حاجة في مصر")
    if first.get("requires_user_input"):
        flow.ask("E2", "10 ايام")
        flow.ask("E3", "احنا 4 مسافرين")


def country_one_message(flow: Flow) -> None:
    flow.new_chat()
    emit("\n" + "=" * 78)
    emit("FRESH SESSION: all cities in one message")
    emit("=" * 78)
    flow.ask("A1", "عايز خطة لكل المدن في مصر 10 ايام لـ 4 مسافرين")


def mid_plan_questions(flow: Flow) -> None:
    flow.new_chat()
    emit("\n" + "=" * 78)
    emit("MID-PLAN QUESTIONS (Arabic plan)")
    emit("=" * 78)
    plan = flow.ask("Q0", "عاوز خطة 3 ايام في الاقصر لـ 2 مسافرين")
    before = plan_signature(plan)
    for label, question in (
        ("Q1", "والأسعار؟"),
        ("Q2", "هل احتاج فيزا؟"),
        ("Q3", "كم سعر تذكرة الكرنك؟"),
    ):
        answer = flow.ask(label, question)
        after = plan_signature(answer)
        emit(f"PLAN_UNCHANGED_AFTER_{label}: {before == after}")

    flow.new_chat()
    emit("\n" + "=" * 78)
    emit("MID-PLAN QUESTIONS (English plan)")
    emit("=" * 78)
    plan = flow.ask("Q4", "Plan 3 days in Luxor for 2 travelers")
    before = plan_signature(plan)
    for label, question in (
        ("Q5", "prices?"),
        ("Q6", "Do I need a visa?"),
        ("Q7", "How much is a Karnak ticket?"),
    ):
        answer = flow.ask(label, question)
        after = plan_signature(answer)
        emit(f"PLAN_UNCHANGED_AFTER_{label}: {before == after}")


def main() -> int:
    global BASE
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--base", default=BASE)
    args = parser.parse_args()
    BASE = args.base
    session = login()
    flow = Flow(session)
    exact_session(flow)
    country_followups(flow)
    country_one_message(flow)
    mid_plan_questions(flow)
    emit("\nLIVE_TRIP_FLOW_DONE")
    transcript_path = REPO / "TRIP_FLOW_TRANSCRIPTS.md"
    transcript_path.write_text(
        "# Live trip-flow transcripts (raw replies)\n\n```\n"
        + "\n".join(TRANSCRIPTS)
        + "\n```\n",
        encoding="utf-8",
    )
    print(f"Transcripts written to {transcript_path}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
