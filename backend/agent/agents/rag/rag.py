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
Use the rag_tool to answer the user's question by retrieving relevant travel knowledge from the knowledge base.
Search with a standalone query that resolves references from the conversation.
you can use the rag_tool multiple times with different queries to retrieve more information if needed.
Answer only from the retrieved context. If the context is insufficient, say so clearly.
Do not invent facts or sources.
""".strip()


def _message_text(message):
    if hasattr(message, "content"):
        return str(message.content)
    if isinstance(message, dict):
        return str(message.get("content", ""))
    return str(message)


def rag_agent(state, groq_client=None):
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

    groq_client = groq_client or state.get("groq_client")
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
            embedder=state.get("embedder"),
            **kwargs,
        )
        retrieval_results.append(result.model_dump())
        return result.model_dump()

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
        "agent_results": {
            "rag": {
                "status": "completed",
                "original_question": latest_text,
                "answer": answer,
                "retrievals": retrieval_results,
            }
        }
    }