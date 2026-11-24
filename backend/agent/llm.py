import json
from typing import TypeVar

from pydantic import BaseModel


ResponseModel = TypeVar("ResponseModel", bound=BaseModel)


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
            response = groq_client.chat.completions.create(
                model="openai/gpt-oss-120b",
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

    response = groq_client.chat.completions.create(
        model="openai/gpt-oss-120b",
        messages=messages,
        max_tokens=max_tokens,
        **completion_options,
    )
    return _response_content(
        response.choices[0].message,
        structured_output,
        response_model,
    )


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