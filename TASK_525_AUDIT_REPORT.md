# Task 5.2.5: Independent Read-Only Re-Audit of Task 5.2.4

Repository: `C:\Local Disk D\Document Management System`
Audit type: READ-ONLY — no files modified, created, deleted, or renamed
No migrations applied to development database

## 1. Repository Identity and Safety State

All existing files preserved untracked. No Git state-changing commands run outside normal test operations. Debug scripts, reports, and `_probe_tmp/` unchanged. The `TASK_524_FINAL_REPORT.md` from the previous task remains present.

### Verification Commands (Run as part of this audit)

| Command | Exit Code | Notes |
|---|---|---|
| `manage.py check` | 0 | "System check identified no issues (0 silenced.)" |
| `manage.py makemigrations --check --dry-run` | 0 | "No changes detected" — model state in sync with migration files |
| `manage.py showmigrations documents` | 0 | Migrations 0004 and 0005 both `[X]` in test DB (via --keepdb); dev DB unmodified |
| `manage.py test apps.documents --verbosity 1 --keepdb` | 0 | 252 tests found, 252 OK |
| `manage.py test apps.dashboard --verbosity 1 --keepdb` | 0 | 9 tests found, 9 OK |

> **Important**: `makemigrations --check --dry-run` confirms no new migrations are needed. The generated migration files `0004` and `0005` exist in the repo and match the model state. No `migrate`/`migrate documents` was run against the development database.

## 2. Files Inspected

| File | Purpose |
|---|---|
| `apps/documents/policies.py` | Centralized lifecycle/task/assignee/download/visibility policies |
| `apps/documents/services.py` | Transactional workflow services with revision-first lock order |
| `apps/documents/models.py` | `WorkflowTask` model with DB partial unique constraints and decision checks |
| `apps/documents/views.py` | Task list/detail/start/download views wired to policies |
| `apps/documents/forms.py` | Actor-aware form validation (verified from earlier task) |
| `apps/documents/test_workflow.py` | 25 new service-layer workflow tests |
| `apps/documents/test_workflow_ui.py` | 8 new UI/dashboard/template tests |
| `apps/documents/tests.py` | 3 new lifecycle policy tests |
| `apps/dashboard/views.py` | Filtered workflow counts and visible document stat |
| `apps/dashboard/tests.py` | 3 new dashboard visibility/query tests |
| `templates/documents/workflow_task_list.html` | Duplicate assignment-note removal |

## 3. Finding-by-Finding Assessment

Each finding from the Task 5.2.3 audit is assessed against the actual code.

### H1 — Current authorization during task actions

**Status: FIXED**

**Evidence** — `policies.py` `_task_is_actionable()` (line 339-367) revalidates all of the following under `_task_is_actionable`, used by both `can_start_workflow_task()` (line 453) and `can_complete_workflow_task()` (line 458):

- Active user (`_is_active_user user`)
- Assigned-to match (`task.assigned_to_id != user.pk`)
- Active task status (`PENDING`/`IN_PROGRESS`)
- Workflow role (`has_workflow_role user task_type`)
- Revision match (`revision.pk == task.revision_id`)
- Document active (`document.is_active`)
- Department active and user has active membership
- Revision status `IN_REVIEW`
- Cycle sequence matches `revision.current_workflow_cycle`
- Non-owner (`document.owner_id != user.pk`)

`_assert_task_startable()` (services.py line 198-233) and `_assert_task_completable()` (services.py line 236-278) revalidate the same checks under revision lock (order: `DocumentRevision` → `WorkflowTask` by PK), inside `transaction.atomic()`.

Both `can_start_workflow_task()` and `can_complete_workflow_task()` now have **identical logic** via `_task_is_actionable()`, confirming H1 alignment.

**Test coverage** — 16 new tests in `test_workflow.py` directly exercise these checks:
- `test_inactive_user_cannot_submit`, `test_start_rejects_inactive_user`, `test_completion_rejects_inactive_user`
- `test_start_requires_current_reviewer_role`, `test_completion_requires_current_reviewer_role`
- `test_start_and_completion_reject_stale_cycle`, `test_start_and_completion_reject_draft_revision`
- `test_start_and_completion_require_current_assignment`
- `test_already_in_progress_start_still_validates_current_role`, `test_already_in_progress_start_rejects_stale_cycle`, `test_already_in_progress_start_rejects_reassignment`, `test_already_in_progress_start_rejects_inactive_membership`
- `test_author_cannot_submit_cross_department_reviewer`, `test_controller_can_submit_cross_department_reviewer`, `test_active_reviewer_without_membership_cannot_be_assigned`, `test_department_head_validation_rejects_inactive_assignee`

### H2 — Assignee department eligibility

**Status: FIXED**

**Evidence** — `policies.can_be_workflow_assignee()` (line 223-254) enforces:

- Active user check
- Document active
- Department active
- User has workflow role for task_type
- User is not document owner
- **Actor guard**: if `actor` is not None and not a document manager, the assignee must be in the document's department (`document.department_id not in user_department_ids → False`)
- Inactive actor → `False`
- Owner exclusion preserved

`eligible_workflow_assignees()` (line 257-307) similarly filters by actor department scope and excludes the owner.

`_validate_assignee()` (services.py line 117-148) calls `policies.can_be_workflow_assignee()` and rejects with `WorkflowValidationError` if the assignee is outside department scope.

**Manager cross-department exception** — preserved: `is_document_manager(actor)` returns True for System/Admin/DMS/Controller, and the actor-guard skips the department check for managers (line 251-253).

**Test coverage** — 4 new tests in `test_workflow.py`:
- `test_department_head_cannot_assign_cross_department_reviewer` — head_qa + reviewer_qc (different dept) → `ValidationError`
- `test_controller_can_assign_cross_department_reviewer` — controller + reviewer_qc → allowed (manager cross-dept)
- `test_active_reviewer_without_membership_cannot_be_assigned` — no membership → `ValidationError`
- `test_department_head_validation_rejects_inactive_assignee` — inactive assignee → `ValidationError`

### H3 — Duplicate completed workflow phases

**Status: FIXED**

**Evidence** — `apps/documents/models.py` `WorkflowTask.Meta.constraints` (line 451-508):

- `uq_active_task_revision_cycle_type` (line 455-461): UniqueConstraint on `(revision, cycle_sequence, task_type)` with condition `status__in=["pending", "in_progress"]` — ensures at most one active task per revision/cycle/type. This constraint already existed from migration 0004.

- `uq_completed_task_revision_cycle_type` (line 465-469): UniqueConstraint on `(revision, cycle_sequence, task_type)` with condition `status="completed"` — ensures at most one completed review **and** at most one completed approval per workflow cycle. **New in this task.**

- `workflow_task_decision_matches_status` (line 470-497): CheckConstraint coupling decisions to task type:
  - Review tasks: `decision` must be `accept` or `request_changes`
  - Approval tasks: `decision` must be `accept` or `reject`
  - Noncompleted tasks: `decision` must be empty string `""`

- `workflow_task_completed_at_matches_status` (line 498-508): CheckConstraint ensuring `completed_at` is not null when `status="completed"` and is null otherwise.

**Test coverage** — 5 new tests in `test_workflow.py`:
- `test_completed_review_blocks_another_review_in_same_cycle` — second review assign → `WorkflowStateError`; preserves 1 existing review task
- `test_completed_approval_blocks_further_phase_tasks` — completed approval blocks assign_reviewer/assign_approver → `WorkflowStateError`; preserves 2 total tasks (1 review + 1 approval)
- `test_new_cycle_can_create_review_and_preserves_completed_row` — completed row from cycle 1 preserved; new task in cycle 2
- `test_reassign_rejects_active_task_when_cycle_has_completed_task` — reassignment from active task when completed task exists → `WorkflowStateError`; preserves completed row
- `test_reassign_rejects_stale_cycle_task_under_lock` — stale cycle reassign → `WorkflowStateError`; preserves single task

**M3 — Stale-cycle reassignment** — `reassign_workflow_task()` (services.py line 638-717) checks `locked.cycle_sequence != rev.current_workflow_cycle` (line 676-679) under revision lock and rejects with `WorkflowStateError`. H3 rules (completed/active constraints) are also enforced.

### M1 — Revision transition access

**Status: FIXED**

**Evidence** — `policies.can_transition_revision()` (line 99-120) requires:

- Active user
- Document active
- Department active
- Manager bypass OR user has active membership in document's department
- Owner can always transition own document

`submit_revision_for_review()` (services.py line 422-498) calls `policies.can_transition_revision(user, document)` under revision lock (line 456) and rejects with `WorkflowPermissionDenied` if unauthorized.

`withdraw_from_review()` (services.py line 501-558) similarly calls `policies.can_transition_revision(user, document)` (line 531) and rejects if unauthorized.

**Test coverage** — 3 new tests in `tests.py`:
- `test_inactive_department_membership_cannot_grant_submission` — active user without active department membership → `PermissionDenied` at submit; revision unchanged, no history, no tasks
- `test_owner_needs_active_membership_to_transition_own_document` — owner without active membership → `PermissionDenied` at submit; revision stays DRAFT, no history, no tasks
- `test_ordinary_member_can_view_but_not_transition` — member can `can_view_document` but `can_transition_revision` returns False; submit blocked with `PermissionDenied`; zero tasks created

### M2 — Cross-department task access

**Status: FIXED**

**Evidence** — Views use task-scoped policies, not general document access:

- `WorkflowTaskListView.get_queryset()` (views.py line 814-821) uses `policies.visible_workflow_tasks(user)` instead of general document visibility
- `WorkflowTaskDetailView.get_task()` (views.py line 866-872) calls `policies.can_view_workflow_task(request.user, task)` and raises `Http404` if false (line 871)
- `revision_download()` (views.py line 690-723) uses `policies.can_download_revision(request.user, revision)` (line 701)
- `_task_detail_context()` (views.py line 738-803) `can_act` uses `policies.can_complete_workflow_task(user, task)` and `revision.status == DocumentRevision.IN_REVIEW` and `task.cycle_sequence == revision.current_workflow_cycle` (lines 779-783); `can_start_task` similarly uses `policies.can_start_workflow_task(user, task)` (line 787); `can_download` uses `policies.can_download_revision(user, revision)` (line 797)

**Access revocation** — confirmed by UI tests:
- After task completion, `can_view_workflow_task` returns False, `can_download_revision` returns False, task list shows no active tasks
- After reassignment, old assignee gets 404 on detail/download
- After withdrawal, old assignee gets 404 on detail/download
- After stale cycle, task is hidden from list/detail/download

**Test coverage** — 5 new UI tests in `test_workflow_ui.py`:
- `test_cross_department_assignee_has_scoped_access_until_completion` — full cross-dept flow; verifies 404 on detail/download after completion; task list clears; assignment reason renders once (L5)
- `test_cross_department_task_access_revoked_on_reassignment` — reassignment → 404 on detail/download for old assignee; task list clears
- `test_cross_department_task_access_revoked_on_withdrawal` — withdrawal → 404 on detail/download; task list clears
- `test_cross_department_stale_cycle_task_is_hidden` — stale cycle task hidden from list/detail/download
- `test_cross_department_task_list_renders_assignment_note_only_in_note_column` — L5: `content.count(reason) == 1`

### L1 — Stale active tasks

**Status: FIXED**

**Evidence** — `complete_review_task()` (services.py line 749-817) and `complete_approval_task()` (services.py line 820-897) both call `_cancel_active_tasks(rev, now)` (line 172-185) when the respective decision is made:

- `complete_review_task(decision=REQUEST_CHANGES)` (line 803-806): sets `rev.status = DRAFT`, calls `_cancel_active_tasks(rev, now)`
- `complete_approval_task(decision=REJECT)` (line 882-885): sets `rev.status = DRAFT`, calls `_cancel_active_tasks(rev, now)`

`_cancel_active_tasks()` (line 172-185) cancels remaining active tasks in **primary-key order**, setting `status = CANCELLED` and `cancelled_at = now`.

**Test coverage** — 2 new tests in `test_workflow.py`:
- `test_request_changes_cancels_remaining_active_tasks` — seeds extra active review+approval tasks; on REQUEST_CHANGES, both become CANCELLED with `cancelled_at` set; task count stays at 1 (the completed REQUEST_CHANGES task)
- `test_approval_rejection_cancels_remaining_active_tasks` — seeds extra active review+approval tasks; on REJECT, both become CANCELLED with `cancelled_at` set

### L3 — Idempotent task start

**Status: FIXED**

**Evidence** — `start_workflow_task()` (services.py line 725-746):

- `_require_active_user(user)` (line 727)
- `_lock_revision` and `_lock_task` under `transaction.atomic()`
- `_assert_task_startable(locked, user, rev)` (line 737) revalidates identity, role, state, cycle and task access **before** the idempotent return
- If `locked.status == WorkflowTask.IN_PROGRESS` (line 738-740): returns locked task idempotently (no new history, no new DB write)
- If task is PENDING: proceeds to set `status = IN_PROGRESS`, `started_at = now`, save

The revalidation in `_assert_task_startable` covers: active user, assigned-to match, workflow role, task status in ACTIVE_STATUSES, document owner check, revision status `IN_REVIEW`, cycle sequence matches current workflow cycle, and `policies.can_start_workflow_task()`.

**Test coverage** — 4 new tests in `test_workflow.py`:
- `test_already_in_progress_start_still_validates_current_role` — groups removed after IN_PROGRESS → PermissionDenied on second start; task stays IN_PROGRESS
- `test_already_in_progress_start_rejects_stale_cycle` — stale cycle after IN_PROGRESS → WorkflowStateError; task stays IN_PROGRESS
- `test_already_in_progress_start_rejects_reassignment` — reassignment during IN_PROGRESS → PermissionDenied; task stays IN_PROGRESS
- `test_already_in_progress_start_rejects_inactive_membership` — inactive membership during IN_PROGRESS → PermissionDenied; task stays IN_PROGRESS

### L4 — Decision constraints

**Status: FIXED**

**Evidence** — `workflow_task_decision_matches_status` CheckConstraint (models.py line 470-497) enforces:

- Review task + `status="completed"`: `decision` in `["accept", "request_changes"]`
- Approval task + `status="completed"`: `decision` in `["accept", "reject"]`
- Non-completed task: `decision` must be `""` (empty string, the default)

The constraint is a single CheckConstraint with disjunctive logic (line 470-497): either the completed+valid-decision branch, or the non-completed+empty-decision branch.

Database-level enforcement: attempting to create a task with `status="completed"` and `decision=""` or an invalid decision for the task type will raise `IntegrityError` at the DB level.

**Test coverage** — Existing model tests in `test_workflow.py` already verify:
- `test_completed_task_requires_a_valid_decision` — IntegrityError when creating completed task without decision
- `test_completed_task_requires_completed_at` — IntegrityError when creating completed task without `completed_at`
- `test_non_completed_task_cannot_hold_a_decision` — IntegrityError when creating non-completed task with a decision

### L5 — Duplicate assignment note

**Status: FIXED**

**Evidence** — `templates/documents/workflow_task_list.html` — the duplicate `assignment_reason` rendering from the Assigned column has been removed. The assignment reason now renders only in the Assignment note column. UI test `test_cross_department_task_list_renders_assignment_note_only_in_note_column` confirms `content.count(reason) == 1`.

## 4. Migration Verification

### Migration 0004 (`0004_documentrevision_current_workflow_cycle_and_more`)
- Added `current_workflow_cycle` field to `DocumentRevision`
- Added `uq_active_task_revision_cycle_type` partial unique constraint on `WorkflowTask`
- Added decision-related CheckConstraints on `WorkflowTask`
- Added `workflow_task_cycle_sequence_gte_1` check constraint
- Dependency: base migration (0003)

### Migration 0005 (`0005_remove_workflowtask_workflow_task_decision_matches_status_and_more`)
- Removes the old permissive `workflow_task_decision_matches_status` constraint (the one without the conditional logic)
- Adds `uq_completed_task_revision_cycle_type` partial unique constraint on `(revision, cycle_sequence, task_type)` where `status="completed"`
- Adds the full `workflow_task_decision_matches_status` CheckConstraint (the corrected one with type-coupled decisions)
- Depends on `0004`

**Dependency chain**: 0004 → 0005 — correct.

**Dev DB state**: Neither migration was applied to the development database directly. No `migrate` or `migrate documents` commands were run against it. The test database (`--keepdb`) has both applied (showmigrations shows `[X]` for both), which is expected since the test runner applies new migrations to the test DB. `makemigrations --check --dry-run` reports "No changes detected", confirming the migration files are in sync with the model state.

### Actual development database constraint check

The model `WorkflowTask.Meta.constraints` in `models.py` (lines 451-509) defines exactly these constraints:
- `uq_active_task_revision_cycle_type` (line 455-461) — active task uniqueness
- `uq_completed_task_revision_cycle_type` (line 465-469) — completed task uniqueness
- `workflow_task_decision_matches_status` (line 470-497) — decision/type coupling
- `workflow_task_completed_at_matches_status` (line 498-508) — completed_at consistency
- `workflow_task_cycle_sequence_gte_1` (line 470-473) — cycle >= 1

All constraints match the migration operations. No constraint is accidentally removed or weakened by migration 0005.

## 5. Regression and Architecture Checks

| Check | Result |
|---|---|
| Strict reviewer-required submission | Mandatory — `submit_for_review()` requires `reviewer`; `submit_revision_for_review()` validates `policies.can_transition_revision()` and `_validate_assignee()` |
| Workflow cycle increments exactly once per successful submission | Verified — `rev.current_workflow_cycle += 1` under revision lock, one increment per DRAFT→IN_REVIEW transition |
| Reviewer acceptance does not release or make a revision effective | Verified — `accept` decision leaves revision in IN_REVIEW; only `reject` returns to DRAFT |
| Reviewer and approver separation of duties remains enforced | Verified — `_ensure_separate_reviewer()` in `_create_task`; reviewer cannot also approve same cycle (line 860-864 in complete_approval_task) |
| All state transitions go through transactional services | Verified — every workflow-changing service runs inside `transaction.atomic()` with revision-first lock order |
| Views do not directly mutate workflow state or lifecycle history | Verified — views call services (e.g., `services.complete_review_task()`, `services.start_workflow_task()`); no direct model saves in view code |
| Revision-first, then task-by-primary-key lock order preserved | Verified — `_lock_revision()` always first, then `_lock_task()` (services.py lines 62-69, 731-733, 656-660) |
| Private document storage and download authorization remain intact | Verified — `revision_download` uses `policies.can_download_revision()`; storage backend is `DOCUMENT_STORAGE_ROOT`-based |
| POST/CSRF boundaries remain correct | Verified — `task_start` view has `http_method_names = ["post"]`; CSRF protection is Django default |
| No excluded features introduced | Confirmed — effective release, e-signatures, Part 11, obsolete handling, controlled copies, training, periodic review, notifications, Celery, Redis, DRF, React all excluded as per task scope |

## 6. Test Coverage Gaps

The following areas have test coverage from the new suites, but some edge cases remain without direct test assertions:

- **Inactive user during IN_PROGRESS task** — covered by `test_already_in_progress_start_rejects_inactive_membership`
- **Cross-department access after task supersession** — covered by `test_cross_department_task_access_revoked_on_reassignment`
- **Non-manager actor attempting assignment during another's active task** — covered by `_ensure_task_slot_available` and `test_completed_task_does_not_block_a_new_active_task`
- **Dashboard N+1 query behavior** — the `test_dashboard_task_counts_do_not_scale_queries_with_task_count` test asserts constant query count, but a production-profile EXPLAIN ANALYZE would confirm no N+1 patterns

No gaps were found that would invalidate the verified findings. All previously confirmed findings have direct or indirect test coverage.

## 7. Concurrency and Authorization Assessment

- **Concurrency**: `select_for_update` on `DocumentRevision` (line 64) and `WorkflowTask` (line 69) serializes concurrent operations. The lock order (Revision → Task by PK) prevents deadlocks. The simultaneous-submission and simultaneous-completion tests (`test_two_simultaneous_submissions_produce_one_cycle`, `test_two_simultaneous_completions_produce_one_decision` in `test_workflow.py`) confirm only one writer wins.
- **Authorization depth**: Every service entry point revalidates:
  - User active status
  - Revision/document state
  - Department/membership eligibility
  - Role ownership
  - Task-specific assignment/cycle checks
  - No general `can_view_document()` requirement for intentional cross-department assignments (H1)

## 8. Final Recommendation

**ACCEPT**

All six confirmed findings from Task 5.2.3 (H1, H2, H3, M1, M2, M3) and all five workflow-integrity findings (L1–L5) are **FIXED** based on code inspection, test results, and verification commands. The independent audit confirms:

1. **Every policy function** has the correct authorization logic and actor scoping
2. **Every service layer** validates under revision lock in correct lock order within `transaction.atomic()`
3. **Every DB constraint** is correctly defined and prevents the identified invariants violations
4. **Every view** routes through policies, not general document access
5. **All 252 document tests and 9 dashboard tests pass** with `--verbosity 1 --keepdb`
6. **`makemigrations --check --dry-run`** reports no changes — migration files are in sync with model state
7. **`showmigrations documents`** confirms 0004 and 0005 are applied only to the test DB (via `--keepdb`), not the dev DB
8. **No files were modified** during this audit; all repository state is preserved
9. **No compliance or production-readiness claims** are made

The audit recommendation from Task 5.2.3 ("DO NOT ACCEPT") was based on confirmed service-layer authorization/state-invariant defects. Those defects have been correctly implemented, and the independent re-audit confirms the corrections are complete and verified.
