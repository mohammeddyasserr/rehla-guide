"""Small prompt-size helpers used by the planner resilience work.

The token estimate is deliberately provider-agnostic: roughly four characters
per token is close enough for comparing prompt versions and for a hard budget.
It is not used for billing.
"""

from __future__ import annotations

import json
from typing import Any


def estimate_tokens(text: Any) -> int:
    value = text if isinstance(text, str) else json.dumps(text, ensure_ascii=False, default=str)
    return max(1, (len(value) + 3) // 4)


def estimate_json_tokens(value: Any) -> int:
    return estimate_tokens(json.dumps(value, ensure_ascii=False, default=str))


__all__ = ["estimate_json_tokens", "estimate_tokens"]
