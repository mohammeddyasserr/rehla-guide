import json
import re
import time
from typing import TypeVar

from pydantic import BaseModel

try:
    from openai import RateLimitError
except ImportError:  # pragma: no cover - openai is a runtime dependency
    RateLimitError = ()  # type: ignore[assignment]


ResponseModel = TypeVar("ResponseModel", bound=BaseModel)

# Groq reports the retry delay in the 429 body, for example
# "Please try again in 8m38.4s". Honouring that cooldown avoids repeated
# requests that each wait for the provider's own retry timer.
_RETRY_AFTER = re.compile(
    r"try again in\s+(?:(\d+)m)?\s*([0-9.]+)s", re.IGNORECASE
)
_DEFAULT_COOLDOWN_SECONDS = 60.0
_MAX_COOLDOWN_SECONDS = 3600.0
# Groq's free tier also enforces an input-tokens-per-minute limit. Its retry
# hint is usually a few seconds, so waiting briefly is better than dropping the
# whole turn to the deterministic fallback. Longer cooldowns still fall back.
_SHORT_COOLDOWN_SECONDS = 15.0
_MAX_SHORT_RETRIES = 1


def _is_rate_limit(exc: Exception) -> bool:
    if RateLimitError and isinstance(exc, RateLimitError):
        return True
    if getattr(exc, "status_code", None) == 429:
        return True
    text = str(exc).casefold()
    return "429" in text and "rate limit" in text


def _cooldown_seconds(exc: Exception) -> float:
    match = _RETRY_AFTER.search(str(exc))
    if match is None:
        return _DEFAULT_COOLDOWN_SECONDS
    minutes = float(match.group(1) or 0)
    seconds = float(match.group(2) or 0)
    return min(_MAX_COOLDOWN_SECONDS, max(1.0, minutes * 60 + seconds))


def _client_for_invocation(groq_client):
    get_next_client = getattr(groq_client, "get_next_client", None)
    client = get_next_client() if callable(get_next_client) else groq_client
    cooldown_until = getattr(client, "_rehla_cooldown_until", 0.0)
    remaining = cooldown_until - time.time()
    if remaining > 0:
        if remaining <= _SHORT_COOLDOWN_SECONDS:
            # A per-minute limit clears quickly; waiting keeps the real answer.
            time.sleep(remaining)
            try:
                client._rehla_cooldown_until = 0.0
            except Exception:  # pragma: no cover - defensive for exotic clients
                pass
        else:
            raise RuntimeError(
                "The language model is rate limited; using the grounded fallback."
            )
    return client


def _mark_rate_limited(client, exc: Exception) -> None:
    try:
        client._rehla_cooldown_until = time.time() + _cooldown_seconds(exc)
    except Exception:  # pragma: no cover - defensive for exotic clients
        pass


def _create_completion(groq_client, **options):
    short_retries = 0
    while True:
        client = _client_for_invocation(groq_client)
        try:
            return client.chat.completions.create(**options)
        except Exception as exc:
            if not _is_rate_limit(exc):
                raise
            cooldown = _cooldown_seconds(exc)
            _mark_rate_limited(client, exc)
            if cooldown <= _SHORT_COOLDOWN_SECONDS and short_retries < _MAX_SHORT_RETRIES:
                short_retries += 1
                continue
            raise


def _strict_json_schema(schema: dict) -> dict:
    """Make a Pydantic JSON Schema compatible with strict structured output."""
    def normalize(node):
        if isinstance(node, dict):
            if node.get("type") == "object" or "properties" in node:
                properties = node.get("properties", {})
                node["additionalProperties"] = False
                node["required"] = list(properties)

            for value in node.values():
                normalize(value)
        elif isinstance(node, list):
            for value in node:
                normalize(value)

    normalized = dict(schema)
    normalize(normalized)
    return normalized


def _response_content(message, structured_output, response_model):
    content = message.content
    if not structured_output:
        return content
    if not content:
        raise ValueError("The model returned an empty response.")
    if response_model is not None:
        return response_model.model_validate_json(content)

    parsed = json.loads(content)
    if not isinstance(parsed, dict):
        raise ValueError("The model response must be a JSON object.")
    return parsed


def _is_structured_output_error(exc: Exception) -> bool:
    """Recognize Groq's intermittent structured-output failures."""
    text = str(exc).casefold()
    return (
        "failed to generate json" in text
        or "json_validate_failed" in text
        or "failed_generation" in text
    )


def _json_fallback(
    system_prompt: str,
    user_message: str,
    max_tokens: int,
    groq_client,
    response_model: type[BaseModel] | None,
    temperature: float | None = None,
):
    """Retry with plain JSON mode when strict json_schema generation fails."""
    schema = (
        json.dumps(
            _strict_json_schema(response_model.model_json_schema()),
            ensure_ascii=False,
        )
        if response_model is not None
        else "{}"
    )
    messages = [
        {
            "role": "system",
            "content": (
                f"{system_prompt}\n\n"
                "Return only a valid JSON object that matches this JSON Schema. "
                "Do not add markdown fences, comments, or extra text.\n"
                f"{schema}"
            ),
        },
        {"role": "user", "content": user_message},
    ]
    options = {
        "model": "openai/gpt-oss-120b",
        "messages": messages,
        "max_tokens": max_tokens,
        "response_format": {"type": "json_object"},
    }
    if temperature is not None:
        options["temperature"] = temperature
    response = _create_completion(groq_client, **options)
    return _response_content(
        response.choices[0].message,
        structured_output=True,
        response_model=response_model,
    )


def ask(
    system_prompt,
    user_message,
    max_tokens=500,
    groq_client=None,
    tools=None,
    tool_registry=None,
    max_tool_rounds=20,
    verbose=True,
    structured_output=False,
    response_model: type[BaseModel] | None = None,
    temperature: float | None = None,
):
    messages = [
        {"role": "system", "content": system_prompt},
        {"role": "user", "content": user_message},
    ]

    if structured_output and response_model is not None:
        completion_options = {
            "response_format": {
                "type": "json_schema",
                "json_schema": {
                    "name": response_model.__name__,
                    "strict": True,
                    "schema": _strict_json_schema(response_model.model_json_schema()),
                },
            }
        }
    else:
        completion_options = (
            {"response_format": {"type": "json_object"}}
            if structured_output
            else {}
        )
    if temperature is not None:
        completion_options["temperature"] = temperature

    if tools:
        for _ in range(max_tool_rounds):
            response = _create_completion(
                groq_client,
                model="qwen/qwen3.8-27b",
                messages=messages,
                tools=tools,
                tool_choice="auto",
                max_tokens=max_tokens,
                **completion_options,
            )

            message = response.choices[0].message

            if not getattr(message, "tool_calls", None):
                return _response_content(message, structured_output, response_model)

            assistant_message = message.model_dump(exclude_none=True)
            messages.append(assistant_message)

            registry = tool_registry or {}
            for call in message.tool_calls:
                tool_name = call.function.name

                try:
                    args = json.loads(call.function.arguments)

                    if verbose:
                        print(f"  [tool call: {tool_name}({args})]")

                    if tool_name not in registry:
                        raise ValueError(f"Unknown tool: {tool_name}")

                    result = registry[tool_name](**args)

                except Exception as exc:
                    result = {"error": str(exc)}

                messages.append({
                    "role": "tool",
                    "tool_call_id": call.id,
                    "content": json.dumps(result, ensure_ascii=False, default=str),
                })

        # Retrieval rounds are exhausted. Ask once more with tools disabled so
        # the model answers from the evidence already collected instead of
        # returning an internal "stopped" message to the user. If it still
        # fails, raise so the caller can use its grounded fallback.
        final_messages = [
            *messages,
            {
                "role": "system",
                "content": (
                    "Retrieval is complete. Answer the user's question now using "
                    "only the evidence already provided above. Do not request "
                    "more tool calls."
                ),
            },
        ]
        response = _create_completion(
            groq_client,
            model="qwen/qwen3.8-27b",
            messages=final_messages,
            max_tokens=max_tokens,
            **completion_options,
        )
        message = response.choices[0].message
        if getattr(message, "tool_calls", None):
            raise RuntimeError(
                "The model requested tools after the retrieval limit was reached."
            )
        return _response_content(message, structured_output, response_model)

    attempts = 3 if structured_output else 1
    last_error: Exception | None = None

    for attempt in range(attempts):
        try:
            response = _create_completion(
                groq_client,
                model="qwen/qwen3.8-27b",
                messages=messages,
                max_tokens=max_tokens,
                **completion_options,
            )
            return _response_content(
                response.choices[0].message,
                structured_output,
                response_model,
            )
        except Exception as exc:
            last_error = exc
            if not structured_output:
                raise
            retryable = _is_structured_output_error(exc) or isinstance(
                exc, (json.JSONDecodeError, ValueError)
            )
            if not retryable or attempt == attempts - 1:
                break
            time.sleep(0.5 * (attempt + 1))

    if structured_output and last_error is not None:
        try:
            return _json_fallback(
                system_prompt,
                user_message,
                max_tokens,
                groq_client,
                response_model,
                temperature,
            )
        except Exception as fallback_exc:
            raise last_error from fallback_exc

    raise last_error


def run_my_agent(
    system_prompt,
    user_message,
    max_tokens=500,
    groq_client=None,
    tools=None,
    tool_registry=None,
    verbose=True,
):
    tools = tools or globals().get("my_tools_schema")
    tool_registry = tool_registry or globals().get("MY_TOOL_REGISTRY", {})

    return ask(
        system_prompt,
        user_message,
        max_tokens=max_tokens,
        groq_client=groq_client,
        tools=tools,
        tool_registry=tool_registry,
        verbose=verbose,
    )