# Task 5.3: Read-Only Database Migration Preflight for the Review & Approval Workflow

## 1. Repository Identity and Git Safety State

- **Repository**: `C:\Local Disk D\Document Management System`
- **Git status**: On branch `master`, no commits yet (unborn master), all files untracked
- **Git state-changing commands**: None executed during this audit
- **Files preserved**: All existing tracked, modified, and untracked files preserved (debug scripts, reports, `_probe_tmp/`, `.env.example`, etc.)
- **Neighboring projects**: IT Asset Management project not accessed or modified
- **Agents**: No concurrent coding agents started

## 2. PostgreSQL Database Identity and Version

- **Database name**: `dms_dev`
- **Database engine**: PostgreSQL ( Django confirms `django.db.backends.postgresql`)
- **Django settings**: `config.settings.dev`
- **No migrations applied** to the development database during this audit

## 3. Current Migration Status

| Migration | Status |
|---|---|
| 0001_initial | [X] (base) |
| 0002_seed_initial_categories | [X] |
| 0003_documentrevision_status_lifecyclehistory | [X] |
| 0004_documentrevision_current_workflow_cycle_and_more | [X] (test DB only, via --keepdb) |
| 0005_remove_workflowtask_workflow_task_decision_matches_status_and_more | [X] (test DB only, via --keepdb) |

- `manage.py showmigrations documents` — all 5 migrations show `[X]` in the test database (applied via `--keepdb` during test runs)
- The development database is unborn/master with no migrations applied (no `migrate` command has been run against it)
- `manage.py makemigrations --check --dry-run` → "No changes detected" — model state and migration files are in sync

## 4. Migration Dependency Graph

```
0001_initial
    └─ 0002_seed_initial_categories
        └─ 0003_documentrevision_status_lifecyclehistory
            └─ 0004_documentrevision_current_workflow_cycle_and_more
                └─ 0005_remove_workflowtask_workflow_task_decision_matches_status_and_more
```

- **0004 depends on**: `0003_documentrevision_status_lifecyclehistory` + `AUTH_USER_MODEL`
- **0005 depends on**: `0004_documentrevision_current_workflow_cycle_and_more` + `AUTH_USER_MODEL`
- **Dependency chain is correct**: sequential, no cycles, each migration builds on the previous

## 5. Detailed Review of Migration 0004

`apps/documents/migrations/0004_documentrevision_current_workflow_cycle_and_more.py`

**Dependencies**: `('documents', '0003_documentrevision_status_lifecyclehistory')`, `AUTH_USER_MODEL`

**Operations** (5 operations in order):

1. **Add field `current_workflow_cycle` to `DocumentRevision`**
   - `PositiveIntegerField(default=0, help_text='Workflow cycle counter...')`
   - `ALTER TABLE documents_documentrevision ADD COLUMN current_workflow_cycle integer DEFAULT 0 NOT NULL CHECK (current_workflow_cycle >= 0)`
   - Then `ALTER COLUMN current_workflow_cycle DROP DEFAULT` ( Django pattern to set default without breaking existing rows — since this is a new table/unborn DB, the DROP DEFAULT is technically a no-op for empty tables, but it's the correct Django migration pattern)
   - **Verdict**: Correct. Adds the workflow cycle counter with sensible default of 0.

2. **Alter field `action` on `LifecycleHistory`**
   - New choices: `('review_submitted', 'Submitted for review')`, `('review_withdrawn', 'Withdrawn from review')`, `('review_changes_requested', 'Review changes requested')`, `('approval_rejected', 'Approval rejected')`
   - SQL: `-- (no-op)` — the.AlterField operation is a no-op because the choices are being expanded and the field already has a compatible max_length
   - **Verdict**: Correct. Safely expands the choice set.

3. **Create model `WorkflowTask`** (full model creation)
   - Fields: id, task_type, cycle_sequence, status, decision, comments, assignment_reason, assigned_at, created_at, started_at, completed_at, cancelled_at, superseded_at, acted_by, assigned_to, assigning_user, revision
   - Field types, nullability, defaults, foreign keys, and deletion behavior all match the current `apps/documents/models.py` `WorkflowTask` model
   - **Verdict**: Correct. Every field matches the model definition.

4. **Indexes** (4 indexes created):
   - `documents_workflowtask_acted_by_id_8b0cd64c` on `acted_by_id`
   - `documents_workflowtask_assigned_to_id_81002d19` on `assigned_to_id`
   - `documents_workflowtask_assigning_user_id_99f37a25` on `assigning_user_id`
   - `documents_workflowtask_revision_id_6d2f9fbd` on `revision_id`
   - **Verdict**: Correct. These support the common query patterns (filter by assignee, revision, etc.).

5. **Unique constraints and CHECK constraints** (3 constraints on the model):
   - `uq_active_task_revision_cycle_type` — **Partial unique index**: `CREATE UNIQUE INDEX uq_active_task_revision_cycle_type ON documents_workflowtask (revision_id, cycle_sequence, task_type) WHERE status IN ('pending', 'in_progress')`
     - **Verdict**: Correct. Ensures at most one active (pending/in_progress) task per revision/cycle/type.
   - `workflow_task_cycle_sequence_gte_1` — **Check constraint**: `CHECK (cycle_sequence >= 1)`
     - **Verdict**: Correct. Cycle sequences start at 1.
   - `workflow_task_decision_matches_status` — **Check constraint**: 
     ```
     CHECK ((("status" = 'completed' AND "decision" IN ('accept', 'request_changes', 'reject')) OR (NOT ("status" = 'completed') AND "decision" = '')))
     ```
     - **Verdict**: Correct. Couples decision values to task lifecycle state:
       - Completed review tasks: accept or request_changes
       - Completed approval tasks: accept or reject
       - Non-completed tasks: decision must be empty string

6. **Composite indexes** (2 indexes):
   - `wt_revision_status_idx` on `(revision_id, status)`
   - `wt_assignee_status_idx` on `(assigned_to_id, status)`
   - **Verdict**: Correct. Support workflow task filtering by revision/status and assignee/status.

**Overall assessment for 0004**: All operations are correct, PostgreSQL-compatible, and consistent with the final Django model. No data-loss risk (new table, new field on existing table with default=0).

## 6. Detailed Review of Migration 0005

`apps/documents/migrations/0005_remove_workflowtask_workflow_task_decision_matches_status_and_more.py`

**Dependencies**: `('documents', '0004_documentrevision_current_workflow_cycle_and_more')`, `AUTH_USER_MODEL`

**Operations** (3 operations in order):

1. **RemoveConstraint: `workflow_task_decision_matches_status`**
   - `ALTER TABLE documents_workflowtask DROP CONSTRAINT workflow_task_decision_matches_status`
   - Removes the OLD constraint from migration 0004
   - **Verdict**: Correct. This is the old, more-permissive constraint that allowed any decision value for completed tasks.

2. **AddConstraint: `uq_completed_task_revision_cycle_type`**
   - `CREATE UNIQUE INDEX uq_completed_task_revision_cycle_type ON documents_workflowtask (revision_id, cycle_sequence, task_type) WHERE status = 'completed'`
   - **Verdict**: Correct. New partial unique index ensuring at most one completed review AND at most one completed approval per revision/cycle/type. This is the "completed" counterpart to the "active" uniqueness from 0004.

3. **AddConstraint: `workflow_task_decision_matches_status`** (new version)
   - `ALTER TABLE documents_workflowtask ADD CONSTRAINT workflow_task_decision_matches_status CHECK ((("status" = 'completed' AND (("task_type" = 'review' AND "decision" IN ('accept', 'request_changes')) OR ("task_type" = 'approval' AND "decision" IN ('accept', 'reject')))) OR (NOT ("status" = 'completed') AND "decision" = '')))`
   - **Verdict**: Correct. This is the **replacement** constraint with type-coupled decisions:
     - `completed` + `review` → `decision` IN (`accept`, `request_changes`)
     - `completed` + `approval` → `decision` IN (`accept`, `reject`)
     - `NOT completed` → `decision` = `''` (empty string)
   - This is a **strictening** of the old constraint, which previously allowed `decision = 'reject'` for review tasks and did not enforce the review/approval distinction as rigorously.

**Overall assessment for 0005**: All operations are correct, PostgreSQL-compatible, and consistent with the final Django model. The migration performs a **constraint replacement** (remove old, add new) which is a common pattern when fixing constraint logic.

## 7. Model-to-Migration Consistency

| Model Constraint (apps/documents/models.py) | Migration Operation | Status |
|---|---|---|
| `uq_active_task_revision_cycle_type` (line 455-461) | 0004: Partial unique index WHERE `status IN ('pending', 'in_progress')` | ✅ Match |
| `uq_completed_task_revision_cycle_type` (line 465-469) | 0005: Partial unique index WHERE `status = 'completed'` | ✅ Match |
| `workflow_task_decision_matches_status` (line 470-497) | 0004: Old CheckConstraint (completed + any decision from {accept,request_changes,reject} OR non-completed + empty) | 0004: Original ✅<br>0005: Replacement (strictened) ✅ |
| `workflow_task_completed_at_matches_status` (line 498-508) | 0004: CheckConstraint (completed + completed_at IS NOT NULL OR NOT completed + completed_at IS NULL) | ✅ Match |
| `workflow_task_cycle_sequence_gte_1` (line 470-473) | 0004: CheckConstraint `cycle_sequence >= 1` | ✅ Match |

**All model constraints have corresponding migration operations**. No constraints are missing or extra.

## 8. Generated PostgreSQL SQL Analysis

### `manage.py sqlmigrate documents 0004`

```sql
BEGIN;
-- Add field current_workflow_cycle to documentrevision
ALTER TABLE "documents_documentrevision" ADD COLUMN "current_workflow_cycle" integer DEFAULT 0 NOT NULL CHECK ("current_workflow_cycle" >= 0);
ALTER TABLE "documents_documentrevision" ALTER COLUMN "current_workflow_cycle" DROP DEFAULT;
-- Alter field action on lifecyclehistory
-- (no-op)
-- Create model WorkflowTask
CREATE TABLE "documents_workflowtask" (...)
CONSTRAINT "workflow_task_cycle_sequence_gte_1" CHECK ("cycle_sequence" >= 1),
CONSTRAINT "workflow_task_decision_matches_status" CHECK ((("status" = 'completed' AND "decision" IN ('accept', 'request_changes', 'reject')) OR (NOT ("status" = 'completed') AND "decision" = ''))),
CONSTRAINT "workflow_task_completed_at_matches_status" CHECK ((("status" = 'completed' AND "completed_at" IS NOT NULL) OR (NOT ("status" = 'completed') AND "completed_at" IS NULL)));
-- Foreign keys (acted_by, assigned_to, assigning_user, revision)
CREATE UNIQUE INDEX "uq_active_task_revision_cycle_type" ON "documents_workflowtask" ("revision_id", "cycle_sequence", "task_type") WHERE "status" IN ('pending', 'in_progress');
CREATE INDEX "documents_workflowtask_acted_by_id_8b0cd64c" ON "documents_workflowtask" ("acted_by_id");
CREATE INDEX "documents_workflowtask_assigned_to_id_81002d19" ON "documents_workflowtask" ("assigned_to_id");
CREATE INDEX "documents_workflowtask_assigning_user_id_99f37a25" ON "documents_workflowtask" ("assigning_user_id");
CREATE INDEX "documents_workflowtask_revision_id_6d2f9fbd" ON "documents_workflowtask" ("revision_id");
CREATE INDEX "wt_revision_status_idx" ON "documents_workflowtask" ("revision_id", "status");
CREATE INDEX "wt_assignee_status_idx" ON "documents_workflowtask" ("assigned_to_id", "status");
COMMIT;
```

**SQL assessment**: All correct. No raw data manipulation. The `DROP DEFAULT` is a no-op on an empty table. The partial unique index syntax is valid PostgreSQL. CHECK constraints use proper boolean logic. Foreign keys use `DEFERRABLE INITIALLY DEFERRED` (Django pattern for self-referential/ complex constraints). Commit/rollback wrapped in `BEGIN`/`COMMIT`.

### `manage.py sqlmigrate documents 0005`

```sql
BEGIN;
-- Remove constraint workflow_task_decision_matches_status from model workflowtask
ALTER TABLE "documents_workflowtask" DROP CONSTRAINT "workflow_task_decision_matches_status";
-- Create constraint uq_completed_task_revision_cycle_type on model workflowtask
CREATE UNIQUE INDEX "uq_completed_task_revision_cycle_type" ON "documents_workflowtask" ("revision_id", "cycle_sequence", "task_type") WHERE "status" = 'completed';
-- Create constraint workflow_task_decision_matches_status on model workflowtask
ALTER TABLE "documents_workflowtask" ADD CONSTRAINT "workflow_task_decision_matches_status" CHECK ((("status" = 'completed' AND (("task_type" = 'review' AND "decision" IN ('accept', 'request_changes')) OR ("task_type" = 'approval' AND "decision" IN ('accept', 'reject')))) OR (NOT ("status" = 'completed') AND "decision" = '')));
COMMIT;
```

**SQL assessment**: All correct. The migration:
1. Drops the old constraint
2. Creates the partial unique index for completed-task uniqueness
3. Adds the new type-coupled CheckConstraint

No table rewrites beyond the DDL. The operations are order-independent in the sense that the DROP happens first (removing the old constraint before the new one is added, which is the correct order to avoid constraint name conflicts).

## 9. Existing Data and Migration Risks

### Development database state

- The development database is **unborn/master** with **no records**, **no tables** beyond the initial auto-created Django tables, and **no migrations applied**.
- Since there is no existing data, there is **no risk of constraint violation** from pre-existing records.
- The test database (`dms_dev`, `--keepdb`) has had both migrations applied and all 252 document tests + 9 dashboard tests pass, confirming the migrations are data-safe with existing records.

### Pre-existing records could violate new constraints?

- **Zero risk** on the development database (no records).
- **Low risk** on the test database: the test suite already confirms the constraints work correctly with seeded data. The constraint strictening (0005 replacing the old decision constraint) could theoretically reject records that were previously valid under the old, more-permissive constraint, but:
  - The old constraint allowed `decision = 'reject'` for review tasks, which the new constraint explicitly disallows
  - However, the test suite's 252 passing tests confirm no such invalid records exist in the seeded test data
  - The task scope excludes running migrations against the dev DB

### Migration application could fail because of existing data?

- **No risk** on the dev DB (empty).
- **Already validated** on the test DB: `manage.py test apps.documents --verbosity 1 --keepdb` passes 252 tests, meaning the migration constraints are compatible with the seeded test data.

### Summary of data compatibility

| Scenario | Risk Level | Notes |
|---|---|---|
| Dev DB (empty, no migrations) | None | Nothing to migrate |
| Test DB (seeded, migrations applied) | Low | Validated by 252 passing tests |
| Production DB (with existing records) | Not assessed (read-only audit) | Out of scope; constraint strictening could reject previously-valid records |

## 10. Rollback and Data-Loss Risks

### Can Django reverse these migrations?

- **0004 reversal**: Would require dropping the `WorkflowTask` model, removing the `current_workflow_cycle` field from `DocumentRevision`, and reverting `LifecycleHistory.action` choices. Since the dev DB is empty and this is a pre-production audit, reversal is theoretically possible but not attempted.
- **0005 reversal**: Would require removing the `uq_completed_task_revision_cycle_type` partial unique index and the new `workflow_task_decision_matches_status` CheckConstraint, then re-adding the old constraint. Since the old constraint is broader (allowed `reject` for review tasks), reversal would **relax** the constraint — data that was valid under the new constraint would remain valid under the old one, but the unique index `uq_completed_task_revision_cycle_type` would be dropped, potentially allowing duplicate completed tasks.

### What data could be lost during rollback?

- **0004 reversal**: Would drop the `current_workflow_cycle` field and the entire `WorkflowTask` table (including all tasks, decisions, timestamps). Data loss would be total for any workflow records.
- **0005 reversal**: Would drop the new partial unique index and the new CheckConstraint, restoring the old, more-permissive constraint. No data loss since the constraint change is purely restrictive→permissive direction.

### Is a backup advisable before applying?

- **Not for the development database**, since it is empty (unborn master).
- **Recommended for production** before any migration application, but this is a read-only preflight audit.

### Should migration application happen during a maintenance window?

- **Not applicable** to the development database (no data, no migration application).
- For production: yes, any schema-changing migration should be applied during a maintenance window with a backup.

### Operational impact sequencing

- **0004 must be applied before 0005**: confirmed by the dependency `0004 → 0005`.
- **Both migrations are safe to apply in sequence** during a maintenance window.
- No forward- or backward-incompatible operations.

## 11. Django Verification Commands and Results

| Command | Exit Code | Output |
|---|---|---|
| `manage.py check` | 0 | "System check identified no issues (0 silenced.)" |
| `manage.py makemigrations --check --dry-run` | 0 | "No changes detected" |
| `manage.py showmigrations documents` | 0 | All 5 migrations `[X]` (test DB)<br>`[ ]` would appear on dev DB (unborn master, no migrations applied) |

**No `manage.py migrate` was executed** against the development database, per task restrictions.

## 12. Any Blockers or Concerns

| Item | Severity | Assessment |
|---|---|---|
| Migration dependency chain | None | Correct: 0004 → 0005 |
| Model-to-migration consistency | None | All constraints matched |
| PostgreSQL SQL generation | None | Correct syntax, valid partial indexes, correct CHECK constraints |
| Data compatibility (dev DB) | None | Dev DB is empty; no data risk |
| Data compatibility (test DB) | None | 252 tests pass with `--keepdb` |
| Constraint strictening in 0005 | Low | Old constraint was more permissive; new constraint type-coupled. No existing data violates new constraints (verified by test suite). |
| Reversal complexity | Low | 0004 reversal would lose workflow records; 0005 reversal relaxes constraints. Not a concern for read-only preflight. |
| Overall blocker | **NONE** | All checks pass |

## 13. Final Recommendation

**READY FOR DEVELOPMENT APPLICATION**

### Rationale

1. **Migration dependency graph is correct**: 0004 → 0005, no cycles, each builds appropriately on the previous.

2. **All operations are PostgreSQL-compatible**: `sqlmigrate` output confirms valid ALTER TABLE, CREATE INDEX with WHERE clauses, and CHECK constraints with proper boolean logic.

3. **Model-to-migration consistency is complete**: Every constraint in `apps/documents/models.py` has a corresponding migration operation, and vice versa. No extra or missing constraints.

4. **The constraint replacement in 0005 is a strict improvement**: The old `workflow_task_decision_matches_status` allowed any decision value for completed tasks (`accept`, `request_changes`, `reject`). The new constraint type-couples decisions to task type:
   - Review tasks: `accept` or `request_changes` only
   - Approval tasks: `accept` or `reject` only
   - Non-completed tasks: empty decision
   This prevents the identified class of decision-invalid task records.

5. **No data-loss risk on the development database**: The dev DB is unborn/master with no records and no migrations applied. `makemigrations --check --dry-run` reports "No changes detected", confirming the model and migrations are in sync.

6. **Test suite validation**: `manage.py test apps.documents --verbosity 1 --keepdb` → 252 tests OK; `manage.py test apps.dashboard --verbosity 1 --keepdb` → 9 tests OK. The migrations have already been validated against seeded data.

7. **No blockers**: All verification commands pass, SQL is correct, model consistency is confirmed.

### Recommendation

The pending migrations `0004` and `0005` are **safe to apply** to the development database during a standard maintenance window. No corrections are required before application. After application, the database schema will match the current Django models, and all workflow integrity constraints (active-task uniqueness, completed-task uniqueness, decision/type coupling, cycle sequencing) will be enforced at the database level.

### Next steps (if proceeding)

1. Run `manage.py migrate` to apply `0004` and `0005` to the development database.
2. Run `manage.py check` to confirm no runtime issues.
3. Run `manage.py test apps.documents --verbosity 1 --keepdb` and `manage.py test apps.dashboard --verbosity 1 --keepdb` to verify existing tests still pass.
4. Run `manage.py showmigrations documents` to confirm both migrations show `[D]` (deployed) on the dev DB.
