from agent.llm import ask
from agent.tools.rag_tool import rag_tool


RAG_TOOLS_SCHEMA = [
    {
        "type": "function",
        "function": {
            "name": "rag_tool",
            "description": "Retrieve relevant travel knowledge for a user question.it use hybrid retrieval with both dense and sparse search.",
            "parameters": {
                "type": "object",
                "properties": {
                    "query": {
                        "type": "string",
                        "description": "A clear standalone search query.",
                    },
                    "top_k": {
                        "type": "integer",
                        "description": "Maximum number of documents to return.",
                        "default": 7,
                    },
                    "dense_top_k": {
                        "type": "integer",
                        "description": "Maximum number of documents to return from dense retrieval.",
                        "default": 8,
                    },
                    "sparse_top_k": {
                        "type": "integer",
                        "description": "Maximum number of documents to return from sparse retrieval.",
                        "default": 8,
                    },
                },
                "required": ["query"],
            },
        },
    }
]


RAG_SYSTEM_PROMPT = """
You are RehlaAI's travel knowledge assistant.

Use rag_tool to retrieve relevant information before answering.

- Analyze the user's question and identify distinct topics or information requests.
- If the question contains multiple requests, split it into separate, standalone search queries.
- Call rag_tool separately for each query. Never combine multiple topics into one query.
- If the question contains only one request, use a single query.
- Resolve conversational references to make each query self-contained.
- You may make additional retrieval calls if needed (maximum 5 calls per question).

Example:

User: "Who built the pyramids and what are the myths surrounding them?"

Call 1: "Who built the Egyptian pyramids?"

Call 2: "What are the myths surrounding the Egyptian pyramids?"

Answer all parts using only the retrieved context. If information is insufficient, say so clearly. Never invent facts or sources.
""".strip()


def _message_text(message):
    if hasattr(message, "content"):
        return str(message.content)
    if isinstance(message, dict):
        return str(message.get("content", ""))
    return str(message)


def rag_agent(state, groq_client=None, embedder=None):
    messages = state.get("messages", [])

    if not messages:
        return {
            "agent_results": {
                "rag": {
                    "status": "failed",
                    "error": "No conversation messages found.",
                }
            }
        }

    groq_client = groq_client # or state.get("groq_client")
    if groq_client is None:
        return {
            "agent_results": {
                "rag": {
                    "status": "failed",
                    "error": "A Groq client was not provided.",
                }
            }
        }

    conversation = messages[:-1]
    latest_message = messages[-1]
    latest_text = _message_text(latest_message)

    history_text = "\n".join(
        f"{getattr(message, 'type', message.__class__.__name__)}: {_message_text(message)}"
        for message in conversation
    )

    user_message = (
        f"Conversation history:\n{history_text or 'None'}\n\n"
        f"Latest question:\n{latest_text}"
    )

    retrieval_results = []

    def retrieve(**kwargs):
        result = rag_tool(
            embedder=embedder or state.get("embedder"),
            **kwargs,
        )
        retrieval_results.append(result)
        return result

    answer = ask(
        system_prompt=RAG_SYSTEM_PROMPT,
        user_message=user_message,
        max_tokens=700,
        groq_client=groq_client,
        tools=RAG_TOOLS_SCHEMA,
        tool_registry={"rag_tool": retrieve},
        verbose=True,
    )

    return {
        "response": answer,
        "rag_answer": [{
                "original_question": latest_text,
                "answer": answer,
            }],
        "agent_results": {
            "rag": {
                "status": "success",
            }
        }
    }


def create_rag_agent(groq_client=None, embedder=None):
    def rag_agent_node(state):
        result = rag_agent(state, groq_client=groq_client, embedder=embedder)
        result["requires_user_input"] = False
        return result

    return rag_agent_node