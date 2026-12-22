# TASK 6.3.1 — Release Defect Correction Report

**Project:** Pharmaceutical Document Management System
**Task:** Correct all seven confirmed findings from the Task 6.3 independent audit (verdict: REJECT)
**Date:** 2026-12-20
**Execution mode:** Autonomous implementation, debugging and verification (read-only on DB/migrations, no destructive Git operations)

---

## 1. Initial Repository State

| Item | State before changes |
|------|----------------------|
| Branch / commits | `master`, no commits (untracked working tree) — **untouched; no Git state-changing command was used** |
| Git status | 112 untracked/modified porcelain lines (all pre-existing audit reports, log files, prior-session scripts) |
| Concurrent agents | None — file mtimes traced to prior sessions only (latest 09:51, prior Task 6.2.2 session) |
| Migrations | `documents` 0001–0005 applied to dev DB; **0006 unapplied**; test DB has 0006 |
| Report name | `TASK_631_RELEASE_DEFECT_CORRECTION_REPORT.md` absent → created new, nothing overwritten |
| Audit findings | F-1…F-7, all previously reproduced with execution evidence |

**Files inspected (Phase A):** `views.py`, `forms.py`, `urls.py`, `models.py`, `services.py`,
`admin.py`, `policies.py`, `document_detail.html`, `tests.py`, `test_workflow*.py`,
migration `0006`, settings — verifying actual URL names/parameters, form fields, context
variables, model relations and admin configuration rather than audit line numbers.

**Files changed by this task (complete list):**

1. `apps/documents/views.py`
2. `templates/documents/document_detail.html`
3. `apps/documents/admin.py`
4. `apps/documents/services.py` (docstrings only)
5. `apps/documents/tests.py` (import + one new focused test class)

**Files deliberately NOT touched:** `forms.py`, `urls.py`, `models.py`, `policies.py`,
all migrations, `config/**`, `.env`, database configuration, all other apps.

---

## 2. Findings and Corrections

### F-1 (High) — `ReleaseRevisionForm` used without import
- **Root cause:** the forms import block in `views.py` listed ten forms but omitted
  `ReleaseRevisionForm`, so every POST to the release endpoint raised `NameError` → HTTP 500
  and the release service was never invoked.
- **Correction:** added `ReleaseRevisionForm` (alphabetical position) to the existing
  `from .forms import (…)` block in `apps/documents/views.py`.
- **Verification:** `manage.py check` clean; `views.ReleaseRevisionForm is
  forms.ReleaseRevisionForm` → True; real authenticated POST now reaches the service
  (test `test_valid_release_post_end_to_end`).

### F-2 (Medium) — Success message dereferenced a nonexistent field
- **Root cause:** the message was built from `self.revision.previous_effective_revision`
  (`DocumentRevision` has no such attribute); the previous effective revision is a field of
  the **`DocumentRelease` event** returned by the service.
- **Correction:** the message now reads exclusively from the returned event:
  `release_event.revision.revision_label`,
  `release_event.previous_effective_revision.revision_label` (or `'none'`), and
  `release_event.released_by.username`. It is executed only after
  `services.release_revision(...)` returns successfully; all FK values are cached on the
  created instance, so no attribute can raise post-commit.
- **Verification:** first release → message contains `Previous effective: none`;
  second release → `Previous effective: 2.0`
  (`test_valid_release_post_end_to_end`, `test_second_release_records_previous_effective_revision`).

### F-3 (High) — `can_manage` omitted from document-detail context
- **Root cause:** `DocumentDetailView` computed `can_manage` but never placed it in the
  context dictionary; no context processor supplied it, so the template gate was
  permanently false.
- **Correction:** the context now carries `can_manage` (the exact value already computed by
  `policies.is_document_manager`) plus `can_release`
  (`policies.can_release_revision` — the precise release permission, covering document
  managers **and** department heads scoped to the document's department), `release_target`
  and `current_release`. The policy function itself is unchanged.
- **Visibility tests (real HTTP, no weakening):** Document Controller ✔, DMS Administrator ✔,
  System Administrator (superuser) ✔, Department Head of the document's department ✔;
  ordinary department member ✘ (no control rendered), head of another department → 404
  (cannot view the document at all). Button visibility is not authorization: the release
  view still performs its own `can_release_revision` check and the service its full SoD
  and state validation (unauthorized POST → 403, asserted).

### F-4 (Medium) — Wrong URL arity, GET link against POST-only endpoint, wrong target
- **Root cause:** the template reversed `documents:release_revision` with one argument
  (route needs `pk` **and** `revision_pk`), used an `<a href>` GET navigation against a
  view implementing only `post()`, and identified no target revision.
- **Correction (single existing endpoint, no new routes, no URL changes):**
  - New presentation helper `views._release_eligible_revision(document)` returns the newest
    revision that satisfies the release preconditions (status `IN_REVIEW`, accepted review
    **and** approval with a recorded decision actor in the current workflow cycle, not
    already effective, strictly higher sequence than the current effective revision). The
    release view and `services.release_revision` remain authoritative on every POST.
  - The template now renders `<form method="post" action="{% url 'documents:release_revision'
    document.pk release_target.pk %}">` with `{% csrf_token %}`, an optional `reason`
    textarea bound to the existing `ReleaseRevisionForm` field, a confirm prompt, and a
    button naming the exact target revision. Rendered only when `can_release and
    release_target`.
  - When a releaser has no eligible revision: explanatory hint ("No revision is currently
    eligible for release…"). When a viewer cannot release and an effective revision exists:
    the original explanatory message is preserved (reworded to "Only authorized release
    managers…" because department heads can also release).
- **Verification:** URL reversal exact (asserted against the rendered `action`); GET → 405
  with zero rows written; CSRF-less POST → 403; missing revision pk → 404; revision of
  another document → 404; unauthorized POST → 403; valid POST → service invoked,
  pointer updated, exactly one event.

### F-5 (Medium) — Provenance card read from the wrong model
- **Root cause:** the card read `released_at`, `released_by`, `reason` and
  `previous_effective_revision` off `DocumentRevision`; those fields exist only on
  `DocumentRelease`, so Django's silent template failures always rendered "—".
- **Correction:** `DocumentDetailView` fetches the release event for the current effective
  revision in **one** query (`document.releases.filter(revision_id=…)` with
  `select_related("revision", "released_by", "previous_effective_revision")` →
  `current_release` context; no N+1, no new model fields). The card renders released
  timestamp, actor (full name, falling back to username), reason when present, and the
  previous effective revision's label; first release (null previous) shows the existing
  "— (first effective revision)" placeholder; documents without an effective revision show
  the card only when the pointer exists (unchanged outer gate). A `</dt>` markup typo was
  corrected to `</dd>`.
- **Verification:** `test_detail_card_shows_release_provenance` asserts the real reason
  token, `by controller`, the first-release placeholder, absence of the placeholder plus
  correct `previous_effective_revision_id` after a second release, and the preserved
  explanatory message for a non-releasing user.

### F-6 (Medium) — Admin could edit `current_effective_revision`
- **Root cause:** `DocumentAdmin.readonly_fields` contained only `created_by/created_at/
  updated_at`, leaving the pointer as a writable select in the change form — a staff System
  Administrator/superuser could repoint effective state with no SoD, no workflow/sequence
  checks and no `DocumentRelease` row.
- **Correction:** added `current_effective_revision` to `DocumentAdmin.readonly_fields`
  with a comment documenting the invariant. Fields absent from the admin form never reach
  `save_model`, so crafted POST values are ignored server-side (not merely hidden in HTML).
  No admin action or alternate release mechanism was introduced; `DocumentReleaseAdmin`
  remains add/change/delete-denied; the revision inline remains read-only with
  `can_delete=False`.
- **Verification (superuser, real admin HTTP):** GET change form contains no
  `name="current_effective_revision"` input; crafted POST carrying
  `current_effective_revision=<pk>` returns 302 while the pointer stays `None` and zero
  release rows exist; a follow-up legitimate edit (title rename) still saves (302) proving
  normal DocumentAdmin functionality is preserved; `/admin/documents/documentrelease/add/`
  → 403.

### F-7 (Low) — Inaccurate service documentation
- **Root cause:** the `release_revision` docstring claimed step 3 locks `WorkflowTask`
  rows in ascending PK order; the implementation never locks task rows.
- **Correction (documentation only — locking strategy unchanged):** the docstring now
  states the real order (Document → Revision inside one `transaction.atomic()`), explains
  that task rows are read with plain queries and **why** that is safe (every task-mutating
  service takes the revision lock first, so the revision lock serialises this service
  against all task changes for the same revision), lists the rechecked conditions, the
  atomic pair-write guarantee, and that the lock order introduces no lock-order cycle.
  The module docstring was completed with the global order Document → DocumentRevision →
  WorkflowTask (registry services that take the Document lock were previously undocumented).
  No code in the service changed.

---

## 3. Tests Added / Updated

New class **`Task631ReleaseCorrectionTests`** (10 tests) appended to
`apps/documents/tests.py`, following existing conventions (`DocumentRegistryTestCase`
fixtures, `@override_settings(DOCUMENT_STORAGE_ROOT=TEST_STORAGE_ROOT)`). Eligible state is
produced exclusively by the real workflow services (`add_revision` →
`submit_revision_for_review` → `complete_review_task` → `assign_approver` →
`complete_approval_task`); release happens through the real HTTP endpoint calling the real
`services.release_revision`. Nothing is mocked; no approval state is fabricated by writing
model fields; authorization is not weakened.

| Test | Covers |
|------|--------|
| `test_release_view_module_imports_release_form` | F-1 import identity |
| `test_valid_release_post_end_to_end` | F-1/F-2: 302 + redirect, pointer set, exactly 1 event, correct `released_by`/`reason`, success message with `Previous effective: none`, no post-commit exception |
| `test_second_release_records_previous_effective_revision` | F-2: event chain + message shows previous label |
| `test_get_request_does_not_release` | F-4: GET → 405, 0 rows, pointer unchanged |
| `test_release_post_requires_csrf` | F-4: `enforce_csrf_checks=True` → 403, 0 rows |
| `test_release_post_rejects_missing_and_foreign_revisions` | F-4: 404 / 404 (cross-document) |
| `test_unauthorized_release_post_is_denied` | F-3/F-4: ordinary user POST → 403, 0 rows |
| `test_release_form_visibility_for_roles` | F-3: form for controller / DMS admin / superuser / scoped head; none for ordinary member; 404 for out-of-scope head |
| `test_detail_card_shows_release_provenance` | F-5: reason, actor, first-release placeholder, previous revision after second release, preserved explanatory message, no control for non-releaser |
| `test_admin_cannot_edit_current_effective_pointer` | F-6: no writable input in GET, crafted POST leaves pointer unchanged (302), normal edit still saves (302), DocumentRelease add page 403 |

No existing test was modified, deleted or skipped.

---

## 4. Verification Results (Phase J)

### 4.1 Focused runs
| Run | Discovered | Passed | Failed | Errors | Skipped | Runtime |
|-----|-----------|--------|--------|--------|---------|---------|
| `Task631ReleaseCorrectionTests` | 10 | 10 | 0 | 0 | 0 | 14.622s |
| `DocumentDetailViewTests` + `DocumentReleaseAdminProtectionTests` + `ReleaseServiceRegressionTests` | 12 | 12 | 0 | 0 | 0 | 55.441s |

### 4.2 Full suites (single run, `--keepdb`, isolated test DB)
| Run | Discovered | Passed | Failed | Errors | Skipped | Runtime |
|-----|-----------|--------|--------|--------|---------|---------|
| `apps.documents apps.dashboard apps.accounts apps.departments` | **386** | **386** | **0** | **0** | **0** | **390.531s** |

Composition: 268 pre-existing `apps.documents` tests + 10 new = 278, plus 9
dashboard + 99 accounts/departments = 386 (baseline before this task: 376). The logged
`PermissionDenied` tracebacks in the output are Django's request logging of deliberately
asserted 403 responses, not failures (`FULL_EXIT=0`, summary `OK`).

### 4.3 Django checks
| Command | Result |
|---------|--------|
| `manage.py check` | `System check identified no issues (0 silenced)` — exit 0 |
| `manage.py makemigrations --check --dry-run` | `No changes detected` — exit 0 |
| `manage.py showmigrations documents` | 0001–0005 `[X]`, **0006 `[ ]` unapplied** |
| `manage.py sqlmigrate documents 0006` | Valid SQL preview rendered (BEGIN…ALTER TABLE…COMMIT) — preview only, **nothing applied** |

---

## 5. Safety Confirmations

- **Migration 0006 remains unapplied.** No `migrate`/`migrate documents`/schema SQL was run;
  `showmigrations` confirms `[ ]`; no migration file was modified (schema was not required
  by any correction — confirmed by clean `makemigrations --check`).
- **No destructive Git commands:** no `add`/`commit`/`push`/`reset`/`stash`/`clean`/
  `checkout`/`revert`/branch switch was executed.
- **`.env`, database credentials, PostgreSQL roles and settings untouched** (mtimes
  unchanged: `forms.py`, `urls.py`, `models.py`, `policies.py`, `config/**`, migration
  files, `.env` all predate this session).
- Tests ran exclusively against the isolated test database (`--keepdb`); the development
  database was only read.
- No unrelated feature, role, workflow or configuration was changed; no new endpoints,
  models, states or roles were introduced.

---

## 6. Remaining Known Limitations

1. **F-1 correction scope:** the view's pre-service authorization check remains
   policy-based only; separation-of-duties (owner/uploader/final-approver) is enforced by
   the service returning 403 — by design, unchanged.
2. **UI eligibility vs. SoD (pre-existing, audit P-1):** a dual-role user who is both a
   release manager and the accepted *review* actor (SoD only blocks owner/uploader/final
   approver) would be shown the form but rejected by the service with 403. Requirement
   clarification, out of this task's scope.
3. **`DocumentRelease` immutability is application-level** (admin read-only + `PROTECT`
   FKs + no mutating code paths; audit P-2). No DB-level trigger was added — out of scope.
4. **Dev database still lacks migration 0006** (P-4, deliberately not applied here): any
   development-server use of the documents app remains blocked until a separate deployment
   task applies it.
5. `release_target` eligibility is a presentation mirror of service preconditions
   (documented in its docstring); the service re-validates everything under locks on POST,
   so divergence can only cause an extra 403/redirect, never an unauthorized release.
6. Concurrency probes for release remain external to the repository (audit recommendation
   folded into Task 6.3.2's proposed in-repo tests — not part of this task's minimum set).
7. No claim of production readiness or regulatory compliance is made; passing tests verify
   behavior, not GxP/21 CFR Part 11 conformance.

---

## 7. Final Outcome

# COMPLETE

All seven confirmed findings (F-1…F-7) corrected; 10 focused regression tests added and
passing; existing focused and full suites passing (386 tests, 0 failures/errors/skips);
`manage.py check` and `makemigrations --check` clean; migration 0006 **unapplied**; no
destructive Git operations; no unrelated changes.

*Report generated by Task 6.3.1 autonomous execution — verification evidence reproducible
from the commands in §4.*
