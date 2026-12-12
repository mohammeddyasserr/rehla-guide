"""Dense vs hybrid retrieval evaluation harness.

Safety:
* Dry-run is the default and loads no models or Chroma data.
* ``--run`` refuses the production collection name (``rehlai_knowledge``) and
  the production persist directory. Point ``--chroma-path`` at a copied /
  benchmark store only.
* The harness never writes to Chroma; it only queries.

Example (after a benchmark collection exists):
    python -m rag.eval.compare --run --chroma-path /tmp/rehla_eval_chroma \
        --collection rehlai_eval --top-k 5 --output /tmp/retrieval_compare.json
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from collections import defaultdict
from pathlib import Path
from typing import Any, Callable, Iterable

PRODUCTION_COLLECTION = "rehlai_knowledge"
PRODUCTION_CHROMA_PATH = Path(__file__).resolve().parents[1]

# Distinctive terms used when chunk metadata does not yet carry place_id.
# Matching prefers metadata (once the place-document builder adds it) and falls
# back to content terms so the harness is useful before that migration.
PLACE_HINTS: dict[str, tuple[str, ...]] = {
    "giza_pyramids_001": ("giza pyramids", "great sphinx", "أهرامات الجيزة", "أبو الهول"),
    "gem_001": ("grand egyptian museum", "المتحف المصري الكبير"),
    "saqqara_001": ("saqqara", "step pyramid of djoser", "سقارة", "هرم زوسر"),
    "dahshur_001": ("dahshur", "bent pyramid", "red pyramid", "دهشور"),
    "egyptian_museum_001": ("egyptian museum in tahrir", "tahrir", "المتحف المصري", "التحرير"),
    "nmec_001": ("national museum of egyptian civilization", "nmec", "المتحف القومي للحضارة"),
    "khan_khalili_001": ("khan el-khalili", "khan khalili", "خان الخليلي"),
    "moez_street_001": ("al-muizz", "muizz street", "شارع المعز"),
    "al_azhar_001": ("al-azhar mosque", "الجامع الأزهر", "الأزهر"),
    "citadel_001": ("saladin citadel", "muhammad ali mosque", "قلعة صلاح الدين", "مسجد محمد علي"),
    "sultan_hassan_001": ("sultan hassan", "سلطان حسن"),
    "coptic_cairo_001": ("coptic cairo", "hanging church", "ben ezra", "مصر القديمة", "المعلقة"),
    "karnak_001": ("karnak", "الكرنك"),
    "luxor_temple_001": ("luxor temple", "معبد الأقصر"),
    "valley_kings_001": ("valley of the kings", "وادي الملوك"),
    "hatshepsut_001": ("hatshepsut", "deir el-bahari", "حتشبسوت", "الدير البحري"),
    "colossi_memnon_001": ("colossi of memnon", "تمثالا ممنون"),
    "abu_simbel_001": ("abu simbel", "أبو سمبل"),
    "philae_001": ("philae", "فيلة"),
    "nubian_village_001": ("nubian village", "elephantine", "النوبية", "إلفنتين"),
    "high_dam_001": ("high dam", "السد العالي"),
    "bibliotheca_001": ("bibliotheca alexandrina", "library of alexandria", "مكتبة الإسكندرية"),
    "qaitbay_001": ("qaitbay", "قايتباي"),
    "kom_shoqafa_001": ("kom el-shoqafa", "pompey's pillar", "كوم الشقافة", "عمود السواري"),
    "ras_mohammed_001": ("ras mohammed", "رأس محمد"),
    "giftun_001": ("giftun", "جفتون"),
    "siwa_oracle_001": ("oracle of amun", "siwa", "الوحي", "سيوة"),
    "st_catherine_001": ("saint catherine", "mount sinai", "سانت كاترين", "جبل موسى"),
}

_PRICE_OR_HOURS = re.compile(
    r"(\b\d+\s*(egp|usd|eur|جنيه|دولار)\b|\b\d{1,2}:\d{2}\b|ticket price|opening hours|سعر التذكرة|مواعيد)",
    re.IGNORECASE,
)


def load_queries(path: Path) -> dict[str, Any]:
    data = json.loads(path.read_text(encoding="utf-8"))
    queries = data.get("queries")
    if not isinstance(queries, list) or not queries:
        raise ValueError("Query file has no non-empty 'queries' list.")
    ids = set()
    for query in queries:
        for field in ("id", "language", "type", "query"):
            if not query.get(field):
                raise ValueError(f"Query is missing {field!r}: {query!r}")
        if query["language"] not in {"en", "ar"}:
            raise ValueError(f"Unsupported language in {query['id']!r}")
        if query["type"] not in {"place", "not_for_rag"}:
            raise ValueError(f"Unsupported type in {query['id']!r}")
        if query["id"] in ids:
            raise ValueError(f"Duplicate query id: {query['id']!r}")
        ids.add(query["id"])
    return data


def _doc_place_id(doc) -> str | None:
    source = getattr(doc, "source", None)
    for attr in ("place_id", "external_id"):
        value = getattr(source, attr, None) if source is not None else None
        if value:
            return str(value)
    metadata = getattr(doc, "metadata", None)
    if isinstance(metadata, dict):
        for key in ("place_id", "external_id"):
            if metadata.get(key):
                return str(metadata[key])
    # Dataset chunks are identified as ``<place_id>::<section>::<index>``.
    # PDF chunks use an opaque hash, which simply never matches an expected
    # place id. Using the prefix keeps evaluation authoritative instead of
    # relying only on distinctive words in the chunk text.
    doc_id = str(getattr(doc, "doc_id", "") or "")
    if "::" in doc_id:
        return doc_id.split("::", 1)[0]
    return None


def _match_rank(query: dict[str, Any], documents: Iterable[Any]) -> tuple[int | None, int]:
    """Return (1-based rank of first expected place, number of matched places)."""
    expected = set(query.get("expected_place_ids") or [])
    hints = [hint.casefold() for place_id in expected for hint in PLACE_HINTS.get(place_id, ())]
    matched: set[str] = set()
    first_rank: int | None = None

    for rank, doc in enumerate(documents, start=1):
        place_id = _doc_place_id(doc)
        content = (getattr(doc, "content", "") or "").casefold()

        hit_ids: set[str] = set()
        if place_id and place_id in expected:
            hit_ids.add(place_id)
        if hints and any(hint in content for hint in hints):
            # Metadata is authoritative when present; content terms otherwise.
            hit_ids.update(expected)
        if hit_ids:
            matched.update(hit_ids)
            if first_rank is None:
                first_rank = rank
    return first_rank, len(matched)


def _aggregate(rows: list[dict[str, Any]]) -> dict[str, Any]:
    place_rows = [row for row in rows if row["type"] == "place"]
    if not place_rows:
        return {"count": 0, "hit_rate": 0.0, "mrr": 0.0, "recall": 0.0}
    hits = sum(1 for row in place_rows if row["first_rank"] is not None)
    mrr = sum(1.0 / row["first_rank"] for row in place_rows if row["first_rank"] is not None) / len(place_rows)
    recall = sum(
        (row["matched_places"] / max(1, len(row["expected_place_ids"]))) for row in place_rows
    ) / len(place_rows)
    return {
        "count": len(place_rows),
        "hit_rate": round(hits / len(place_rows), 4),
        "mrr": round(mrr, 4),
        "recall": round(recall, 4),
    }


def _not_for_rag_risk(rows: list[dict[str, Any]]) -> dict[str, Any]:
    rows = [row for row in rows if row["type"] == "not_for_rag"]
    if not rows:
        return {"count": 0, "risk_rate": 0.0}
    risky = sum(1 for row in rows if row["price_or_hours_leak"])
    return {"count": len(rows), "risk_rate": round(risky / len(rows), 4)}


def evaluate(
    queries: list[dict[str, Any]],
    retrieve: Callable[[str], list[Any]],
) -> dict[str, Any]:
    rows: list[dict[str, Any]] = []
    for query in queries:
        documents = retrieve(query["query"])
        first_rank, matched = _match_rank(query, documents)
        leak = query["type"] == "not_for_rag" and any(
            _PRICE_OR_HOURS.search(getattr(doc, "content", "") or "") for doc in documents
        )
        rows.append(
            {
                "id": query["id"],
                "language": query["language"],
                "type": query["type"],
                "query": query["query"],
                "expected_place_ids": query.get("expected_place_ids") or [],
                "first_rank": first_rank,
                "matched_places": matched,
                "price_or_hours_leak": leak,
                "top_doc_ids": [getattr(doc, "doc_id", None) for doc in documents],
            }
        )

    by_language = {
        language: _aggregate([row for row in rows if row["language"] == language])
        for language in ("en", "ar")
    }
    return {
        "overall": _aggregate(rows),
        "by_language": by_language,
        "not_for_rag": _not_for_rag_risk(rows),
        "per_query": rows,
    }


def _run_comparison(args: argparse.Namespace, queries: list[dict[str, Any]]) -> dict[str, Any]:
    if args.collection == PRODUCTION_COLLECTION:
        raise RuntimeError("Refusing to evaluate the production Chroma collection; use a benchmark copy.")
    chroma_path = Path(args.chroma_path).resolve()
    if chroma_path == PRODUCTION_CHROMA_PATH.resolve():
        raise RuntimeError("Refusing to evaluate the production Chroma persist directory.")
    if not chroma_path.exists():
        raise RuntimeError(f"Benchmark Chroma path does not exist: {chroma_path}")

    from rag.embeddings import LocalEmbedder
    from rag.retrieval.dense import DenseRetriever
    from rag.retrieval.hybrid import HybridRetriever
    from rag.retrieval.sparse import SparseIndex
    from rag.vector_store import ChromaStore

    store = ChromaStore()
    store.persist_directory = chroma_path
    store.collection_name = args.collection
    if store.count() == 0:
        raise RuntimeError(f"Benchmark collection {args.collection!r} is empty.")

    embedder = LocalEmbedder()
    dense = DenseRetriever(store, embedder, top_k=args.top_k)
    sparse = SparseIndex(store, top_k=args.top_k)
    hybrid = HybridRetriever(
        dense,
        sparse,
        top_k=args.top_k,
        dense_top_k=args.top_k,
        sparse_top_k=args.top_k,
        rrf_k=args.rrf_k,
        dense_weight=args.dense_weight,
        sparse_weight=args.sparse_weight,
        embedder=embedder,
    )

    dense_report = evaluate(queries, lambda query: dense.retrieve(query, top_k=args.top_k))
    hybrid_report = evaluate(
        queries,
        lambda query: hybrid.retrieve(query, top_k=args.top_k).documents,
    )

    def delta(metric: str) -> float:
        return round(
            hybrid_report["overall"][metric] - dense_report["overall"][metric],
            4,
        )

    return {
        "mode": "run",
        "chroma_path": str(chroma_path),
        "collection": args.collection,
        "top_k": args.top_k,
        "dense": dense_report,
        "hybrid": hybrid_report,
        "delta": {
            "hit_rate": delta("hit_rate"),
            "mrr": delta("mrr"),
            "recall": delta("recall"),
        },
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Compare dense vs hybrid retrieval on EN/AR queries.")
    parser.add_argument(
        "--queries",
        type=Path,
        default=Path(__file__).with_name("queries.json"),
        help="JSON query file.",
    )
    parser.add_argument("--run", action="store_true", help="Run against a benchmark Chroma collection.")
    parser.add_argument("--chroma-path", help="Benchmark Chroma persist directory (never production).")
    parser.add_argument("--collection", default="rehlai_eval", help="Benchmark collection name.")
    parser.add_argument("--top-k", type=int, default=5)
    parser.add_argument("--rrf-k", type=int, default=60)
    parser.add_argument("--dense-weight", type=float, default=1.0)
    parser.add_argument("--sparse-weight", type=float, default=1.0)
    parser.add_argument("--output", type=Path, help="Optional JSON report path.")
    args = parser.parse_args(argv)

    try:
        data = load_queries(args.queries)
    except (OSError, ValueError, json.JSONDecodeError) as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 2

    queries = data["queries"]
    place_count = sum(1 for query in queries if query["type"] == "place")
    not_for_rag = len(queries) - place_count
    print(f"Queries: {len(queries)} ({place_count} place, {not_for_rag} not_for_rag)")
    print(f"Languages: {dict((lang, sum(1 for q in queries if q['language'] == lang)) for lang in ('en', 'ar'))}")
    print(f"Place coverage: {len({pid for q in queries for pid in q.get('expected_place_ids', [])})} place ids")

    if not args.run:
        print("Dry-run: no model loaded, no Chroma store opened, no queries executed.")
        if args.output:
            args.output.write_text(
                json.dumps({"mode": "dry-run", "queries": queries}, ensure_ascii=False, indent=2),
                encoding="utf-8",
            )
        return 0

    if not args.chroma_path:
        print("ERROR: --run requires --chroma-path pointing at a benchmark store.", file=sys.stderr)
        return 2

    try:
        report = _run_comparison(args, queries)
    except Exception as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 3

    if args.output:
        args.output.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")

    print(json.dumps({
        "dense": report["dense"]["overall"],
        "hybrid": report["hybrid"]["overall"],
        "delta": report["delta"],
        "dense_by_language": report["dense"]["by_language"],
        "hybrid_by_language": report["hybrid"]["by_language"],
        "dense_not_for_rag": report["dense"]["not_for_rag"],
        "hybrid_not_for_rag": report["hybrid"]["not_for_rag"],
    }, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
