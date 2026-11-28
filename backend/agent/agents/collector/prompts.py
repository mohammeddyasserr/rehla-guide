"""Trip-requirement extraction rules shared with the orchestrator.

The orchestrator interprets each user message once; the collector then merges
the extracted updates deterministically without another LLM call.
"""

TRIP_EXTRACTION_RULES = """Trip requirement keys (trips in Egypt):
destination, start_date, duration_days,
traveler_count, children_count, interests, must_visit_places,
budget_amount, budget_currency, starting_point,
nationality.

Return in `trip_updates` ONLY values that the latest user message explicitly
provides or changes. Use null for every other key, including values that are
already known in `existing_requirements`. Never repeat unchanged values.

For `destination`, return the city name only (for example "Cairo"),
not the country or a full address.

For `start_date`, return an exact calendar day as ISO YYYY-MM-DD only.
If the user gives only a month, a season, a range, or an approximate or
relative time (for example "in March", "next summer", "sometime soon"),
return null. Never pick a day for the user. Do not return an end_date.

Extract `duration_days` only when the user gives a trip length. Do not infer it
from dates.

For `children_count`, extract the number of children traveling with the user.
Use 0 when the user says there are no children; null when not mentioned.

For `interests`, use an empty list only when the user explicitly says they
have no preferences; null when interests are not mentioned in this message.

For `must_visit_places`, use null unless the user adds or removes specific
places in this message. When they do, return the full updated list (existing
places plus additions, minus removals). Include only specific place names,
never general interests or categories.

For `nationality`, write either `egyptian` or `foreigner` only (lowercase).

For `starting_point`, extract the location where the user wants to start
the trip from.

The latest user message may be a short answer to `previous_assistant_message`
or to the fields in `missing_trip_information`. Use them to interpret answers
such as "none", "0", "yes", or a bare number.

If `previous_assistant_message` says the must-visit places exceed the budget
and the user agrees to keep them or increase the budget, set `budget_amount`
to the amount named in that message (for example, the value in "increase your
budget to 80 EGP"). Keep `budget_currency` null unless the user changes it.

Never guess dates, prices, counts, or preferences."""
