"""Pytest collection guards.

Several older files under ``backend`` are manual integration scripts that run
network/database work at import time rather than defining tests. Keep pytest
from collecting them; the real unittest/pytest suites are unaffected.
"""

collect_ignore = [
    "test_places_tools.py",
    "test_places_agent.py",
    "test_collector.py",
    "test_ingestion.py",
    "agent/agents/scheduler/test_scheduler.py",
    "agent/agents/budget/test_budget.py",
    "agent/agents/rag/test_rag_agent.py",
]
