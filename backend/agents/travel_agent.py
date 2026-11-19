from backend.rag.knowledge import travel_knowledge


class TravelAgent:
    def answer(self, message: str) -> str:
        normalized = message.lower()
        for city, guidance in travel_knowledge.items():
            if city in normalized:
                return guidance

        return (
            "Tell me the destination, trip length, budget, and interests "
            "(such as food, culture, nature, or shopping), and I can prepare "
            "a practical itinerary."
        )


travel_agent = TravelAgent()
