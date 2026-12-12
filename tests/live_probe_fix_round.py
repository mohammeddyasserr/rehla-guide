"""Live before/after replay for the real-chat defects D1-D10.

Three fresh sessions (A, B, C) re-run the turns that exposed the defects. Every
raw assistant reply is printed and saved to ``FIX_ROUND_TRANSCRIPTS.md`` so the
report can quote it unchanged. Each defect gets a yes/no verdict, where "yes"
means *the defect still reproduces* (the probe fails that check).

Usage (from the repository root, with the backend running)::

    python tests/live_probe_fix_round.py

A: Arabic Cairo family plan with an EGP budget (D1 totals, D8 Arabic/plurals,
   D8 short chat reply, EGP identity rate).
B: English Luxor must-see plan and Cairo Islamic-area plan (D2 lunch/day end,
   D4 must-sees/empty days, D5 chronology, D6 same-area grouping).
C: Aswan plan then a new city and a DB places question (D9 scope question,
   D10 complete list from the database).
"""

from __future__ import annotations

import argparse
import json
import re
import secrets
import sys
import time
from datetime import date, datetime, timezone
from pathlib import Path

import requests

REPO = Path(__file__).resolve().parents[1]
BASE = "http://127.0.0.1:8000"
TRANSCRIPT_PATH = REPO / "FIX_ROUND_TRANSCRIPTS.md"
LINES: list[str] = []
RESULTS: list[tuple[str, bool, str]] = []


def emit(line: str = "") -> None:
    LINES.append(line)
    try:
        print(line)
    except UnicodeEncodeError:
        print(line.encode("utf-8", "replace").decode("utf-8", "replace"))


def login(label: str) -> requests.Session:
    session = requests.Session()
    for attempt in range(3):
        email = f"qa.fixround.{label}.{secrets.token_hex(4)}@rehla.test"
        password = "Qa!" + secrets.token_urlsafe(15)
        try:
            signup = session.post(
                f"{BASE}/auth/signup",
                json={"name": f"QA Fix {label}", "email": email, "password": password},
                timeout=60,
            )
            signup.raise_for_status()
            response = session.post(
                f"{BASE}/auth/login",
                json={"email": email, "password": password},
                timeout=60,
            )
            response.raise_for_status()
        except requests.RequestException as exc:
            print(f"auth attempt {attempt + 1} failed: {exc}")
            time.sleep(3 * (attempt + 1))
            continue
        session.headers["Authorization"] = f"Bearer {response.json()['access_token']}"
        return session
    raise SystemExit(f"Could not authenticate for session {label}.")


def check(defect: str, ok: bool, detail: str) -> None:
    RESULTS.append((defect, ok, detail))
    emit(f"  [{'PASS' if ok else 'FAIL'}] {defect}: {detail}")


def _clock(value: str | None) -> int | None:
    if not isinstance(value, str) or ":" not in value:
        return None
    try:
        hour, minute = value.split(":", 1)
        return int(hour) * 60 + int(minute)
    except (TypeError, ValueError):
        return None


def _compact(message: str) -> list[str]:
    return [line for line in message.splitlines() if line.strip()]


def _stops(day: dict) -> list[dict]:
    return [stop for stop in day.get("stops") or [] if isinstance(stop, dict)]


def _visits(day: dict) -> list[dict]:
    return [stop for stop in _stops(day) if stop.get("kind") in ("place", "activity")]


class Chat:
    def __init__(self, session: requests.Session, scenario: str) -> None:
        self.session = session
        self.scenario = scenario
        self.chat_id: str | None = None
        self.turn = 0

    def ask(self, label: str, message: str, timeout: int = 300) -> dict:
        self.turn += 1
        payload = {"message": message}
        if self.chat_id:
            payload["chat_id"] = self.chat_id
        started = time.monotonic()
        response = None
        for attempt in range(3):
            try:
                response = self.session.post(
                    f"{BASE}/chats", json=payload, timeout=timeout
                )
            except requests.RequestException as exc:
                if attempt == 2:
                    emit(f"\n--- {self.scenario} {label} TRANSPORT ERROR: {exc}")
                    return {}
                time.sleep(5 * (attempt + 1))
                continue
            if response.status_code not in {502, 503, 504} or attempt == 2:
                break
            time.sleep(5 * (attempt + 1))
        elapsed = time.monotonic() - started
        if response is None:
            emit(f"\n--- {self.scenario} {label} TRANSPORT ERROR: no response")
            return {}
        if response.status_code >= 400:
            emit(
                f"\n--- {self.scenario} {label} FAILED {response.status_code}: "
                f"{response.text[:500]}"
            )
            return {}
        data = response.json()
        self.chat_id = str(data.get("chat_id") or self.chat_id or "")
        plan = data.get("trip_plan") or {}
        days = plan.get("days") or []
        emit(f"\n--- {self.scenario} {label} ({elapsed:.1f}s) chat={self.chat_id}")
        emit(f"USER: {message}")
        emit(
            f"META: language={data.get('response_language')} "
            f"requires_user_input={data.get('requires_user_input')} "
            f"days={len(days)} warnings={len(data.get('warnings') or [])}"
        )
        emit("ASSISTANT:")
        emit(str(data.get("message") or "").strip())
        return data


# ---------------------------------------------------------------------------
# Scenario A: Arabic, Cairo, family, EGP budget
# ---------------------------------------------------------------------------


def scenario_a() -> None:
    emit("\n" + "=" * 78)
    emit("SCENARIO A - Arabic Cairo family plan with an EGP budget")
    emit("=" * 78)
    chat = Chat(login("a"), "A")
    data = chat.ask(
        "A1",
        "عايز خطة 5 أيام في القاهرة لـ 4 أفراد والميزانية 50000 جنيه",
    )
    if not data:
        check("A-response", False, "no reply from the backend")
        return

    message = str(data.get("message") or "")
    budget = data.get("budget_summary") or {}
    currency = str(budget.get("currency") or "").upper()
    travelers = int(budget.get("traveler_count") or 1)
    group = budget.get("group_total")
    per = budget.get("per_person_total")

    # D1 - one totals function: per-person x travelers == group exactly.
    if group is None or per is None:
        check("D1-totals", False, "budget payload has no per-person/group total")
    else:
        check(
            "D1-totals",
            abs(float(group) - float(per) * travelers) <= 0.02,
            f"group={group} per_person={per} travelers={travelers}",
        )

    # D1 - totals come from scheduled visits only.
    scheduled = {str(item) for item in budget.get("scheduled_place_ids") or []}
    included = [
        place for place in budget.get("included_places") or []
        if isinstance(place, dict)
    ]
    scheduled_cost = sum(
        float(place.get("total_cost") or 0)
        for place in included
        if str(place.get("place_id") or place.get("id")) in scheduled
    )
    all_cost = sum(float(place.get("total_cost") or 0) for place in included)
    if group is not None and scheduled:
        check(
            "D1-scheduled-only",
            abs(float(group) - scheduled_cost) <= 0.02,
            f"group={group} scheduled={round(scheduled_cost, 2)} "
            f"included={round(all_cost, 2)} scheduled_ids={len(scheduled)}",
        )

    # D1 - an EGP plan never shows an identity exchange rate or EGP conversion.
    check(
        "D1-egp-rate",
        not (
            "سعر الصرف" in message
            or "Exchange rate" in message
            or "≈" in message
        ),
        "no exchange-rate line and no (≈ ... EGP) in an EGP plan",
    )
    check("A-egp-currency", currency == "EGP", f"currency={currency}")

    # D8 - Arabic-only user facing text.
    arabic = sum(1 for char in message if "\u0600" <= char <= "\u06FF")
    english_markers = [
        marker for marker in (
            "Per person", "Group", "Prices are", "I prepared", "Note:",
            "budget", "travelers",
        )
        if marker in message
    ]
    check(
        "D8-arabic-only",
        arabic > 0 and not english_markers,
        f"arabic_letters={arabic} english_markers={english_markers}",
    )

    # D8 - short reply with at most three notes.
    lines = _compact(message)
    notes = message.count("ملاحظة:") + message.count("Note:")
    check("D8-short-reply", len(lines) <= 6, f"{len(lines)} non-empty lines")
    check("D8-note-cap", notes <= 3, f"{notes} notes")

    # D8 - correct Arabic count agreement.
    bad = re.search(
        r"(?:^|\s)(?:1|2)\s+(?:عناصر|أيام|زيارات|مسافرين)",
        message,
    )
    check("D8-plurals", bad is None, f"bad_agreement={bad.group(0) if bad else None}")

    # D4 - no empty day in a normal-data city.
    days = (data.get("trip_plan") or {}).get("days") or []
    empty = [
        day.get("day") for day in days
        if not any(stop.get("kind") in ("place", "activity") for stop in _stops(day))
        and not day.get("travel_day")
    ]
    check("D4-empty-days", not empty, f"empty_days={empty}")


# ---------------------------------------------------------------------------
# Scenario B: English Luxor must-sees + Cairo Islamic-area grouping
# ---------------------------------------------------------------------------

LUXOR_MUST_SEES = (
    "Karnak", "Luxor Temple", "Valley of the Kings", "Hatshepsut", "Memnon",
)
ISLAMIC_CAIRO = ("Al-Azhar", "Khan El-Khalili", "Al-Muizz")


def _check_day_mechanics(label: str, data: dict) -> None:
    days = (data.get("trip_plan") or {}).get("days") or []
    lunch_errors: list[str] = []
    end_errors: list[str] = []
    clock_errors: list[str] = []
    for day in days:
        stops = _stops(day)
        for position, stop in enumerate(stops):
            arrive = _clock(stop.get("arrive"))
            leave = _clock(stop.get("leave"))
            if arrive is None or leave is None or leave < arrive or leave > 24 * 60:
                clock_errors.append(
                    f"day {day.get('day')} {stop.get('name')!r} "
                    f"{stop.get('arrive')}-{stop.get('leave')}"
                )
                continue
            if stop.get("kind") != "lunch":
                continue
            if not (12 * 60 <= arrive <= 14 * 60 + 30):
                lunch_errors.append(
                    f"day {day.get('day')} lunch starts {stop.get('arrive')}"
                )
            following = [
                item for item in stops[position + 1:]
                if item.get("kind") in ("place", "activity")
            ]
            if not following:
                lunch_errors.append(f"day {day.get('day')} ends with lunch")
            else:
                follow_arrive = _clock(following[0].get("arrive"))
                if follow_arrive is not None and follow_arrive < leave:
                    lunch_errors.append(
                        f"day {day.get('day')} lunch overlaps the next visit"
                    )
        real_leaves = [
            _clock(stop.get("leave"))
            for stop in stops
            if stop.get("kind") in ("place", "activity", "transfer")
        ]
        real_leaves = [value for value in real_leaves if value is not None]
        end = _clock(day.get("end_time"))
        if real_leaves and end is not None and abs(end - max(real_leaves)) > 1:
            end_errors.append(
                f"day {day.get('day')} end={day.get('end_time')} "
                f"last_stop={max(real_leaves) // 60:02d}:{max(real_leaves) % 60:02d}"
            )
    check(f"{label}-lunch", not lunch_errors, f"errors={lunch_errors}")
    check(f"{label}-day-end", not end_errors, f"errors={end_errors}")
    check(f"{label}-clock", not clock_errors, f"errors={clock_errors}")


def scenario_b() -> None:
    emit("\n" + "=" * 78)
    emit("SCENARIO B - English Luxor must-sees, then Cairo Islamic area")
    emit("=" * 78)
    chat = Chat(login("b"), "B")

    luxor = chat.ask(
        "B1",
        "Plan 3 days in Luxor for 2 travelers and include the must-see sights",
    )
    if not luxor:
        check("B-response", False, "no Luxor reply from the backend")
        return
    _check_day_mechanics("B-luxor", luxor)

    plan_days = (luxor.get("trip_plan") or {}).get("days") or []
    names = " | ".join(
        str(stop.get("name") or "")
        for day in plan_days
        for stop in _stops(day)
    )
    found = [name for name in LUXOR_MUST_SEES if name.casefold() in names.casefold()]
    check(
        "D4-must-sees",
        len(found) >= 3,
        f"must-sees in plan ({len(found)}/{len(LUXOR_MUST_SEES)}): {found}",
    )
    empty = [
        day.get("day") for day in plan_days
        if not any(stop.get("kind") in ("place", "activity") for stop in _stops(day))
        and not day.get("travel_day")
    ]
    check("D4-empty-days", not empty, f"empty_days={empty}")
    check(
        "B-duration",
        len(plan_days) == 3,
        f"days={len(plan_days)} requested=3",
    )

    # D5 - stops are chronological and never run past 24:00 (checked above);
    # a day must not bounce between bases.
    bases = [day.get("base_city") for day in plan_days]
    check("D5-bases", len(set(bases)) <= 1, f"bases={sorted(set(bases))}")

    # D6 - Islamic Cairo places that are scheduled must share one day.
    cairo = chat.ask(
        "B2",
        "Now plan 3 days in Cairo for 2 travelers",
    )
    if cairo and cairo.get("requires_user_input"):
        cairo = chat.ask("B3", "Start a new plan")
    if cairo and (cairo.get("trip_plan") or {}).get("days"):
        _check_day_mechanics("B-cairo", cairo)
        scheduled_places = [
            stop
            for day in (cairo.get("trip_plan") or {}).get("days") or []
            for stop in _stops(day)
            if stop.get("kind") == "place"
        ]
        check(
            "B-cairo-scheduled-places",
            len(scheduled_places) >= 2,
            f"scheduled_places={len(scheduled_places)}",
        )
        day_of: dict[str, int] = {}
        for day in (cairo.get("trip_plan") or {}).get("days") or []:
            for stop in _stops(day):
                name = str(stop.get("name") or "")
                for area in ISLAMIC_CAIRO:
                    if area.casefold() in name.casefold():
                        day_of.setdefault(area, day.get("day"))
        grouped = len(day_of) >= 2 and len(set(day_of.values())) <= 1
        check(
            "D6-islamic-cairo",
            grouped,
            f"day_by_place={day_of}"
            + ("" if len(day_of) >= 2 else " (fewer than 2 scheduled)"),
        )


# ---------------------------------------------------------------------------
# Scenario C: D9 scope question, then D10 database list
# ---------------------------------------------------------------------------


def scenario_c() -> None:
    emit("\n" + "=" * 78)
    emit("SCENARIO C - new city after a plan, then a database places question")
    emit("=" * 78)
    chat = Chat(login("c"), "C")

    aswan = chat.ask("C1", "Plan 2 days in Aswan for 2 travelers")
    if not aswan:
        check("C-response", False, "no Aswan reply from the backend")
        return
    before = json.dumps(
        (aswan.get("trip_plan") or {}).get("days") or [],
        sort_keys=True,
        ensure_ascii=False,
    )

    scope = chat.ask("C2", "And can you plan Luxor?")
    if not scope:
        check("D9-scope", False, "no reply to the new city")
        return
    scope_message = str(scope.get("message") or "")
    check(
        "D9-scope-question",
        bool(scope.get("requires_user_input"))
        and "?" in scope_message
        and "Luxor" in scope_message,
        f"requires_user_input={scope.get('requires_user_input')} "
        f"message={scope_message[:160]!r}",
    )
    after = json.dumps(
        (scope.get("trip_plan") or {}).get("days") or [],
        sort_keys=True,
        ensure_ascii=False,
    )
    check("D9-old-plan-kept", before == after, "the old plan is unchanged")

    new_plan = chat.ask("C3", "Start a new plan")
    if new_plan:
        plan = new_plan.get("trip_plan") or {}
        plan_cities = {
            str(day.get("base_city") or "") for day in plan.get("days") or []
        }
        check(
            "D9-new-plan-cities",
            plan_cities == {"Luxor"},
            f"plan_cities={plan_cities}",
        )

    overview = chat.ask(
        "C4",
        "What places and activities are there in Luxor?",
    )
    if overview:
        text = str(overview.get("message") or "")
        expected = ["Karnak", "Luxor Temple", "Valley of the Kings"]
        missing = [name for name in expected if name.casefold() not in text.casefold()]
        check(
            "D10-complete-list",
            not missing and "- " in text,
            f"missing={missing} bullets={text.count('- ')}",
        )
        leaked = [
            token for token in (
                "Interests:", "Suggested days", "Nearby cities:", "city_",
                "tourist attractions", "must_visit",
            )
            if token in text
        ]
        check("D10-no-internals", not leaked, f"leaked={leaked}")


def main() -> int:
    global BASE
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--scenario", choices=["A", "B", "C", "all"], default="all")
    parser.add_argument("--base", default=BASE)
    parser.add_argument(
        "--label",
        default="after",
        help="before/after marker stored with this run in the transcript file",
    )
    args = parser.parse_args()
    BASE = args.base

    emit(f"# Live fix-round replay {date.today().isoformat()} [{args.label}]")
    emit(f"Backend: {BASE}")
    try:
        if args.scenario in ("A", "all"):
            scenario_a()
        if args.scenario in ("B", "all"):
            scenario_b()
        if args.scenario in ("C", "all"):
            scenario_c()
    finally:
        emit("\n" + "=" * 78)
        emit("DEFECT VERDICTS (yes = the defect still reproduces)")
        emit("=" * 78)
        for defect, ok, detail in RESULTS:
            emit(
                f"  {defect:24s} reproduced={'no' if ok else 'yes'}  {detail}"
            )
        reproduced = [name for name, ok, _ in RESULTS if not ok]
        emit("")
        emit(f"Checks: {len(RESULTS)}  still reproduced: {len(reproduced)}")
        if reproduced:
            emit("Reproduced defects: " + ", ".join(reproduced))
        stamp = datetime.now(timezone.utc).isoformat(timespec="seconds")
        header = f"<!-- fix-round run: {args.label} {stamp} -->"
        previous = ""
        if TRANSCRIPT_PATH.exists():
            previous = TRANSCRIPT_PATH.read_text(encoding="utf-8").rstrip() + "\n\n"
        TRANSCRIPT_PATH.write_text(
            previous + header + "\n" + "\n".join(LINES) + "\n",
            encoding="utf-8",
        )
        print(f"Transcript appended to {TRANSCRIPT_PATH}")
    return 1 if any(not ok for _, ok, _ in RESULTS) else 0


if __name__ == "__main__":
    sys.exit(main())
