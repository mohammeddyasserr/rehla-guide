"""Live Phase 5 probe: a small fuzz sample against the running API.

The in-process fuzzer (``fuzz_conversations.py``) forces the deterministic
fallback by making the LLM unavailable. This probe sends a smaller sample of
the same generated conversations to the real backend on 127.0.0.1:8000, so the
configured model, auth, database, and HTTP layer are all exercised. When the
Groq daily quota is exhausted the backend takes its deterministic fallback and
the probe still checks the plan invariants.

Usage (from the repository root, with the backend running)::

    python tests/live_probe_fuzz.py --conversations 48
"""

from __future__ import annotations

import argparse
import json
import re
import secrets
import sys
import time
from datetime import date
from pathlib import Path

import requests

REPO = Path(__file__).resolve().parents[1]
for candidate in (REPO, REPO / "tests"):
    if str(candidate) not in sys.path:
        sys.path.insert(0, str(candidate))

from fuzz_conversations import (  # noqa: E402
    Conversation,
    Failure,
    Turn,
    _parse_clock,
    generate_conversations,
)

BASE = "http://127.0.0.1:8000"
FAILURES_PATH = REPO / "FUZZ_FAILURES.md"


def login() -> requests.Session:
    session = requests.Session()
    for attempt in range(3):
        email = f"qa.fuzz.{secrets.token_hex(4)}@rehla.test"
        password = "Qa!" + secrets.token_urlsafe(15)
        try:
            signup = session.post(
                f"{BASE}/auth/signup",
                json={"name": "QA Fuzz", "email": email, "password": password},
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
    raise SystemExit("Could not authenticate against the live backend.")


def city_names(plan: dict | None) -> set[str]:
    names: set[str] = set()
    for day in (plan or {}).get("days") or []:
        if day.get("base_city"):
            names.add(day["base_city"])
        for stop in day.get("stops") or []:
            if stop.get("city"):
                names.add(stop["city"])
    return names


# Activity clock bands matching backend/agent/agents/scheduler/agent.py.
_ACTIVITY_CLOCK_WINDOWS = {
    "sunrise": (4 * 60 + 30, 13 * 60 + 30),
    "morning": (6 * 60, 12 * 60),
    "afternoon": (12 * 60, 16 * 60 + 30),
    "sunset": (16 * 60 + 30, 18 * 60 + 45),
    "evening": (18 * 60 + 30, 22 * 60 + 30),
}


class LiveProbe:
    def __init__(
        self,
        session: requests.Session,
        records: list,
        all_places: list[dict] | None = None,
        all_activities: list | None = None,
    ) -> None:
        self.session = session
        self.failures: list[Failure] = []
        self.transcripts: list[str] = []
        # The API localizes day.base_city for Arabic replies, so compare the
        # canonical city with both its English and Arabic names.
        self.city_variants = {
            record.name: {record.name, record.name_ar or record.name}
            for record in records
        }
        self.place_counts = {record.name: record.place_count for record in records}
        self.activity_slots = {
            f"activity:{act.id}": str(act.time_of_day or "any").casefold()
            for act in (all_activities or [])
        }
        self.all_places = list(all_places or [])
        self.importance5_by_city: dict[str, list[dict]] = {}
        for place in self.all_places:
            if place.get("must_see") or int(place.get("importance") or 0) >= 5:
                self.importance5_by_city.setdefault(str(place.get("city") or ""), []).append(place)

    def _fail(
        self,
        conversation: Conversation,
        index: int,
        invariant: str,
        detail: str,
        texts: list[str],
        payload: dict,
        classification: str = "code_bug",
    ) -> None:
        excerpt = {
            "chat_id": payload.get("chat_id"),
            "response_language": payload.get("response_language"),
            "requires_user_input": payload.get("requires_user_input"),
            "warnings": payload.get("warnings"),
            "plan_valid": bool((payload.get("trip_plan") or {}).get("days")),
            "plan_days": [
                {
                    "day": day.get("day"),
                    "base_city": day.get("base_city"),
                    "travel_day": bool(day.get("travel_day")),
                    "end_time": day.get("end_time"),
                    "window": [day.get("window_start"), day.get("window_end")],
                    "stops": [
                        [stop.get("kind"), stop.get("name"), stop.get("arrive"), stop.get("leave")]
                        for stop in day.get("stops") or []
                    ],
                }
                for day in (payload.get("trip_plan") or {}).get("days") or []
            ],
        }
        self.failures.append(
            Failure(
                cid=conversation.cid,
                family=conversation.family,
                turn_index=index,
                invariant=invariant,
                detail=detail,
                texts=list(texts),
                state_excerpt=excerpt,
                classification=classification,
            )
        )

    def ask(self, chat_id: str | None, text: str, timeout: int = 300) -> dict:
        payload = {"message": text}
        if chat_id:
            payload["chat_id"] = chat_id
        started = time.monotonic()
        # The hosted database occasionally closes an idle pooled connection and
        # the API correctly returns 502 for that turn. Retrying the exact same
        # message is safe (the chat route reuses a stored user turn), and it
        # keeps one infrastructure blip from discarding a 30-minute live run.
        response = None
        for attempt in range(3):
            response = self.session.post(
                f"{BASE}/chats", json=payload, timeout=timeout
            )
            if response.status_code not in {502, 503, 504} or attempt == 2:
                break
            time.sleep(5 * (attempt + 1))
        elapsed = time.monotonic() - started
        assert response is not None
        if response.status_code >= 400:
            # A persistent HTTP failure is a finding for this conversation, not
            # a reason to abandon all remaining conversations.
            raise RuntimeError(
                f"chat request failed ({response.status_code}): {response.text[:500]}"
            )
        data = response.json()
        data["_elapsed"] = elapsed
        return data

    def run(self, conversation: Conversation) -> None:
        chat_id: str | None = None
        texts: list[str] = []
        previous: dict | None = None
        for index, turn in enumerate(conversation.turns):
            texts.append(turn.text)
            try:
                data = self.ask(chat_id, turn.text)
            except SystemExit:
                raise
            except Exception as exc:  # noqa: BLE001 - a probe records every failure
                self._fail(
                    conversation, index, "I0-live-crash", f"{type(exc).__name__}: {exc}",
                    texts, {},
                )
                return
            chat_id = str(data.get("chat_id") or chat_id or "")
            self.transcripts.append(
                f"### {conversation.cid} turn {index + 1}\n"
                f"USER: {turn.text}\n"
                f"ASSISTANT ({data.get('_elapsed', 0):.1f}s, "
                f"{data.get('response_language')}, workflow-plan="
                f"{bool((data.get('trip_plan') or {}).get('days'))}):\n"
                f"{(data.get('message') or '').strip()}\n"
            )

            self._check_language(conversation, index, turn, data, texts)
            if conversation.family == "place-list":
                self._check_place_list(conversation, index, data, texts)
            if conversation.family == "scope" and index >= 1:
                self._check_scope(conversation, index, data, previous, texts)
            if turn.kind == "edit":
                dropped = (turn.expect or {}).get("cities_not_contains") or []
                plan_cities = city_names(data.get("trip_plan"))
                for city in dropped:
                    variants = self.city_variants.get(city, {city})
                    if plan_cities & variants:
                        self._fail(
                            conversation, index, "I7-live-edit-merge",
                            f"removed city still in plan: {city}", texts, data,
                        )
            if turn.kind == "repeat" and previous is not None:
                if data.get("trip_plan") != previous.get("trip_plan"):
                    self._fail(
                        conversation, index, "I-repeat-live-idempotent",
                        "repeating the message changed the plan", texts, data,
                    )
            previous = data

        final = previous or {}
        plan = final.get("trip_plan") or {}
        days = plan.get("days") or []
        if conversation.expect_plan and not days:
            self._fail(
                conversation, len(conversation.turns) - 1, "I9-live-no-plan",
                "conversation ended without a complete plan", texts, final,
                classification="data_gap" if conversation.family == "country" else "code_bug",
            )
            return
        self._check_cities(conversation, len(conversation.turns) - 1, plan, final, texts)
        self._check_importance5(conversation, len(conversation.turns) - 1, plan, final, texts)
        self._check_no_places_phrase(conversation, len(conversation.turns) - 1, final, texts)
        self._check_days(conversation, len(conversation.turns) - 1, plan, final, texts)
        self._check_budget(conversation, len(conversation.turns) - 1, final, texts)
        self._check_totals(conversation, len(conversation.turns) - 1, final, texts)
        self._check_chat_reply(conversation, len(conversation.turns) - 1, final, texts)

    def _check_language(self, conversation, index, turn, data, texts):
        language = data.get("response_language")
        message = str(data.get("message") or "")
        arabic_letters = sum(1 for char in message if "\u0600" <= char <= "\u06FF")
        has_arabic = any("\u0600" <= char <= "\u06FF" for char in turn.text)
        has_latin = any("a" <= char.lower() <= "z" for char in turn.text)
        if has_arabic and has_latin:
            # A mixed-script turn ("2 أيام في Aswan") has no single correct
            # reply language; the app resolves it from the whole message.
            # Accept either language, matching the in-process invariant.
            if language not in ("ar", "en"):
                self._fail(
                    conversation, index, "I8-live-language",
                    f"mixed-script turn answered with response_language={language!r}",
                    texts, data,
                )
            return
        if has_arabic and language != "ar":
            self._fail(
                conversation, index, "I8-live-language",
                f"Arabic turn answered with response_language={language!r}", texts, data,
            )
        if has_arabic and arabic_letters == 0:
            self._fail(
                conversation, index, "I8-live-language",
                "Arabic turn has no Arabic letters in the reply", texts, data,
            )
        if not has_arabic and language != "en":
            self._fail(
                conversation, index, "I8-live-language",
                f"English turn answered with response_language={language!r}", texts, data,
            )

    def _check_cities(self, conversation, index, plan, data, texts):
        if conversation.family == "country":
            return  # a whole-country plan may legitimately drop far cities
        scheduled = city_names(plan)
        response = str(data.get("message") or "")
        warnings = " ".join(str(item) for item in data.get("warnings") or [])
        for city in conversation.cities:
            variants = self.city_variants.get(city, {city})
            if scheduled & variants:
                continue
            if any(name in response or name in warnings for name in variants):
                continue
            self._fail(
                conversation, index, "I1-live-city",
                f"requested city {city!r} has no stop and no omission note", texts, data,
                classification="data_gap",
            )
        # Any city named in the reply body (outside omission warnings) must match a planned city.
        scheduled_canonical = {
            city
            for city, variants in self.city_variants.items()
            if scheduled & variants
        }
        body_lines = [
            line for line in response.splitlines()
            if line.strip() and not line.strip().startswith(("ملاحظة:", "Note:"))
        ]
        body_text = "\n".join(body_lines)
        for city, variants in self.city_variants.items():
            if city in scheduled_canonical or city in conversation.cities:
                continue
            if any(re.search(rf"(?<!\w){re.escape(name)}(?!\w)", body_text) for name in variants if name):
                self._fail(
                    conversation, index, "I1-live-reply-cities",
                    f"reply names city {city!r} which is not in the plan {sorted(scheduled_canonical)}",
                    texts, data,
                )

    def _check_importance5(self, conversation, index, plan, data, texts):
        if not self.importance5_by_city:
            return
        days = plan.get("days") or []
        if not days:
            return
        scheduled_ids = {
            str(stop.get("place_id"))
            for day in days
            for stop in day.get("stops") or []
            if stop.get("kind") == "place" and stop.get("place_id")
        }
        dropped_ids = {
            str(item.get("place_id"))
            for item in plan.get("dropped_places") or []
            if isinstance(item, dict) and item.get("place_id")
        }
        dropped_names = {
            str(item.get("name"))
            for item in plan.get("dropped_places") or []
            if isinstance(item, dict) and item.get("name")
        }
        scheduled_cities_raw = city_names(plan)
        scheduled_canonical = {
            city
            for city, variants in self.city_variants.items()
            if scheduled_cities_raw & variants
        }
        for city in sorted(scheduled_canonical):
            for place in self.importance5_by_city.get(city, []):
                pid = str(place.get("id") or "")
                pname = str(place.get("name") or "")
                pname_ar = str(place.get("name_ar") or "")
                if pid in scheduled_ids or pid in dropped_ids:
                    continue
                if pname in dropped_names or (pname_ar and pname_ar in dropped_names):
                    continue
                self._fail(
                    conversation, index, "I-live-importance5",
                    f"importance-5 place {pname!r} ({city}) neither scheduled nor in dropped_places",
                    texts, data,
                )

    def _check_no_places_phrase(self, conversation, index, data, texts):
        response = str(data.get("message") or "")
        warnings = " ".join(str(item) for item in data.get("warnings") or [])
        haystack = response + " " + warnings
        if any(
            phrase in haystack
            for phrase in ("لم أجد أماكن", "لا توجد أماكن", "no places found", "couldn't find any places")
        ):
            self._fail(
                conversation, index, "I2-live-no-places",
                "reply claims no places were found", texts, data,
                classification="data_gap",
            )

    def _check_days(self, conversation, index, plan, data, texts):
        days = plan.get("days") or []
        scheduled_places = sum(
            1 for day in days for stop in day.get("stops") or [] if stop.get("kind") == "place"
        )
        dropped = plan.get("dropped_places") or []
        data_short = scheduled_places < 2 * len(days) or bool(dropped)
        # A base with fewer places than twice its days cannot fill every day
        # with two visits; that is a data gap, not a planner bug.
        base_days: dict[str, int] = {}
        base_places: dict[str, int] = {}
        for day in days:
            base = str(day.get("base_city") or "")
            base_days[base] = base_days.get(base, 0) + 1
            base_places[base] = base_places.get(base, 0) + sum(
                1 for stop in day.get("stops") or []
                if stop.get("kind") == "place"
            )
        if any(base_places[base] < 2 * base_days[base] for base in base_days):
            data_short = True
        if not data_short and days:
            pass
        for day in days:
            window_start = _parse_clock(day.get("window_start"))
            window_end = _parse_clock(day.get("window_end"))
            previous_leave = None
            visits = [
                stop for stop in day.get("stops") or []
                if stop.get("kind") in ("place", "activity")
            ]
            for stop in day.get("stops") or []:
                arrive = _parse_clock(stop.get("arrive"))
                leave = _parse_clock(stop.get("leave"))
                if arrive is None or leave is None:
                    self._fail(
                        conversation, index, "I5-live-window",
                        f"day {day.get('day')} stop {stop.get('name')!r} has no clock time",
                        texts, data,
                    )
                    continue
                if arrive > 24 * 60 or leave > 24 * 60:
                    self._fail(
                        conversation, index, "I5-live-clock",
                        f"day {day.get('day')} stop {stop.get('name')!r} {stop.get('arrive')}-{stop.get('leave')} passes 24:00",
                        texts, data,
                    )
                    continue
                if leave < arrive:
                    self._fail(
                        conversation, index, "I5-live-clock",
                        f"day {day.get('day')} stop {stop.get('name')!r} {stop.get('arrive')}-{stop.get('leave')} goes backwards",
                        texts, data,
                    )
                if (
                    stop.get("kind") == "place"
                    and window_start is not None
                    and window_end is not None
                    and (arrive < window_start or leave > window_end)
                ):
                    self._fail(
                        conversation, index, "I5-live-window",
                        f"day {day.get('day')} visit {stop.get('name')!r} {stop.get('arrive')}-{stop.get('leave')} outside {day.get('window_start')}-{day.get('window_end')}",
                        texts, data,
                    )
                if stop.get("kind") == "activity":
                    slot = self.activity_slots.get(str(stop.get("place_id") or ""), "any")
                    act_start, act_end = _ACTIVITY_CLOCK_WINDOWS.get(
                        slot, (window_start, window_end)
                    )
                    if (
                        act_start is not None
                        and act_end is not None
                        and (arrive < act_start or leave > act_end)
                    ):
                        self._fail(
                            conversation, index, "I14-live-activity-window",
                            f"day {day.get('day')} activity {stop.get('name')!r} ({slot}) {stop.get('arrive')}-{stop.get('leave')} outside {act_start // 60:02d}:{act_start % 60:02d}-{act_end // 60:02d}:{act_end % 60:02d}",
                            texts, data,
                        )
                if previous_leave is not None and arrive < previous_leave:
                    self._fail(
                        conversation, index, "I5-live-overlap",
                        f"day {day.get('day')} {stop.get('name')!r} starts before the previous stop ends",
                        texts, data,
                    )
                previous_leave = leave
            transfer_only = not visits and any(
                stop.get("kind") == "transfer" for stop in day.get("stops") or []
            )
            if not visits and not day.get("travel_day"):
                self._fail(
                    conversation, index, "I15-live-zero-day",
                    f"day {day.get('day')} has no visit and is not flagged as a travel day",
                    texts, data,
                    classification=(
                        "code_bug" if transfer_only or not data_short else "data_gap"
                    ),
                )
            real_leaves = [
                _parse_clock(stop.get("leave"))
                for stop in day.get("stops") or []
                if stop.get("kind") in ("place", "activity", "transfer")
            ]
            real_leaves = [value for value in real_leaves if value is not None]
            end = _parse_clock(day.get("end_time"))
            if real_leaves and end is not None and abs(end - max(real_leaves)) > 1:
                self._fail(
                    conversation, index, "I14-live-day-end",
                    f"day {day.get('day')} ends at {day.get('end_time')} but the "
                    f"last real stop ends at {max(real_leaves) // 60:02d}:"
                    f"{max(real_leaves) % 60:02d}",
                    texts, data,
                )
            for position, stop in enumerate(day.get("stops") or []):
                if stop.get("kind") != "lunch":
                    continue
                if len(visits) < 2:
                    self._fail(
                        conversation, index, "I14-live-lunch-phantom",
                        f"day {day.get('day')} has lunch with only {len(visits)} visit(s)",
                        texts, data,
                    )
                start = _parse_clock(stop.get("arrive"))
                finish = _parse_clock(stop.get("leave"))
                if start is None or finish is None:
                    self._fail(
                        conversation, index, "I14-live-lunch-window",
                        f"day {day.get('day')} lunch has no clock time", texts, data,
                    )
                    continue
                if not (12 * 60 <= start <= 14 * 60 + 30):
                    self._fail(
                        conversation, index, "I14-live-lunch-window",
                        f"day {day.get('day')} lunch starts at {stop.get('arrive')}, "
                        "outside 12:00-14:30",
                        texts, data,
                    )
                following = [
                    item for item in (day.get("stops") or [])[position + 1:]
                    if item.get("kind") in ("place", "activity")
                ]
                if not following:
                    self._fail(
                        conversation, index, "I14-live-lunch-trailing",
                        f"day {day.get('day')} ends with lunch; no visit follows it",
                        texts, data,
                    )
                else:
                    follow_arrive = _parse_clock(following[0].get("arrive"))
                    if follow_arrive is not None and follow_arrive < finish:
                        self._fail(
                            conversation, index, "I14-live-lunch-overlap",
                            f"day {day.get('day')} lunch overlaps the visit after it",
                            texts, data,
                        )
            if len(visits) < 2 and not transfer_only:
                self._fail(
                    conversation, index, "I5-live-min-items",
                    f"day {day.get('day')} has only {len(visits)} visit(s); data_short={data_short}",
                    texts, data,
                    classification="data_gap" if data_short else "code_bug",
                )
            if len(visits) >= 3:
                last_leave = max(
                    (_parse_clock(stop.get("leave")) or 0) for stop in visits
                )
                if last_leave < 14 * 60:
                    self._fail(
                        conversation, index, "I5-live-end",
                        f"day {day.get('day')} with {len(visits)} visits ends before 14:00",
                        texts, data,
                    )

    def _check_budget(self, conversation, index, data, texts):
        budget = data.get("budget_summary") or {}
        plan = data.get("trip_plan") or {}
        if not budget:
            return
        rate = budget.get("rate_quote") or {}
        traveler_count = int(budget.get("traveler_count") or 0)
        group_total = budget.get("group_total")
        per_person = budget.get("per_person_total")
        if traveler_count and group_total is not None and per_person is not None:
            expected = round(float(per_person) * traveler_count, 2)
            if abs(round(float(group_total), 2) - expected) > 0.02:
                self._fail(
                    conversation, index, "I6-live-group-total",
                    f"group_total {group_total} != per_person {per_person} x {traveler_count}",
                    texts, data,
                )
        currency = str(budget.get("currency") or "").upper()
        if rate and not rate.get("rate"):
            self._fail(
                conversation, index, "I6-live-rate",
                "rate quote has no rate", texts, data,
            )
        if currency != "EGP" and currency and not isinstance(
            budget.get("rate_quote"), dict
        ):
            self._fail(
                conversation, index, "I13-live-rate-missing",
                f"{currency} plan has no exchange-rate quote", texts, data,
            )
        if plan.get("days") and budget.get("status") == "failed":
            self._fail(
                conversation, index, "I6-live-budget-failed",
                "plan exists but the budget failed", texts, data,
            )

    def _check_totals(self, conversation, index, data, texts):
        """I11/I12/I13: per-person x travelers = group, scheduled items only."""
        budget = data.get("budget_summary") or {}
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
                    conversation, index, "I11-live-totals-reconcile",
                    f"group {group} != per-person {per} x {travelers}",
                    texts, data,
                )
        if group is not None:
            scheduled = {
                str(place_id)
                for place_id in budget.get("scheduled_place_ids") or []
            }
            included = [
                place for place in budget.get("included_places") or []
                if isinstance(place, dict)
            ]
            if scheduled:
                scheduled_cost = sum(
                    amount(place.get("total_cost")) or 0.0
                    for place in included
                    if str(place.get("place_id") or place.get("id")) in scheduled
                )
                if abs(group - scheduled_cost) > 0.02:
                    self._fail(
                        conversation, index, "I12-live-scheduled-only",
                        f"group total {group} != scheduled place cost "
                        f"{scheduled_cost}",
                        texts, data,
                    )
                all_cost = sum(
                    amount(place.get("total_cost")) or 0.0 for place in included
                )
                if (
                    all_cost > scheduled_cost + 0.02
                    and abs(group - all_cost) <= 0.02
                ):
                    self._fail(
                        conversation, index, "I12-live-dropped-counted",
                        f"group total {group} includes "
                        f"{len(included) - len(scheduled)} unscheduled place(s)",
                        texts, data,
                    )
        message = str(data.get("message") or "")
        if str(budget.get("currency") or "").upper() == "EGP":
            if (
                "سعر الصرف" in message
                or "Exchange rate" in message
                or "≈" in message
            ):
                self._fail(
                    conversation, index, "I13-live-egp-identity",
                    "an EGP plan shows a currency-conversion line or an "
                    "approximate EGP value",
                    texts, data,
                )

    def _check_chat_reply(self, conversation, index, data, texts):
        """I17/I19: correct plurals, no internals, short summary."""
        plan = data.get("trip_plan") or {}
        if not plan.get("days"):
            return
        response = str(data.get("message") or "")
        if not response.strip():
            return
        compact = [line for line in response.splitlines() if line.strip()]
        if len(compact) > 6:
            self._fail(
                conversation, index, "I19-live-chat-lines",
                f"plan reply has {len(compact)} lines (max 6)", texts, data,
            )
        notes = response.count("ملاحظة:") + response.count("Note:")
        if notes > 3:
            self._fail(
                conversation, index, "I19-live-note-count",
                f"plan reply has {notes} notes (max 3)", texts, data,
            )
        api_warnings = data.get("warnings") or []
        if len(api_warnings) > 3:
            self._fail(
                conversation, index, "I19-live-warnings-count",
                f"API warnings list has {len(api_warnings)} item(s) (max 3)", texts, data,
            )
        if data.get("response_language") == "ar":
            for city in self.city_variants:
                if re.search(rf"\b{re.escape(city)}\b", response):
                    self._fail(
                        conversation, index, "I17-live-ar-english",
                        f"Arabic reply leaked English city name {city!r}", texts, data,
                    )
                    break
            else:
                for place in self.all_places:
                    en_name = str(place.get("name") or "")
                    ar_name = str(place.get("name_ar") or "")
                    if en_name and ar_name and en_name != ar_name and len(en_name) >= 4:
                        if re.search(rf"\b{re.escape(en_name)}\b", response):
                            self._fail(
                                conversation, index, "I17-live-ar-english",
                                f"Arabic reply leaked English place name {en_name!r}", texts, data,
                            )
                            break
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
            match = re.search(pattern, response)
            if match:
                self._fail(
                    conversation, index, "I17-live-plural",
                    f"wrong count agreement: {match.group(0)!r}", texts, data,
                )
                break
        for leaked in (
            "Interests:", "Suggested days", "Nearby cities:", "city_",
            "tourist attractions", "must_visit",
        ):
            if leaked in response:
                self._fail(
                    conversation, index, "I17-live-internals",
                    f"retrieval/internal token {leaked!r} leaked into the reply",
                    texts, data,
                )
                break

    def _check_place_list(self, conversation, index, data, texts):
        """I16: the list is DB-backed, complete-ish, and mentions the city."""
        response = str(data.get("message") or "")
        city = conversation.cities[0]
        variants = self.city_variants.get(city, {city})
        if not response.strip():
            self._fail(
                conversation, index, "I16-live-list-empty",
                "places/activities question produced an empty reply", texts, data,
            )
            return
        if not any(name in response for name in variants):
            self._fail(
                conversation, index, "I16-live-list-city",
                f"places overview does not name {city!r}", texts, data,
            )
        bullets = [line for line in response.splitlines() if line.strip().startswith("- ")]
        expected = int(self.place_counts.get(city) or 0)
        if expected and len(bullets) < expected:
            self._fail(
                conversation, index, "I16-live-list-incomplete",
                f"overview has {len(bullets)} bullet(s) for at least {expected} "
                f"database places in {city}",
                texts, data,
            )
        for leaked in (
            "Interests:", "Suggested days", "Nearby cities:", "city_",
            "tourist attractions", "must_visit",
        ):
            if leaked in response:
                self._fail(
                    conversation, index, "I17-live-internals",
                    f"retrieval/internal token {leaked!r} leaked into the overview",
                    texts, data,
                )
                break

    def _check_scope(self, conversation, index, data, previous, texts):
        """I18: a new named city after a plan asks add-vs-new, plan untouched."""
        if not data.get("requires_user_input") or not str(
            data.get("message") or ""
        ).strip():
            self._fail(
                conversation, index, "I18-live-scope-question",
                "a new city was named after an existing plan without an "
                "add-vs-new question",
                texts, data,
            )
        response = str(data.get("message") or "")
        if response.strip() and len(
            [line for line in response.splitlines() if line.strip()]
        ) > 2:
            self._fail(
                conversation, index, "I18-live-scope-too-long",
                "the add-vs-new question is not one short question", texts, data,
            )
        if (data.get("trip_plan") or {}).get("days") != (
            (previous or {}).get("trip_plan") or {}
        ).get("days"):
            self._fail(
                conversation, index, "I18-live-scope-plan-changed",
                "asking about the additional city changed the plan before the "
                "traveller chose add or new",
                texts, data,
            )


def report(failures: list[Failure], conversations: list[Conversation], target: int) -> None:
    code_bugs = [failure for failure in failures if failure.classification == "code_bug"]
    data_gaps = [failure for failure in failures if failure.classification == "data_gap"]
    lines = [
        "",
        f"## Live fuzz run {date.today().isoformat()}",
        "",
        f"- Live conversations requested: {target}",
        f"- Live conversations completed: {len(conversations)}",
        f"- Failures: {len(failures)} ({len(code_bugs)} code bugs, {len(data_gaps)} data gaps)",
        "",
    ]
    if not failures:
        lines.append("No live invariant failures.")
    for failure in failures:
        lines += [
            f"### LIVE {failure.cid} / turn {failure.turn_index + 1} / {failure.invariant}",
            "",
            f"- Classification: **{failure.classification}**",
            f"- Family: {failure.family}",
            f"- Detail: {failure.detail}",
            "",
            "**Transcript**",
            "",
        ]
        lines += [f"{number}. USER: {text}" for number, text in enumerate(failure.texts, start=1)]
        lines += [
            "",
            "**Response excerpt**",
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
    parser.add_argument("--conversations", type=int, default=48)
    parser.add_argument("--seed", type=int, default=20261212)
    args = parser.parse_args()

    from agent.tools.activities import all_activities
    from agent.tools.city_registry import get_cities, reset_city_registry
    from agent.tools.places_tools import get_places

    reset_city_registry()
    records = [record for record in get_cities() if record.place_count > 0]
    all_places = get_places() or []
    loaded_activities = all_activities()
    cities = [record.name for record in records]
    conversations = generate_conversations(cities, records, args.conversations, args.seed)

    # Make sure the all-cities scope is represented even when the sample is
    # too small for the generator's all-city block.
    country_turns = [
        [Turn("عاوز اروح كل حاجة في مصر لمدة 10 ايام و احنا 4", "info")],
        [
            Turn("I want to see everything in Egypt for 10 days for 4 travelers", "info"),
            Turn("prices?", "question"),
        ],
    ]
    for position, turns in enumerate(country_turns, start=1):
        conversations.append(
            Conversation(
                cid=f"L{position:03d}-country",
                family="country",
                cities=list(cities),
                turns=turns,
                all_in_one=True,
            )
        )

    session = login()
    probe = LiveProbe(session, records, all_places=all_places, all_activities=loaded_activities)
    print(f"Live probe: {len(conversations)} conversations against {BASE}")
    for number, conversation in enumerate(conversations, start=1):
        before = len(probe.failures)
        probe.run(conversation)
        found = len(probe.failures) - before
        print(f"  {conversation.cid}: {found} failure(s)")
        if number % 10 == 0:
            print(f"  ... {number}/{len(conversations)}")

    code_bugs = [failure for failure in probe.failures if failure.classification == "code_bug"]
    data_gaps = [failure for failure in probe.failures if failure.classification == "data_gap"]
    print(
        f"Done: {len(probe.failures)} failure(s) "
        f"({len(code_bugs)} code bugs, {len(data_gaps)} data gaps)"
    )
    counts: dict[str, int] = {}
    for failure in probe.failures:
        counts[failure.invariant] = counts.get(failure.invariant, 0) + 1
    if counts:
        print("By invariant: " + ", ".join(f"{key}={value}" for key, value in sorted(counts.items())))
    report(probe.failures, conversations, len(conversations))
    transcript_path = REPO / "LIVE_PROBE_TRANSCRIPTS.md"
    with transcript_path.open("w", encoding="utf-8") as handle:
        handle.write(f"# Live probe transcripts {date.today().isoformat()}\n\n")
        handle.write("\n".join(probe.transcripts))
    print(f"Transcripts written to {transcript_path}")
    print(f"Report appended to {FAILURES_PATH}")
    return 1 if code_bugs else 0


if __name__ == "__main__":
    sys.exit(main())
