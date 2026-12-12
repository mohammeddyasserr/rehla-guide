# PostgreSQL migration plan (002 then 003)

This project has no migration runner. `002_places_normalization.sql` and
`003_continuous_ingestion.sql` are **manual, review-gated** migrations. They
must be applied only to an independently verified, physically isolated staging
database. Nothing in this document authorizes a production run.

## Scope and ordering

Apply in this order:

1. `000_preflight_checks.sql` — read-only inspection.
2. `002_places_normalization.sql` — additive places columns, backfill of
   `external_id`, indexes, and `NOT VALID` check constraints.
3. `003_continuous_ingestion.sql` — additive ingestion history tables.

`003` does not depend on `002` structurally, but the review order matters
because ingestion writes normalized places that rely on `002` columns.

## Hard preconditions

- `REHLA_STAGING_DATABASE_URL` is set to the intended staging database.
- `REHLA_STAGING_CONFIRMED=1` is set only after isolation review.
- `REHLA_STAGING_EXPECTED_HOST` and `REHLA_STAGING_EXPECTED_DATABASE` pin the
  intended target (recommended).
- The staging target is not the same host/port/database as `DATABASE_URL`.
- A reviewed backup exists (see below).
- Explicit human approval for the migration has been recorded.
- No production credentials or production Chroma collection are in use.

The importer enforces the URL checks in `importers/staging.py`. The SQL files
themselves do not know which server psql is connected to, so the operator must
also verify the target identity printed by the preflight.

## 1. Identify the target and back up

Run from a shell that has the staging URL in an environment variable. Do not
paste secrets into logs or committed files.

```powershell
psql $env:REHLA_STAGING_DATABASE_URL -v ON_ERROR_STOP=1 `
     -f backend/migrations/000_preflight_checks.sql

pg_dump --format=custom `
        --file="rehla_staging_before_002_003.dump" `
        $env:REHLA_STAGING_DATABASE_URL
```

Record the preflight output. Stop if:

- `current_database()`, `server_addr`, or `server_port` do not match the
  intended staging target;
- `places` has duplicate non-null `external_id` values;
- `places.category` is not a JSON/JSONB type that `002` can convert;
- coordinates are outside valid ranges;
- the database already contains unexpected migration state.

## 2. Apply 002

```powershell
psql $env:REHLA_STAGING_DATABASE_URL -v ON_ERROR_STOP=1 `
     -f backend/migrations/002_places_normalization.sql
```

What it does:

- adds `external_id`, `name_ar`, `description_ar`, `metadata`,
  `price_status`, and `hours_status`;
- backfills legacy `external_id` values as `legacy:<uuid>`;
- creates a unique index on `external_id` and lookup indexes;
- converts string categories to `{main, subcategories}`;
- adds check constraints as `NOT VALID` so pre-existing bad rows do not block
  the migration.

What can still fail:

- duplicate non-null `external_id` values (unique index creation);
- a `category` column that is not JSON/JSONB;
- a `places` table whose `id` is not a UUID (the `legacy:` backfill uses
  `id::text`, which is safe for most types, but verify the output);
- an existing unique constraint with a different name can leave a redundant
  index; this is harmless but should be reviewed.

## 3. Validate 002 before 003

```sql
SELECT count(*) FILTER (WHERE external_id IS NULL) AS missing_external_id
FROM places;

SELECT external_id, count(*)
FROM places
WHERE external_id IS NOT NULL
GROUP BY external_id
HAVING count(*) > 1;

SELECT conname, convalidated
FROM pg_constraint
WHERE conrelid = 'places'::regclass
ORDER BY conname;
```

The `NOT VALID` constraints may be validated only after reviewing legacy data:

```sql
ALTER TABLE places VALIDATE CONSTRAINT ck_places_price_status;
ALTER TABLE places VALIDATE CONSTRAINT ck_places_hours_status;
ALTER TABLE places VALIDATE CONSTRAINT ck_places_coordinates;
ALTER TABLE places VALIDATE CONSTRAINT ck_places_average_visit;
ALTER TABLE places VALIDATE CONSTRAINT ck_places_external_id_length;
```

Do not validate blindly; validation fails if any legacy row violates the
constraint.

## 4. Apply 003

```powershell
psql $env:REHLA_STAGING_DATABASE_URL -v ON_ERROR_STOP=1 `
     -f backend/migrations/003_continuous_ingestion.sql
```

What it does:

- creates `ingestion_batches` and `ingestion_items`;
- adds uniqueness on `batch_key` and `(batch_id, external_id)`;
- adds status/action check constraints and history indexes;
- does not touch `places` and does not import or approve anything.

Idempotency limits:

- `CREATE TABLE IF NOT EXISTS` and `CREATE INDEX IF NOT EXISTS` make a repeat
  run safe **if the first run completed**.
- If an earlier partial run created a table without its constraints, re-running
  the file will not add the missing constraints. Inspect the table definitions
  before retrying a failed migration.

## 5. Post-migration checks

```sql
SELECT count(*) FROM ingestion_batches;
SELECT count(*) FROM ingestion_items;

SELECT column_name, data_type, is_nullable
FROM information_schema.columns
WHERE table_schema = 'public' AND table_name = 'ingestion_batches'
ORDER BY ordinal_position;
```

Then run the local regression suite and a staging-only dry run:

```powershell
python -m importers.run --source <dataset.json> --report <report.json>
```

The dry run must report `0` database/Chroma writes. Do not approve or apply an
import until the staging API and Chroma target are separately verified.

## Rollback limitations

There is no automatic down migration.

- `003`: `DROP TABLE IF EXISTS ingestion_items; DROP TABLE IF EXISTS
  ingestion_batches;` removes review history. Export the tables first.
- `002`: columns are additive. Leaving them in place is safe. Dropping
  `metadata`, status columns, or `external_id` after imports loses provenance
  and the natural key. Export the data first.
- Constraint/index changes can be dropped individually, but this does not undo
  data backfills.
- The only complete rollback is restoring the pre-migration `pg_dump` backup.
  A restore discards any writes made after the backup.

## Explicitly out of scope

- Running `002` or `003` against production.
- Running the CLI apply mode without a verified staging target.
- Writing to a production Chroma collection.
- Treating a successful SQLite test as proof of PostgreSQL compatibility.
