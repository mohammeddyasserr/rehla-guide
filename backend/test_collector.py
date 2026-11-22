import os
from dotenv import load_dotenv
from openai import OpenAI
from agent.agents.collector.agent import create_planning_agent

load_dotenv()


groq_client = OpenAI(
    api_key=os.getenv("GROQ_API_KEY"),
    base_url="https://api.groq.com/openai/v1",
)

planning_agent = create_planning_agent(groq_client)

state = {
    "messages": [
        {
            "role": "user",
            "content": "I want to travel to Paris for 5 days"
        }
    ],
    "trip_requirements": {},
    "agent_results": {}
}

result = planning_agent(state)

print("\nResponse:")
print(result["response"])

print("\nTrip Requirements:")
print(result["trip_requirements"])

print("\nMissing Information:")
print(result["missing_information"])

print("\nRequires User Input:")
print(result["requires_user_input"])

print("\nAgent Results:")
print(result["agent_results"])