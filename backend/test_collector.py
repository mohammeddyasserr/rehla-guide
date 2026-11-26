from agent.agents.collector.agent import create_collector_agent

# The collector no longer calls the LLM: the orchestrator extracts
# `trip_updates` once, and the collector merges and validates them.
collector_agent = create_collector_agent()

state = {
    "messages": [
        {
            "role": "user",
            "content": "I want to travel to Paris for 5 days"
        }
    ],
    "trip_updates": {"destination": "Paris", "duration_days": 5},
    "trip_requirements": { 'traveler_count': 2},
    "agent_results": {}
}

result = collector_agent(state)

print("\nClarification Prompt:")
print(result["clarification_prompt"])

print("\nTrip Requirements:")
print(result["trip_requirements"])

print("\nMissing Information:")
print(result["missing_information"])

print("\nRequires User Input:")
print(result["requires_user_input"])

print("\nAgent Results:")
print(result["agent_results"])
