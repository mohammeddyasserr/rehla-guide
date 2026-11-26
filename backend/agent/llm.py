import json
import time
from typing import TypeVar

from pydantic import BaseModel


ResponseModel = TypeVar("ResponseModel", bound=BaseModel)


def _client_for_invocation(groq_client):
    get_next_client = getattr(groq_client, "get_next_client", None)
    return get_next_client() if callable(get_next_client) else groq_client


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
    response = _client_for_invocation(groq_client).chat.completions.create(
        model="openai/gpt-oss-120b",
        messages=messages,
        max_tokens=max_tokens,
        response_format={"type": "json_object"},
    )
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

    if tools:
        for _ in range(max_tool_rounds):
            response = _client_for_invocation(groq_client).chat.completions.create(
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

        return "Stopped: maximum tool-call rounds reached."

    attempts = 3 if structured_output else 1
    last_error: Exception | None = None

    for attempt in range(attempts):
        try:
            response = _client_for_invocation(groq_client).chat.completions.create(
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