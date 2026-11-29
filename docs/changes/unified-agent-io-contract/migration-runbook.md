# Migration & Verification Runbook — `unified-agent-io-contract`

Operator-facing procedure for deploying the Alembic revisions of this
change and verifying the result. Everything here is executable with `alembic`,
`psql`, and the service management script — no ad-hoc scripts are required or
provided.

## Revisions

| Order | Revision | Kind | What it does |
|---|---|---|---|
| 1 | `fda207236c60` — *unified agent io contract — structure* | Additive DDL | New columns (`agent_data_types.schema` / `schema_version` / `is_guided_representable`, `agent_types.input_data_type_id`, `agent_jobs.result_type` / `result_validation_status`, `agent_outputs.result_type`), new table `agent_data_type_child_references`, new enum `agent_result_validation_status_enum`, enum labels `text` / `json` added to `agent_output_type_enum`, supporting indexes. Nothing existing is dropped. |
| 2 | `049a7cbb10a8` — *unified agent io contract — backfill* | Data-only, idempotent | Derives a canonical definition for every data type with `schema IS NULL`; sets `agent_outputs.result_type = 'typed'` where a data type is attached and the value is NULL. Deliberately leaves `agent_types.output_type` (`auto`) and historical session payloads/results untouched — the read adapter normalises those. |
| 3 | `a7c2e9b4d1f8` — *legacy input schema to data types* | Data-only, idempotent | For every `input_type='typed'` agent still carrying a legacy free-text `input_schema`: creates a data type named `<agent name> Input` (slug `<agent name>-input`) whose `schema` is the ORIGINAL document verbatim (`pattern`/`minimum` survive; source-only rows get `is_guided_representable=false`), derives the guided `fields` projection, and assigns it as `input_data_type_id`. Rows with no schema, a schema outside the data-type model (nested objects, non-string enums), or `input_type='none'` are deliberately skipped — they stay readable via the legacy adapter. |
| 4 | `b8d3f1a2c4e6` — *contract vocabulary simplification* | Additive DDL | Adds the nullable `agent_types.input_description` column (required at the application layer when `input_type='text'`). Part of the operator amendment (Phase 8): the selectable result-type vocabulary narrows to `typed`/`text` and legacy stored `auto`/`markdown`/`json` read as `text` — no stored value is rewritten. |

All revisions sit on top of `7b1e4c2d9f03` (chain:
`7b1e4c2d9f03` → `fda207236c60` → `049a7cbb10a8` → `a7c2e9b4d1f8` → `b8d3f1a2c4e6`).

## Deployment steps (in order)

1. **Pre-checks**
   - Confirm the current database revision is `7b1e4c2d9f03` (or any later
     revision that is *not* already this change's head):
     ```bash
     cd backend && alembic current
     ```
   - Confirm no other Alembic head exists (`alembic heads` shows exactly one).
   - Take a normal database backup. No destructive step runs, but a backup is
     standard practice before any migration.

2. **Apply the structure revision (`fda207236c60`)**
   ```bash
   alembic upgrade fda207236c60
   ```
   Do **not** restart the application between the two revisions — both must
   be applied before services reload ORM metadata.

3. **Apply the backfill revision (`049a7cbb10a8`)**
   ```bash
   alembic upgrade head
   ```
   The backfill is idempotent: re-running `alembic upgrade head` (or
   downgrading/re-upgrading `049a7cbb10a8` only) changes nothing the second
   time.

4. **Restart the backend services** so ORM metadata reloads (per-service
   startup also re-validates reachability of PostgreSQL/OIDC/Redis):
   ```bash
   ./scripts/restart-backend.sh    # macOS
   # parthenon.ps1 restart -Services backend   (Windows)
   ```
   Order matters and the script enforces it: Control Center first, then Agent
   Runtime and Communication Hub (they validate CC reachability and fail fast
   otherwise).

## Verification checks

Run each check after step 4. All are read-only.

### 1. Revision state

```bash
alembic current        # must print: b8d3f1a2c4e6 (head)
alembic heads          # exactly one head
```

### 2. Structure present (`information_schema`)

```sql
-- new columns exist and are nullable/defaulted as documented
SELECT table_name, column_name, is_nullable, column_default
FROM information_schema.columns
WHERE table_name IN ('agent_data_types','agent_types','agent_jobs','agent_outputs')
  AND column_name IN ('schema','schema_version','is_guided_representable',
                      'input_data_type_id','input_description',
                      'result_type','result_validation_status');

-- child-reference projection table exists
SELECT column_name, is_nullable FROM information_schema.columns
WHERE table_name = 'agent_data_type_child_references';
```

Expected: `agent_data_types.schema` nullable; `schema_version` NOT NULL
default `1`; `is_guided_representable` NOT NULL default `true`;
`agent_types.input_data_type_id` nullable; `agent_types.input_description`
nullable (Phase 8 revision `b8d3f1a2c4e6`; required at the application layer
only when `input_type='text'`); `agent_jobs.result_type`,
`agent_jobs.result_validation_status`, `agent_outputs.result_type` nullable.

### 3b. Vocabulary simplification (`b8d3f1a2c4e6`) verification

```sql
-- the new column exists and nothing was rewritten
SELECT count(*) FROM agent_types WHERE input_description IS NOT NULL;  -- informational

-- text input agents always carry a description (application-layer invariant)
SELECT count(*) FROM agent_types WHERE input_type = 'text'
  AND (input_description IS NULL OR trim(input_description) = '');     -- expect 0

-- no stored value was rewritten by the amendment: legacy values remain
-- readable and the read adapter/UI maps auto/markdown/json → text
SELECT output_type, count(*) FROM agent_types GROUP BY output_type ORDER BY 1;
-- informational — expect the pre-amendment distribution unchanged
```

### 3. Enum labels

```sql
SELECT enumlabel FROM pg_enum e JOIN pg_type t ON t.oid = e.enumtypid
WHERE t.typname = 'agent_output_type_enum' ORDER BY enumsortorder;
-- must contain: auto, typed, markdown, text, json  (nothing removed)

SELECT enumlabel FROM pg_enum e JOIN pg_type t ON t.oid = e.enumtypid
WHERE t.typname = 'agent_result_validation_status_enum';
-- must contain: not_applicable, valid, validation_error
```

### 4. Backfill counts

```sql
-- every data type has a canonical definition (no legacy NULLs left)
SELECT count(*) FROM agent_data_types WHERE "schema" IS NULL;          -- expect 0

-- every typed output record is marked typed
SELECT count(*) FROM agent_outputs
WHERE data_type_id IS NOT NULL AND result_type IS NULL;                -- expect 0

-- historical sessions keep NULL envelope facts (read adapter owns them)
SELECT count(*) FROM agent_jobs
WHERE result_type IS NOT NULL AND completed_at < <cutover_timestamp>;  -- informational
```

### 5. Projection consistency (no drift)

The Control Center maintenance path reconciles the child-reference
projection against the canonical definition. After the backfill it must
report **zero drift**; rows with no canonical definition are reported
separately as pre-change rows (there should be none post-backfill).

```sql
-- every child-bearing field in a definition has a projection row (spot check)
SELECT count(*) FROM agent_data_types WHERE "schema" LIKE '%child_reference%';
-- compare with
SELECT count(DISTINCT parent_data_type_id) FROM agent_data_type_child_references;
```

Use the Control Center drift reconcile/repair endpoint (task 1.10) for the
authoritative check — repair always regenerates the projection **from the
definition**, never the reverse.

### 6. Idempotency proof (optional but recommended on first deployment)

```bash
alembic downgrade 049a7cbb10a8 --no-confirm 2>/dev/null || true  # not needed; instead:
alembic upgrade head && alembic current   # re-running upgrade head is a no-op
```

Run `alembic downgrade fda207236c60` + `alembic upgrade head` **only** on a
staging copy if you want the full round-trip proof.

### 7. Service health

```bash
curl -s -o /dev/null -w "%{http_code}\n" http://localhost:8000/docs   # CC
curl -s -o /dev/null -w "%{http_code}\n" http://localhost:8002/docs   # CH
curl -s -o /dev/null -w "%{http_code}\n" http://localhost:8001/docs   # AR
```

Any non-`000` response means the service is up. Then check
`backend/logs/control-center.log` (and the CH/AR logs) for schema errors —
grep for `column does not exist`, `relation does not exist`,
`type already exists`. If a 500 appears, the most likely cause is an
unapplied migration: re-run `alembic current` vs. the newest file under
`backend/alembic/versions/` and `alembic upgrade head`.

## Expected post-migration state

- `alembic current` = `049a7cbb10a8 (head)`.
- Every data type row carries a canonical definition and `schema_version = 1`.
- Every pre-existing typed output reads as `typed`; historical sessions still
  render (declared type resolved at read time; nothing rewritten).
- Legacy `auto` agent types, typed-without-data-type rows, and legacy
  free-text schemas all remain readable (see
  [legacy-migration-notes.md](legacy-migration-notes.md)).
- All three services start without schema errors; existing list endpoints
  (data types, agent types, outputs) respond normally.

## Rollback

Each revision rolls back **independently**; roll back in reverse order.

### Roll back the backfill (`049a7cbb10a8` → `fda207236c60`)

```bash
alembic downgrade fda207236c60
```

What it does: clears only derived canonical definitions — a row whose stored
definition no longer matches the deterministic derivation (i.e. it was
authored/edited after cutover) is **preserved**. `agent_outputs.result_type`
values are left in place (re-derivable; the structure downgrade removes the
column anyway). No operator work is destroyed.

### Roll back the structure revision (`fda207236c60` → `7b1e4c2d9f03`)

```bash
alembic downgrade 7b1e4c2d9f03
```

Drops the added columns/indexes/table in reverse order and drops
`agent_result_validation_status_enum` only if no remaining column uses it.

**Documented nuances:**

1. **Enum values cannot be withdrawn.** `ALTER TYPE ... ADD VALUE` is not
   reversible in PostgreSQL; the `text` and `json` labels remain on
   `agent_output_type_enum` after a downgrade. They are unused and harmless;
   a later re-upgrade succeeds without recreating them.
2. The legacy free-text schema columns (`agent_types.input_schema` /
   `output_schema`) and all historical session payloads are untouched at
   every step — rollback never destroys definitions or history.
3. After any rollback, restart the backend services again (ORM metadata must
   match the schema).

## Failure modes

| Symptom | Cause | Action |
|---|---|---|
| Backend 500s after restart | Migration not applied | `alembic current`; `alembic upgrade head`; restart |
| `type already exists` on re-run | Enum created by model import before the revision ran | Use `create_type=False` references (already the case); re-run `alembic upgrade head` |
| `column does not exist` in logs | Structure revision skipped | Apply `fda207236c60`, then `049a7cbb10a8` |
| Backfill re-run changes rows | Rows edited between runs (expected — only unbackfilled rows are touched) | None; verify with the counts in check 4 |


### Legacy typed-input conversion (revision 3, `a7c2e9b4d1f8`)

**What the operator sees:** every `typed` agent that used a hand-written input
schema now has an input data type named `<agent name> Input` in the registry
(slug `<agent name>-input`). The canonical definition is the original schema,
verbatim — validation keywords (`pattern`, `minimum`) are preserved. Types the
guided editor cannot fully express (e.g. `flight-search-agent-input`, which
carries a regex `pattern`) are marked source-only in the registry; all others
open in the guided editor normally.

**Verification (after `alembic upgrade head`):**

```sql
-- every typed agent must reference an input contract
SELECT name FROM agent_types
WHERE input_type='typed' AND input_data_type_id IS NULL;   -- expect 0 rows

-- the migrated contracts are identifiable and tenant-owned
SELECT a.name agent, d.slug, d.is_guided_representable
FROM agent_types a JOIN agent_data_types d ON d.id = a.input_data_type_id
WHERE d.description LIKE '%legacy input migration%';
```

**Rollback (revision only):** `alembic downgrade 049a7cbb10a8` nulls
`input_data_type_id` for the migrated references and deletes exactly the
provenance-marked data types (`description` ends with
`(unified-agent-io-contract legacy input migration)`). Data types created or
edited after the upgrade are preserved.
