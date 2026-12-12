"""CLI for the RehlaAI places importer.

Dry-run is the default and performs **zero** database or vector writes. Apply
mode is intentionally hard to reach: it requires ``--apply --staging``, a
separate ``REHLA_STAGING_DATABASE_URL`` (never ``DATABASE_URL``), a non-default
batch id, and ``REHLA_STAGING_CONFIRMED=1``. It refuses to run when the staging
target has the same identity as ``DATABASE_URL``.

Usage:
    python -m importers.run --source /path/to/rehlaai_rag_data_enhanced.json \
        --report /tmp/rehla_dry_run.json

    # Only after staging identity/isolation is verified:
    REHLA_STAGING_DATABASE_URL=postgresql://... REHLA_STAGING_CONFIRMED=1 \
        python -m importers.run --source ... --apply --staging --batch-id <id>
"""

from __future__ import annotations

import argparse
import hashlib
import json
import sys
from collections import Counter
from pathlib import Path
from typing import Any

from importers.normalize import NormalizationError, NormalizationResult, normalize_dataset
from importers.staging import StagingConfigError, resolve_staging_target


def load_dataset(path: Path) -> tuple[dict[str, Any], str, bytes]:
    content = path.read_bytes()
    digest = hashlib.sha256(content).hexdigest()
    try:
        dataset = json.loads(content.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise NormalizationError(f"Dataset is not valid UTF-8 JSON: {exc}") from exc
    if not isinstance(dataset, dict):
        raise NormalizationError("Dataset root must be a JSON object.")
    return dataset, digest, content


def build_report(
    result: NormalizationResult,
    *,
    source: Path,
    source_sha256: str,
    dataset_meta: dict[str, Any],
    batch_id: str,
) -> dict[str, Any]:
    price_counts = Counter(place["price_status"] for place in result.places)
    hours_counts = Counter(place["hours_status"] for place in result.places)
    category_counts = Counter(place["category"]["main"] for place in result.places)
    city_counts = Counter(place["city"] for place in result.places)

    below_90 = [
        place["external_id"]
        for place in result.places
        if place["average_visit"] is not None and place["average_visit"] < 90
    ]
    no_weekday_hours = [
        place["external_id"] for place in result.places if not place["opening_hours"]
    ]
    ticket_keys = Counter(
        key for place in result.places for key in place["ticket_price"]
    )

    summaries = []
    for place in result.places:
        warnings = place["place_metadata"]["normalization"]["warnings"]
        summaries.append(
            {
                "external_id": place["external_id"],
                "name": place["name"],
                "name_ar": place["name_ar"],
                "city": place["city"],
                "category": place["category"]["main"],
                "price_status": place["price_status"],
                "hours_status": place["hours_status"],
                "weekdays_open": len(place["opening_hours"]),
                "ticket_keys": sorted(place["ticket_price"]),
                "average_visit": place["average_visit"],
                "is_active": place["is_active"],
                "warnings": warnings,
            }
        )

    return {
        "mode": "dry-run",
        "source": str(source),
        "source_sha256": source_sha256,
        "dataset": {
            "project": dataset_meta.get("project"),
            "version": dataset_meta.get("version"),
            "note": dataset_meta.get("note"),
        },
        "batch_id": batch_id,
        "summary": {
            "places_in_source": len(result.places) + result.rejected,
            "places_normalized": len(result.places),
            "places_rejected": result.rejected,
            "price_status": dict(sorted(price_counts.items())),
            "hours_status": dict(sorted(hours_counts.items())),
            "categories": dict(sorted(category_counts.items())),
            "cities": dict(sorted(city_counts.items())),
            "ticket_keys": dict(sorted(ticket_keys.items())),
            "places_without_weekday_hours": no_weekday_hours,
            "durations_below_90": below_90,
            "child_price_rows": sum(
                1 for place in result.places for key in place["ticket_price"] if key.endswith("_child")
            ),
            "warnings_total": sum(
                len(place["place_metadata"]["normalization"]["warnings"])
                for place in result.places
            ),
        },
        "global_warnings": result.global_warnings,
        "errors": result.errors,
        "places": summaries,
        "writes": {
            "database_writes": 0,
            "activations": 0,
            "deletions": 0,
            "chroma_writes": 0,
        },
    }


def format_summary(report: dict[str, Any]) -> str:
    summary = report["summary"]
    lines = [
        f"Source: {report['source']}",
        f"SHA-256: {report['source_sha256']}",
        f"Dataset: {report['dataset'].get('project')} v{report['dataset'].get('version')}",
        f"Batch: {report['batch_id']}",
        "",
        f"Places: {summary['places_normalized']} normalized, {summary['places_rejected']} rejected",
        f"Price status: {summary['price_status']}",
        f"Hours status: {summary['hours_status']}",
        f"Categories: {summary['categories']}",
        f"Cities: {summary['cities']}",
        f"Ticket keys: {summary['ticket_keys']}",
        f"Places without weekday hours ({len(summary['places_without_weekday_hours'])}): "
        f"{', '.join(summary['places_without_weekday_hours']) or 'none'}",
        f"Durations below 90 min ({len(summary['durations_below_90'])}): "
        f"{', '.join(summary['durations_below_90']) or 'none'}",
        f"Child price rows: {summary['child_price_rows']}",
        f"Warnings: {summary['warnings_total']}",
        "",
        "Writes: 0 database, 0 activation, 0 deletion, 0 Chroma",
    ]
    if report["errors"]:
        lines.append("")
        lines.append("Rejected records:")
        for error in report["errors"]:
            lines.append(f"  - {error}")
    if report["global_warnings"]:
        lines.append("")
        lines.append("Global warnings:")
        for warning in report["global_warnings"]:
            lines.append(f"  - {warning}")
    return "\n".join(lines)


_UPSERT_SQL = """
INSERT INTO places (
    id, external_id, name, name_ar, description, description_ar, city, address,
    category, latitude, longitude, ticket_price, opening_hours, average_visit,
    documents, is_active, metadata, price_status, hours_status
) VALUES (
    gen_random_uuid(), :external_id, :name, :name_ar, :description, :description_ar,
    :city, :address, CAST(:category AS jsonb), :latitude, :longitude,
    CAST(:ticket_price AS jsonb), CAST(:opening_hours AS jsonb), :average_visit,
    CAST(:documents AS jsonb), false, CAST(:metadata AS jsonb),
    :price_status, :hours_status
)
-- The CLI is a bootstrap/initial-load tool. It never overwrites an existing
-- place: incremental changes, conflicts, and manually verified fields are
-- handled only by the reviewed /admin/ingestion approval flow.
ON CONFLICT (external_id) DO NOTHING;
"""


def _apply_places(result: NormalizationResult, *, batch_id: str) -> tuple[int, int]:
    if batch_id in {"", "dry-run"}:
        raise RuntimeError("Refusing apply: provide a non-default --batch-id.")
    try:
        target = resolve_staging_target()
    except StagingConfigError as exc:
        raise RuntimeError(f"Refusing apply: {exc}") from exc

    # Imported lazily so dry-run has no database dependency at all.
    from sqlalchemy import create_engine, text

    try:
        engine = create_engine(target.url)
    except Exception as exc:  # never echo a URL that may contain credentials
        raise RuntimeError(
            f"Could not create the staging engine for {target}: {type(exc).__name__}."
        ) from exc

    print(f"Staging target: {target}")
    inserted = 0
    with engine.begin() as connection:
        for place in result.places:
            outcome = connection.execute(
                text(_UPSERT_SQL),
                {
                    "external_id": place["external_id"],
                    "name": place["name"],
                    "name_ar": place["name_ar"],
                    "description": place["description"],
                    "description_ar": place["description_ar"],
                    "city": place["city"],
                    "address": place["address"],
                    "category": json.dumps(place["category"], ensure_ascii=False),
                    "latitude": place["latitude"],
                    "longitude": place["longitude"],
                    "ticket_price": json.dumps(place["ticket_price"], ensure_ascii=False),
                    "opening_hours": json.dumps(place["opening_hours"], ensure_ascii=False),
                    "average_visit": place["average_visit"],
                    "documents": json.dumps(place["documents"], ensure_ascii=False),
                    "metadata": json.dumps(place["place_metadata"], ensure_ascii=False),
                    "price_status": place["price_status"],
                    "hours_status": place["hours_status"],
                },
            )
            inserted += max(outcome.rowcount or 0, 0)
    return inserted, len(result.places) - inserted


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Normalize/import the RehlaAI places dataset.")
    parser.add_argument("--source", required=True, type=Path, help="Path to the immutable source JSON.")
    parser.add_argument("--batch-id", default="dry-run", help="Import batch id stored in metadata.")
    parser.add_argument("--report", type=Path, help="Optional path for the JSON dry-run report.")
    parser.add_argument("--apply", action="store_true", help="Write to the confirmed staging database.")
    parser.add_argument("--staging", action="store_true", help="Required with --apply.")
    args = parser.parse_args(argv)

    try:
        dataset, digest, _content = load_dataset(args.source)
        meta = dataset.get("_meta") if isinstance(dataset.get("_meta"), dict) else {}
        result = normalize_dataset(
            dataset,
            source_file=str(args.source),
            source_sha256=digest,
            batch_id=args.batch_id,
        )
    except (OSError, NormalizationError) as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 2

    report = build_report(
        result,
        source=args.source,
        source_sha256=digest,
        dataset_meta=meta,
        batch_id=args.batch_id,
    )
    if args.report:
        args.report.parent.mkdir(parents=True, exist_ok=True)
        args.report.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")

    print(format_summary(report))

    if result.errors:
        print("Refusing to continue while any record is rejected.", file=sys.stderr)
        return 2

    if args.apply:
        if not args.staging:
            print("ERROR: --apply requires --staging.", file=sys.stderr)
            return 2
        try:
            inserted, skipped = _apply_places(result, batch_id=args.batch_id)
        except RuntimeError as exc:
            # Staging validation errors are written to be safe to print.
            print(f"ERROR: apply failed: {exc}", file=sys.stderr)
            return 3
        except Exception as exc:
            # SQLAlchemy errors can embed connection metadata. Report only the
            # exception class so a password never reaches the terminal/log.
            print(
                f"ERROR: apply failed ({type(exc).__name__}); connection details "
                "were suppressed to avoid leaking credentials.",
                file=sys.stderr,
            )
            return 3
        print(
            f"Applied {inserted} new places to the confirmed staging database; "
            f"skipped {skipped} existing places without overwriting them."
        )
    else:
        print("Dry-run complete: no database or Chroma writes were performed.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
