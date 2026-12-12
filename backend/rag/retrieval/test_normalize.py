"""Arabic-aware tokenization for keyword retrieval."""

import os
import sys
from pathlib import Path

BACKEND_DIR = Path(__file__).resolve().parents[2]
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

os.environ.setdefault("DATABASE_URL", "sqlite://")

from rag.retrieval.normalize import normalize_arabic, tokenize  # noqa: E402


def test_arabic_question_mark_is_not_part_of_the_last_token():
    # "كم سعر تذكرة الكرنك؟" used to yield "الكرنك؟" as the final token, so the
    # Karnak chunk was never retrieved for the most natural Arabic phrasing.
    assert tokenize("كم سعر تذكرة الكرنك؟") == ["كم", "سعر", "تذكره", "الكرنك"]


def test_arabic_comma_does_not_glue_tokens():
    assert tokenize("الكرنك، وادي الملوك") == ["الكرنك", "وادي", "الملوك"]


def test_hamza_and_ta_marbuta_are_normalized():
    assert normalize_arabic("تذكرة") == "تذكره"
    assert tokenize("أسعار الأقصر") == ["اسعار", "الاقصر"]


def test_arabic_indic_digits_stay_tokens():
    assert tokenize("٣ أيام") == ["٣", "ايام"]
