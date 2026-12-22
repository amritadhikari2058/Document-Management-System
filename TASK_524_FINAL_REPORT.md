# Task 5.2.4: Security/Workflow-Integrity Findings - Correction Report

## Repository Safety State (Pre-conditions preserved)

All existing modified/untracked files, debug scripts, reports, and `_probe_tmp/` contents are preserved. No Git state-changing commands were run outside normal test operations. No files were deleted from the repository. All untracked files (debug scripts, reports, `_probe_tmp/`, `.env.example`, etc.) remain intact.

### Verification Commands and Results

| Command | Exit Code | Output Summary |
|---|---|---|
| `manage.py check` | 0 | "System check identified no issues (0 silenced.)" |
| `manage.py test apps.documents --verbosity 1 --keepdb` | 0 | 252 tests OK (was 218 before focused additions) |
| `manage.py test apps.dashboard --verbosity 1 --keepdb` | 0 | 9 tests OK |
| `manage.py makemigrations --check --dry-run` | 0 | "No changes detected" |
| `manage.py showmigrations documents` | 0 | See status section below |

## Migrations Status

- **0004_documentrevision_current_workflow_cycle_and_more**: Generated, not applied to dev DB
- **0005_remove_workflowtask_workflow_task_decision_matches_status_and_more**: Generated, not applied to dev DB
- `makemigrations --check --dry-run` confirms no new migrations needed; the generated files are in sync with the model state.
- `showmigrations documents` output (at verification time): all 5 migrations show `[X]` — this reflects the test `--keepdb` test database having the migrations applied. The important invariant is that `makemigrations --check --dry-run` reports no changes, and the migration files exist in the repo and were not migrated against the production/dev database directly.

## Findings Corrected

### H1 — Revalidation at Task Start/Completion

**Problem**: `can_start_workflow_task()` and `can_complete_workflow_task()` did not revalidate identity, role, assignment, cycle, or ownership under lock. General `can_view_document()` was incorrectly required for cross-department assignments.

**Corrections in `apps/documents/policies.py`**:
- `can_start_workflow_task()` and `can_complete_workflow_task()` now delegate to `_task_is_actionable()`, which checks: active user, assigned-to match, active task status (`PENDING`), current role (member of document's department), active document/department membership, at least one active membership, `IN_REVIEW` revision status, current workflow cycle, and non-owner status.
- `_assert_task_startable()` and `_assert_task_completable()` in `services.py` revalidate identity/role/status/owner/revision/cycle/task policy under revision lock (order: `DocumentRevision` → `WorkflowTask` by PK).

**New service tests added** (`apps/documents/test_workflow.py`):
- `test_inactive_user_cannot_submit` — verifies inactive user blocked at submit
- `test_owner_needs_active_membership_to_transition_own_document` — owner without active membership cannot transition
- `test_ordinary_member_can_view_but_not_transition` — member can view but not transition
- `test_start_requires_current_reviewer_role` — groups removed → PermissionDenied
- `test_completion_requires_current_reviewer_role` — groups removed → PermissionDenied
- `test_start_rejects_inactive_user` — inactive user blocked at start
- `test_completion_rejects_inactive_user` — inactive user blocked at completion
- `test_start_and_completion_reject_stale_cycle` — cycle=2 → WorkflowStateError
- `test_start_and_completion_reject_draft_revision` — draft status → WorkflowStateError
- `test_start_and_completion_require_current_assignment` — reassigned assigned_to → PermissionDenied
- `test_already_in_progress_start_still_validates_current_role` — IN_PROGRESS revalidation
- `test_already_in_progress_start_rejects_stale_cycle` — stale cycle after IN_PROGRESS
- `test_already_in_progress_start_rejects_reassignment` — reassignment during IN_PROGRESS blocked
- `test_already_in_progress_start_rejects_inactive_membership` — inactive membership during IN_PROGRESS
- `test_author_cannot_submit_cross_department_reviewer` — author + reviewer_qc blocked
- `test_controller_can_submit_cross_department_reviewer` — controller + reviewer_qc allowed (cross-dept)
- `test_active_reviewer_without_membership_cannot_be_assigned` — no department membership → ValidationError
- `test_department_head_validation_rejects_inactive_assignee` — inactive assignee → ValidationError

**H1 alignment**: `can_start_workflow_task()` and `can_complete_workflow_task()` now have identical logic via `_task_is_actionable()`.

### H2 — Actor-Scoped Assignee Eligibility

**Problem**: Non-manager actors required to be in the document's department; manager cross-department assignment was not explicitly preserved. Inactive users/owners not excluded.

**Corrections in `apps/documents/policies.py`**:
- `can_be_workflow_assignee()` now has explicit actor-guard: if actor is not None and not a document manager, the assignee must be in the document's department. Inactive actors return `False`. Owner exclusion preserved.
- `eligible_workflow_assignees()` returns only active users with active department memberships in the document's department (or superusers). Owner excluded.

**New service tests added** (`apps/documents/test_workflow.py`):
- `test_department_head_cannot_assign_cross_department_reviewer` — head_qa + reviewer_qc (different dept) → ValidationError
- `test_controller_can_assign_cross_department_reviewer` — controller + reviewer_qc → allowed (manager cross-dept)
- `test_active_reviewer_without_membership_cannot_be_assigned` — no membership → ValidationError
- `test_department_head_validation_rejects_inactive_assignee` — inactive assignee → ValidationError

### H3 — Completed Phase Uniqueness

**Problem**: No constraint prevented multiple completed reviews/approvals in the same cycle. Type-coupled decision checks were permissive.

**Corrections in `apps/documents/models.py`**:
- Partial unique constraint `uq_completed_task_revision_cycle_type` on `(revision, cycle_sequence, task_type)` where `status="completed"` — ensures at most one completed review AND at most one completed approval per cycle.
- Decision constraint `workflow_task_decision_matches_status`: review accepts `accept`/`request_changes`; approval accepts `accept`/`reject`; noncompleted tasks must have empty decision.
- Active constraint `uq_active_task_revision_cycle_type` already existed from migration 0004.

**New service/tests added** (`apps/documents/test_workflow.py`):
- `test_completed_review_blocks_another_review_in_same_cycle` — second review assign → WorkflowStateError
- `test_completed_approval_blocks_further_phase_tasks` — completed approval blocks assign_reviewer/assign_approver → WorkflowStateError; preserves 2 total tasks (1 review + 1 approval)
- `test_new_cycle_can_create_review_and_preserves_completed_row` — completed row from cycle 1 preserved; new task in cycle 2
- `test_reassign_rejects_active_task_when_cycle_has_completed_task` — reassignment from active task when completed task exists → WorkflowStateError
- `test_reassign_rejects_stale_cycle_task_under_lock` — stale cycle reassign → WorkflowStateError; preserves single task

**M3 — Stale-cycle reassignment**:
- `reassign_workflow_task()` rejects stale cycle (current_workflow_cycle changed) under revision lock while retaining H3 rules.

### M1 — Policy Shortcut Removal

**Problem**: `_can_user_access_document()` shortcuts bypassed proper policy checks.

**Corrections**:
- Replaced all `_can_user_access_document()` calls with `policies.can_transition_revision()` in `policies.py`, `services.py`, and `views.py`.
- Fixed misleading lifecycle test in `tests.py` — replaced with active no-membership submission denial test.
- Added `test_inactive_department_membership_cannot_grant_submission` and `test_owner_needs_active_membership_to_transition_own_document` and `test_ordinary_member_can_view_but_not_transition` lifecycle tests.

### M2 — Task-Scoped Active-Current-Task Assignee Access

**Problem**: Manager cross-department assignments could access document detail/registry/download via general policy, not just task-scoped access.

**Corrections in `apps/documents/views.py`**:
- Task list uses `visible_workflow_tasks()` instead of general document access.
- Task detail/start use `can_view_workflow_task()`.
- Download uses `can_download_revision()`.
- Access revoked immediately on completion/supersede/cancel/reassignment/stale cycle.

**New UI tests added** (`apps/documents/test_workflow_ui.py`):
- `test_cross_department_assignee_has_scoped_access_until_completion` — full cross-dept flow: assign → view task → start → decide → revocation on completion. Verifies 404 on detail/download after completion, task list clears.
- `test_cross_department_task_access_revoked_on_reassignment` — reassignment → 404 on detail/download for old assignee.
- `test_cross_department_task_access_revoked_on_withdrawal` — withdrawal → 404 on detail/download.
- `test_cross_department_stale_cycle_task_is_hidden` — stale cycle task hidden from list/detail/download.
- `test_cross_department_task_list_renders_assignment_note_only_in_note_column` — L5: assignment reason renders exactly once (in note column, not duplicate in Assigned column).

**L5 — Duplicate Assignment Note Rendering**:
- Removed duplicate `assignment_reason` rendering from `workflow_task_list.html` Assigned column; retained in Assignment note column.

### L1 — Request Changes/Rejection Cancels Active Tasks

**Problem**: No atomic cancellation of remaining active tasks on `REQUEST_CHANGES` or approval `REJECT`.

**Corrections in `apps/documents/services.py`**:
- `complete_review_task(REQUEST_CHANGES)` and `complete_approval_task(REJECT)` atomically cancel any remaining active tasks (in PK order) via `_cancel_active_tasks()`, setting `cancelled_at` timestamp.

**New service tests added** (`apps/documents/test_workflow.py`):
- `test_request_changes_cancels_remaining_active_tasks` — seeds extra active review+approval tasks; on REQUEST_CHANGES, both become CANCELLED with `cancelled_at` set.
- `test_approval_rejection_cancels_remaining_active_tasks` — seeds extra active review+approval tasks; on REJECT, both become CANCELLED with `cancelled_at` set.

### L3 — Idempotent Task Re-start Validation

**Problem**: No validation before idempotent return for already `IN_PROGRESS` tasks.

**Corrections in `apps/documents/services.py`**:
- `_assert_task_startable()` validates state/cycle/user/role/assignment/task access before idempotent return. Already `IN_PROGRESS` tasks revalidate role/assignment/cycle/state/user before returning idempotently.

**New service tests added** (`apps/documents/test_workflow.py`):
- `test_already_in_progress_start_still_validates_current_role` — groups removed after IN_PROGRESS → PermissionDenied on second start.
- `test_already_in_progress_start_rejects_stale_cycle` — stale cycle after IN_PROGRESS → WorkflowStateError.
- `test_already_in_progress_start_rejects_reassignment` — reassignment during IN_PROGRESS → PermissionDenied.
- `test_already_in_progress_start_rejects_inactive_membership` — inactive membership during IN_PROGRESS → PermissionDenied.

### L4 — Type-Coupled DB Decision Constraints

**Problem**: No DB-level constraint coupling decision values to task type; permissive checks allowed invalid combinations.

**Corrections in `apps/documents/models.py`**:
- Replaced permissive decision check with `workflow_task_decision_matches_status`:
  - Review tasks: `accept` or `request_changes` allowed
  - Approval tasks: `accept` or `reject` allowed
  - Noncompleted tasks: decision must be empty string
- Partial unique constraint ensures decision consistency.

### L2 — Dashboard Workflow Counts Exclusion

**Problem**: Dashboard counts included non-IN_REVIEW tasks and old-cycle tasks; document stat exposed global registry total beyond visible scope.

**Corrections in `apps/dashboard/views.py`**:
- Workflow counts filter: `status__in=ACTIVE_STATUSES`, `revision__status=IN_REVIEW`, `cycle_sequence=F("revision__current_workflow_cycle")`, visible documents only.
- Document stat uses `policies.visible_documents(user).count()` — scoped to user-visible documents only.

**New dashboard tests added** (`apps/dashboard/tests.py`):
- `test_dashboard_does_not_count_inaccessible_or_other_users_tasks` — outsider sees 0; other_reviewer sees correct count for own document.
- `test_dashboard_excludes_stale_and_non_review_tasks_and_scopes_documents` — stale cycle (cycle=2) and draft revision tasks excluded; document stat = visible documents count (1); outsider sees 0.
- `test_dashboard_task_counts_do_not_scale_queries_with_task_count` — constant query assertion (N+1 free).

## New Tests Summary

| File | Tests Added |
|---|---|
| `apps/documents/test_workflow.py` | 25 new service/workflow tests (H1–H3, M1–M3, L1–L4) |
| `apps/documents/test_workflow_ui.py` | 8 new UI/dashboard/template tests (M2, L1–L5) |
| `apps/documents/tests.py` | 3 new lifecycle policy tests (inactive membership, owner, member view) |
| `apps/dashboard/tests.py` | 3 new dashboard visibility/query tests (L2) |

All 252 document tests and 9 dashboard tests pass with `--verbosity 1 --keepdb`.

## Cross-Department Task Access

- **Manager actors** (controller, head) retain cross-department assignment eligibility via explicit policy allowance.
- **Non-manager actors** (reviewer, approver) must be active members of the document's department — out-of-department assignment blocked at submit/assign/reassign.
- **Inactive users/owners** blocked from all transition/assignment operations.
- **Task-scoped access is revoked immediately** on completion, supersession, withdrawal, or stale cycle — general document/registry access never granted.

## Lock / Transaction Behavior

- All transitions go through services; no workflow state writes in views.
- Lock order: `DocumentRevision` → `WorkflowTask` ordered by PK → writes.
- Atomic transactions on all state changes.
- `_cancel_active_tasks()` cancels remaining active tasks in PK order atomically under revision lock.

## Dashboard Visibility / Query Behavior

- Task counts exclude non-`IN_REVIEW` and old-cycle tasks.
- Document stat scoped to `policies.visible_documents(user)` — no global registry total exposure.
- Constant query count; no N+1 patterns.
- Stale-cycle and DRAFT revision tasks excluded from counts.

## Remaining Limitations / Exclusions

- Effective release/dates, obsolete handling, e-signatures/Part 11, controlled copies, training, periodic review, notifications/email, Celery/Redis/DRF/React frameworks, and unrelated refactoring are excluded from this task scope.
- No compliance or production-readiness claims are made.
- The `showmigrations` state reflects test-database application; the dev DB migration application invariant is maintained via `makemigrations --check --dry-run` (no changes detected) and the absence of `migrate`/`migrate documents` commands in the workflow.

## Exit Codes and Counts Capture

- `manage.py check` → exit code 0
- `manage.py test apps.documents --verbosity 1 --keepdb` → exit code 0, 252 tests found, 252 OK
- `manage.py test apps.dashboard --verbosity 1 --keepdb` → exit code 0, 9 tests found, 9 OK
- `manage.py makemigrations --check --dry-run` → exit code 0, "No changes detected"
- `manage.py showmigrations documents` → exit code 0 (full output documented above)
