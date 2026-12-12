"""RAG agent citation/provenance flow (no network, no Chroma)."""

from agent.agents.rag import rag as rag_module
from agent.i18n import t


def test_rag_agent_returns_citations_from_retrieval(monkeypatch) -> None:
    def fake_rag_tool(**kwargs):
        return {
            "query": kwargs.get("query"),
            "results": [
                {
                    "doc_id": "doc-1",
                    "content": "x" * 600,
                    "collection": "places",
                    "section": "history",
                    "score": 0.87,
                    "source_type": "pdf",
                    "source": {"source_file": "pyramids.pdf"},
                }
            ],
            "documents": ["x" * 600],
            "methods_used": ["dense", "sparse"],
        }

    def fake_ask(system_prompt, user_message, **kwargs):
        assert "The pyramids" not in system_prompt  # answer text is generated
        assert "x" * 100 in system_prompt  # retrieved evidence is included
        return "The pyramids were built over many generations."

    monkeypatch.setattr(rag_module, "rag_tool", fake_rag_tool)
    monkeypatch.setattr(rag_module, "ask", fake_ask)

    result = rag_module.rag_agent(
        {
            "messages": [{"role": "user", "content": "Tell me about the pyramids."}],
            "knowledge_question": "Tell me about the pyramids.",
            "response_language": "en",
        },
        groq_client=object(),
    )

    assert result["knowledge_answer"].startswith("The pyramids")
    assert result["agent_results"]["rag"]["status"] == "success"
    assert result["agent_results"]["rag"]["citation_count"] == 1

    citation = result["rag_citations"][0]
    assert citation["doc_id"] == "doc-1"
    assert citation["query"] == "Tell me about the pyramids."
    assert citation["collection"] == "places"
    assert citation["score"] == 0.87
    assert citation["source"]["source_file"] == "pyramids.pdf"
    # Excerpts are capped so API responses stay small.
    assert len(citation["excerpt"]) == 400


def test_rag_agent_does_not_duplicate_citations(monkeypatch) -> None:
    """A source retrieved by two sub-queries is listed once, not twice."""

    def fake_rag_tool(**kwargs):
        return {
            "query": kwargs.get("query"),
            "results": [
                {"doc_id": "doc-1", "content": "same", "source": {}},
                {"doc_id": "doc-1", "content": "same", "source": {}},
            ],
            "documents": ["same"],
        }

    def fake_ask(system_prompt, user_message, **kwargs):
        return "answer"

    monkeypatch.setattr(rag_module, "rag_tool", fake_rag_tool)
    monkeypatch.setattr(rag_module, "ask", fake_ask)

    result = rag_module.rag_agent(
        {
            "messages": [{"role": "user", "content": "question"}],
            "knowledge_question": "question",
        },
        groq_client=object(),
    )

    # A document repeated in one retrieval result is still one source.
    assert len(result["rag_citations"]) == 1
    assert result["rag_citations"][0]["doc_id"] == "doc-1"
    assert result["rag_citations"][0]["query"] == "question"


def test_tool_payload_sent_to_model_is_compact_and_deduplicated(monkeypatch) -> None:
    """The model gets one capped copy of each document; citations keep full text."""

    long_text = "y" * 5000

    def fake_rag_tool(**kwargs):
        return {
            "query": kwargs.get("query"),
            "results": [
                {"doc_id": "doc-1", "content": long_text, "collection": "place"},
                {"doc_id": "doc-1", "content": long_text, "collection": "place"},
                {"doc_id": "doc-2", "content": long_text, "collection": "place"},
            ],
            "documents": [long_text, long_text, long_text],
            "methods_used": ["dense", "sparse"],
        }

    captured = {}

    def fake_ask(system_prompt, user_message, **kwargs):
        captured["prompt"] = system_prompt
        return "answer"

    monkeypatch.setattr(rag_module, "rag_tool", fake_rag_tool)
    monkeypatch.setattr(rag_module, "ask", fake_ask)

    result = rag_module.rag_agent(
        {
            "messages": [{"role": "user", "content": "question"}],
            "knowledge_question": "question",
        },
        groq_client=object(),
    )

    prompt = captured["prompt"]
    # The duplicate document is sent once, and each passage is capped.
    assert prompt.count("y" * rag_module.RAG_TOOL_MAX_DOC_CHARS) == 2
    assert "y" * (rag_module.RAG_TOOL_MAX_DOC_CHARS + 1) not in prompt
    # Internal IDs are not exposed to the model.
    assert "doc-1" not in prompt
    # Citations are still built from the full, unfiltered retrieval result.
    assert len(result["rag_citations"]) == 2


def test_grounding_guard_flags_invented_collection():
    evidence = (
        "The Grand Egyptian Museum houses the complete Tutankhamun collection, "
        "the Grand Staircase, and the colossal statue of Ramesses II."
    ).casefold()
    claims = rag_module._unsupported_claims(
        "The museum includes items from the Turin Collection.",
        evidence,
        "What is in the Grand Egyptian Museum?",
    )
    assert any("Turin" in claim for claim in claims)


def test_grounding_guard_does_not_treat_clock_times_as_claims():
    evidence = "The museum is open daily.".casefold()
    assert rag_module._unsupported_claims(
        "It opens at 8:00 and closes at 17:30.",
        evidence,
        "When does it open?",
    ) == []


def test_grounding_guard_allows_sentence_start_word():
    evidence = "The Grand Egyptian Museum is in Giza.".casefold()
    assert rag_module._unsupported_claims(
        "Visa requirements depend on your nationality.",
        evidence,
        "Do I need a visa?",
    ) == []


def test_extractive_passage_uses_a_readable_title_and_hides_doc_id():
    passage = rag_module._passage_text({
        "doc_id": "gem_001::overview::0",
        "section": None,
        "content": (
            "Grand Egyptian Museum (المتحف المصري الكبير)\n"
            "Category: museum\nCity: Giza\nRecommended visit duration: 240 minutes"
        ),
    })
    assert "gem_001" not in passage
    assert passage.startswith("- **Grand Egyptian Museum")
    assert "Category: museum" in passage

    generic = rag_module._passage_text({
        "doc_id": "citadel_001::overview::2",
        "content": "Suitable for: families; history lovers",
    })
    assert "citadel_001" not in generic
    assert generic == "- Suitable for: families; history lovers"


def test_rag_agent_failure_returns_grounded_excerpts(monkeypatch) -> None:
    def exploding_ask(*args, **kwargs):
        raise RuntimeError("provider unavailable")

    def fake_rag_tool(**kwargs):
        return {
            "query": kwargs.get("query"),
            "documents": ["The Egyptian Museum is in Cairo."],
            "results": [
                {
                    "doc_id": "doc-1",
                    "content": "The Egyptian Museum is in Cairo.",
                    "collection": "history",
                    "section": "museums",
                    "score": 0.9,
                    "source_type": "dense_retrieval",
                    "source": {"source_file": "test.md"},
                }
            ],
            "methods_used": ["dense"],
        }

    monkeypatch.setattr(rag_module, "ask", exploding_ask)
    monkeypatch.setattr(rag_module, "rag_tool", fake_rag_tool)

    result = rag_module.rag_agent(
        {
            "messages": [{"role": "user", "content": "question"}],
            "knowledge_question": "question",
            "response_language": "en",
        },
        groq_client=object(),
    )

    assert result["agent_results"]["rag"]["status"] == "fallback"
    assert "The Egyptian Museum is in Cairo." in result["knowledge_answer"]
    assert len(result["rag_citations"]) == 1


def test_rag_agent_failure_without_retrieval_is_safe(monkeypatch) -> None:
    def exploding_ask(*args, **kwargs):
        raise RuntimeError("provider unavailable")

    def exploding_rag_tool(**kwargs):
        raise RuntimeError("index unavailable")

    monkeypatch.setattr(rag_module, "ask", exploding_ask)
    monkeypatch.setattr(rag_module, "rag_tool", exploding_rag_tool)

    result = rag_module.rag_agent(
        {
            "messages": [{"role": "user", "content": "question"}],
            "knowledge_question": "question",
            "response_language": "en",
        },
        groq_client=object(),
    )

    assert result["agent_results"]["rag"]["status"] == "failed"
    assert "rag_citations" not in result


def test_rag_agent_empty_retrieval_returns_safe_message(monkeypatch) -> None:
    """An empty knowledge base must not let the model answer from thin air."""

    def fake_rag_tool(**kwargs):
        return {
            "query": kwargs.get("query"),
            "results": [],
            "documents": [],
            "methods_used": [],
        }

    def fake_ask(system_prompt, user_message, **kwargs):
        kwargs["tool_registry"]["rag_tool"](query="Cairo attractions")
        return "Cairo has many attractions that I remember from training data."

    monkeypatch.setattr(rag_module, "rag_tool", fake_rag_tool)
    monkeypatch.setattr(rag_module, "ask", fake_ask)

    result = rag_module.rag_agent(
        {
            "messages": [{"role": "user", "content": "Cairo attractions?"}],
            "knowledge_question": "Cairo attractions?",
            "response_language": "en",
        },
        groq_client=object(),
    )

    assert result["knowledge_answer"] == t("en", "rag_empty")
    assert result["agent_results"]["rag"]["status"] == "empty"
    assert result["rag_citations"] == []
    assert "training data" not in result["knowledge_answer"]


def test_rag_agent_keeps_a_generated_answer(monkeypatch) -> None:
    """A normal generation is returned unchanged when evidence exists."""

    def fake_rag_tool(**kwargs):
        return {
            "query": kwargs.get("query"),
            "results": [
                {"doc_id": "doc-1", "content": "Cairo has many attractions.", "source": {}},
            ],
            "documents": ["Cairo has many attractions."],
        }

    def fake_ask(system_prompt, user_message, **kwargs):
        return "An answer grounded in the retrieved evidence."

    monkeypatch.setattr(rag_module, "rag_tool", fake_rag_tool)
    monkeypatch.setattr(rag_module, "ask", fake_ask)

    result = rag_module.rag_agent(
        {
            "messages": [{"role": "user", "content": "Cairo attractions?"}],
            "knowledge_question": "Cairo attractions?",
            "response_language": "en",
        },
        groq_client=object(),
    )

    assert result["knowledge_answer"] == "An answer grounded in the retrieved evidence."
    assert result["agent_results"]["rag"]["status"] == "success"


def test_rag_agent_leaves_room_for_a_complete_answer(monkeypatch) -> None:
    """Long multi-place answers must not be cut off mid-sentence."""

    captured = {}

    def fake_rag_tool(**kwargs):
        return {
            "query": kwargs.get("query"),
            "results": [
                {"doc_id": "doc-1", "content": "Luxor has many places.", "source": {}},
            ],
            "documents": ["Luxor has many places."],
        }

    def fake_ask(system_prompt, user_message, **kwargs):
        captured.update(kwargs)
        return "A complete answer."

    monkeypatch.setattr(rag_module, "rag_tool", fake_rag_tool)
    monkeypatch.setattr(rag_module, "ask", fake_ask)

    rag_module.rag_agent(
        {
            "messages": [{"role": "user", "content": "Best places in Luxor?"}],
            "knowledge_question": "Best places in Luxor?",
            "response_language": "en",
        },
        groq_client=object(),
    )

    assert captured["max_tokens"] >= 1000


def test_short_price_followup_searches_the_previous_topic(monkeypatch) -> None:
    queries = []

    def fake_rag_tool(**kwargs):
        queries.append(kwargs.get("query"))
        return {
            "query": kwargs.get("query"),
            "results": [
                {"doc_id": "doc-1", "content": "Luxor ticket prices vary.", "source": {}},
            ],
            "documents": ["Luxor ticket prices vary."],
        }

    def fake_ask(system_prompt, user_message, **kwargs):
        return "Ticket prices vary."

    monkeypatch.setattr(rag_module, "rag_tool", fake_rag_tool)
    monkeypatch.setattr(rag_module, "ask", fake_ask)

    rag_module.rag_agent(
        {
            "messages": [
                {"role": "user", "content": "ايه هي المعالم الاثريه في الاقصر؟"},
                {"role": "assistant", "content": "الأقصر بها معابد كثيرة."},
                {"role": "user", "content": "عاوز اعرف الاسعار"},
            ],
            "knowledge_question": "عاوز اعرف الاسعار",
            "response_language": "ar",
        },
        groq_client=object(),
    )

    # The short follow-up has no topic of its own; the previous question is
    # added so retrieval returns prices for Luxor, not an unrelated place.
    assert queries
    assert "الاقصر" in queries[0]


def test_short_followup_detection():
    assert rag_module._is_short_followup("عاوز اعرف الاسعار")
    assert rag_module._is_short_followup("What are the ticket prices?")
    assert rag_module._is_short_followup("وعن تذكرة الأجانب؟")
    assert rag_module._is_short_followup("متى يفتح؟")
    # A question that names its own place is not a follow-up, even when it is
    # short and asks about a price.
    assert not rag_module._is_short_followup("كم سعر تذكرة معبد الكرنك؟")
    assert not rag_module._is_short_followup("كم سعر تذكرة المتحف المصري؟")
    assert not rag_module._is_short_followup("كم سعر تذكرة قلعة قايتباي؟")
    assert not rag_module._is_short_followup(
        "What are the top archaeological landmarks in Luxor and Aswan?"
    )


def test_known_arabic_mistranslations_are_corrected():
    fixed = rag_module._fix_arabic_terms(
        "تقع محرقة الجيزة قرب منعفي، وهي العجبة الوحيدة. "
        "الهرم الأكبر الوحي الوحيدة. مدينة الموقع: حلوان (Giza)."
    )
    assert "محرقة" not in fixed
    assert "جبانة" in fixed
    assert "منقرع" in fixed
    assert "العجيبة" in fixed
    assert "الوحي الوحيدة" not in fixed
    assert "حلوان" not in fixed
    assert "الجيزة (Giza)" in fixed


def test_al_azhar_short_name_matches_its_documents():
    document = {
        "doc_id": "al_azhar_001::practical::0",
        "content": "{}",
        "metadata": {
            "place_name": "Al-Azhar Mosque",
            "name_arabic": "الجامع الأزهر",
        },
    }
    # Users say "مسجد الأزهر", while the record says "الجامع الأزهر".
    assert rag_module.place_match_score(
        document, "كم سعر تذكرة مسجد الأزهر؟"
    ) >= 6


def test_extractive_price_question_without_price_says_unknown():
    results = [{
        "query": "كم سعر تذكرة مسجد الأزهر؟",
        "results": [{
            "doc_id": "al_azhar_001::practical::0",
            "section": "practical",
            "content": '{"opening_hours": {"daily_hours": "08:00-17:00"}}',
        }],
    }]
    answer = rag_module._extractive_answer(results, "ar")
    assert "لا يتوفر سعر تذكرة" in answer

    priced = [{
        "query": "كم سعر تذكرة معبد الكرنك؟",
        "results": [{
            "doc_id": "karnak_001::practical::0",
            "section": "practical",
            "content": (
                '{"prices": {"currency": "EGP", "tickets": '
                '[{"name": "Entry", "foreigner_adult": 220}]}}'
            ),
        }],
    }]
    assert "لا يتوفر سعر تذكرة" not in rag_module._extractive_answer(priced, "ar")


def test_answer_language_mismatch_detection():
    assert rag_module._answer_language_mismatch(
        "The ticket prices for foreigners are 220 EGP.", "ar"
    )
    assert not rag_module._answer_language_mismatch(
        "سعر تذكرة معبد الكرنك (Karnak Temple) هو 220 جنيهًا.", "ar"
    )
    assert not rag_module._answer_language_mismatch(
        "Karnak Temple (معبد الكرنك) costs 220 EGP.", "en"
    )


def test_extractive_answer_prefers_arabic_passages():
    results = [{
        "query": "كم سعر تذكرة معبد الكرنك؟",
        "results": [
            {
                "doc_id": "k::practical::0",
                "section": "practical",
                "content": (
                    '{"prices": {"currency": "EGP", "tickets": '
                    '[{"name": "Entry", "foreigner_adult": 220}]}}'
                ),
            },
            {
                "doc_id": "k::overview::0",
                "content": "Karnak Temple is a vast complex in Luxor, Egypt.",
            },
            {
                "doc_id": "k::overview::1",
                "content": "Karnak Temple has a famous hypostyle hall with 134 columns.",
            },
            {
                "doc_id": "k::overview::2",
                "content": "معبد الكرنك مجمع معابد ضخم مخصص للإله آمون رع.",
            },
        ],
    }]
    answer = rag_module._extractive_answer(results, "ar")
    assert "معبد الكرنك مجمع معابد ضخم" in answer
