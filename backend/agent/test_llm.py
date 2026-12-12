"""LLM helper: explicit sampling controls for deterministic routing."""

import sys
from pathlib import Path
from types import SimpleNamespace

BACKEND_DIR = Path(__file__).resolve().parents[1]
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from agent.agents.collector.agent import TripRequirements
from agent.agents.orchestrator.agent import OrchestratorDecision, _interpret
from agent.llm import _create_completion, ask

import pytest


def _fake_client(record, content):
    def create(**kwargs):
        record.append(kwargs)
        message = SimpleNamespace(content=content, tool_calls=None)
        return SimpleNamespace(choices=[SimpleNamespace(message=message)])

    return SimpleNamespace(
        chat=SimpleNamespace(completions=SimpleNamespace(create=create))
    )


def test_temperature_is_forwarded_when_provided():
    calls = []
    client = _fake_client(calls, "hello")

    assert ask("system", "user", groq_client=client, temperature=0.0) == "hello"
    assert calls[0]["temperature"] == 0.0


def test_temperature_is_omitted_by_default():
    calls = []
    client = _fake_client(calls, "hello")

    ask("system", "user", groq_client=client)
    assert "temperature" not in calls[0]


class _Message:
    def __init__(self, content=None, tool_calls=None):
        self.content = content
        self.tool_calls = tool_calls

    def model_dump(self, exclude_none=True):
        payload = {"role": "assistant", "content": self.content}
        if self.tool_calls:
            payload["tool_calls"] = [
                {
                    "id": call.id,
                    "type": "function",
                    "function": {
                        "name": call.function.name,
                        "arguments": call.function.arguments,
                    },
                }
                for call in self.tool_calls
            ]
        return payload


def _tool_call(name="rag_tool", arguments="{}"):
    return SimpleNamespace(
        id="call-1",
        function=SimpleNamespace(name=name, arguments=arguments),
    )


def _tool_loop_client(calls, final_content="Grounded final answer.", final_calls=None):
    def create(**kwargs):
        calls.append(kwargs)
        if "tools" in kwargs:
            message = _Message(tool_calls=[_tool_call()])
        elif final_calls is not None:
            message = _Message(tool_calls=final_calls)
        else:
            message = _Message(content=final_content)
        return SimpleNamespace(choices=[SimpleNamespace(message=message)])

    return SimpleNamespace(
        chat=SimpleNamespace(completions=SimpleNamespace(create=create))
    )


def test_tool_round_exhaustion_returns_a_real_answer():
    calls = []
    client = _tool_loop_client(calls)

    answer = ask(
        "system",
        "question",
        groq_client=client,
        tools=[{"type": "function"}],
        tool_registry={"rag_tool": lambda **kwargs: {"ok": True}},
        max_tool_rounds=2,
    )

    assert answer == "Grounded final answer."
    # Two retrieval rounds, then one final call with tools disabled.
    assert len(calls) == 3
    assert "tools" in calls[-2]
    assert "tools" not in calls[-1]


def test_tool_round_exhaustion_raises_instead_of_showing_a_stopped_message():
    calls = []
    client = _tool_loop_client(calls, final_calls=[_tool_call()])

    try:
        ask(
            "system",
            "question",
            groq_client=client,
            tools=[{"type": "function"}],
            tool_registry={"rag_tool": lambda **kwargs: {"ok": True}},
            max_tool_rounds=1,
        )
    except RuntimeError as exc:
        assert "Stopped" not in str(exc)
    else:  # pragma: no cover - the call must not return a sentinel
        raise AssertionError("expected the final call to fail")


def test_orchestrator_uses_deterministic_decoding():
    calls = []
    decision = OrchestratorDecision(
        intent="rag",
        trip_updates=TripRequirements(destination="Cairo"),
        knowledge_question="What are the top attractions in Cairo?",
    )
    client = _fake_client(calls, decision.model_dump_json())

    result = _interpret(
        {
            "messages": [
                {"role": "user", "content": "رشحلي أهم الأماكن السياحية في القاهرة."}
            ],
            "response_language": "ar",
        },
        client,
    )

    assert result is not None
    assert result.intent == "rag"
    assert calls[0]["temperature"] == 0.0


class _FlakyCompletions:
    def __init__(self, message, failures=1):
        self.calls = 0
        self.failures = failures
        self.message = message

    def create(self, **_kwargs):
        self.calls += 1
        if self.calls <= self.failures:
            error = RuntimeError(self.message)
            error.status_code = 429
            raise error
        return "ok"


def _flaky_client(message, failures=1):
    completions = _FlakyCompletions(message, failures)
    return (
        SimpleNamespace(chat=SimpleNamespace(completions=completions)),
        completions,
    )


def test_a_short_per_minute_limit_is_waited_out_and_retried(monkeypatch):
    sleeps = []
    monkeypatch.setattr("agent.llm.time.sleep", lambda seconds: sleeps.append(seconds))
    client, completions = _flaky_client(
        "429 rate limit reached; please try again in 1s"
    )

    assert _create_completion(client, model="model") == "ok"
    assert completions.calls == 2
    assert sleeps  # the short cooldown was honoured instead of falling back


def test_a_per_minute_limit_is_waited_out_before_falling_back(monkeypatch):
    # Groq's per-minute limit often says "try again in 7.7s"; waiting keeps the
    # real model answer instead of the extractive fallback.
    sleeps = []
    monkeypatch.setattr("agent.llm.time.sleep", lambda seconds: sleeps.append(seconds))
    client, completions = _flaky_client(
        "429 rate limit reached; please try again in 7.7s"
    )

    assert _create_completion(client, model="model") == "ok"
    assert completions.calls == 2
    assert sleeps and sleeps[0] <= 8


def test_a_long_daily_limit_still_falls_back_without_waiting(monkeypatch):
    sleeps = []
    monkeypatch.setattr("agent.llm.time.sleep", lambda seconds: sleeps.append(seconds))
    client, completions = _flaky_client(
        "429 rate limit reached; please try again in 10m"
    )

    with pytest.raises(RuntimeError):
        _create_completion(client, model="model")
    assert completions.calls == 1
    assert not sleeps
