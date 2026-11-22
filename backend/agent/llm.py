import json
from pyexpat.errors import messages


def ask(
    system_prompt,
    user_message,
    max_tokens=500,
    groq_client=None,
    tools=None,
    tool_registry=None,
    max_tool_rounds=20,
    verbose=True,
):
    messages = [
        {"role": "system", "content": system_prompt},
        {"role": "user", "content": user_message},
    ]

    if tools:
        for _ in range(max_tool_rounds):
            response = groq_client.chat.completions.create(
                model="openai/gpt-oss-120b",
                messages=messages,
                tools=tools,
                tool_choice="auto",
                max_tokens=max_tokens,
            )

            message = response.choices[0].message

            if not getattr(message, "tool_calls", None):
                return message.content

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
        model="openai/gpt-oss-20b",
        messages=messages,
        max_tokens=max_tokens,
    )
    return response.choices[0].message.content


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