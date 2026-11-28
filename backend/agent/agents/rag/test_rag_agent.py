import os
from pathlib import Path

from dotenv import load_dotenv
from openai import OpenAI

from agent.agents.rag.rag import rag_agent
from rag.embeddings import LocalEmbedder
embedder=LocalEmbedder()

backend_env = Path(__file__).resolve().parents[3] / ".env"
load_dotenv(backend_env)

GROQ_API_KEY = os.getenv("groq_api_mohammed") or next(
    (
        value
        for name, value in os.environ.items()
        if name.lower().startswith("groq_api_") and value
    ),
    None,
)

if not GROQ_API_KEY:
    raise RuntimeError("Set GROQ_API_KEY or add a groq_api_* key to backend/.env")

groq_client = OpenAI(
    api_key=GROQ_API_KEY,
    base_url="https://api.groq.com/openai/v1",
)


def test_rag_agent_with_state():
    state = {
        "messages": [
            {
                "role": "human",
                "content": "I am planning a week-long trip through Egypt and want a mix of history, culture, and practical sightseeing advice."
            },
            {
                "role": "assistant",
                "content": "I can help organize the trip and gather reliable information about the destinations and landmarks."
            },
            {
                "role": "human",
                "content": "can you tell me who build the pyramids and what is the myths surrounding them?"
            },
    ],
        "embedder": embedder,
    }

    result = rag_agent(state, groq_client=groq_client)

    rag_result = result["agent_results"]["rag"]
    return result


if __name__ == "__main__":
    print(test_rag_agent_with_state())
    print("RAG agent test passed")
