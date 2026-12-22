# TASK 6.3 — Independent Release Security, Concurrency and Integrity Audit

**Audit object:** Document release implementation (Task 6.2 / 6.2.2) of the Pharmaceutical
Document Management System — service layer, HTTP endpoints, policies, templates, Django
admin, database schema, workflow integration, download confidentiality and concurrency
behavior of `release_revision` and its integration surfaces.

**Audit type:** Independent, read-only verification. No application, test, migration,
settings, configuration or `.env` file was modified. All tests ran only against the
isolated PostgreSQL test database with `--keepdb`. Verification probes were written
outside the workspace (`C:\Users\sapsupport3\AppData\Local\Temp\opencode\`).

**Date:** 2026-12-20 · **Branch:** `master` (no commits; untracked working tree) ·
**Framework:** Django 6.0 · **DB:** PostgreSQL (no SQLite fallback)

---

## 1. Executive Summary

The **service layer of the release feature is sound**: authorization, separation of
duties, workflow-state preconditions, sequence monotonicity, transaction atomicity,
row-lock ordering and database constraints were all verified correct, in source and by
execution against real PostgreSQL row locks. Download confidentiality and the
`DocumentRelease` admin protections were verified sound as well.

However, the release feature is **not operable end-to-end through any user-facing path**,
and the effective-state pointer can be silently mutated without an audit record through
Django admin. Four confirmed functional defects break the feature (HTTP endpoint,
UI control, success path, audit display), and one confirmed integrity gap lets a
privileged admin bypass the release service entirely.

| ID | Finding | Class | Severity |
|----|---------|-------|----------|
| F-1 | `ReleaseRevisionForm` never imported → `NameError` → HTTP 500 on **every** release POST; release never executes | Confirmed defect | **High** |
| F-2 | Success message dereferences nonexistent `DocumentRevision.previous_effective_revision` → `AttributeError` after commit → HTTP 500 with release already written (latent until F-1 fixed) | Confirmed defect | Medium |
| F-3 | `can_manage` computed but never added to document-detail context → release control **never renders for anyone**; managers see the "non-manager" hint | Confirmed defect | **High** |
| F-4 | Template URL tag passes 1 of 2 required args (`NoReverseMatch` → 500 once F-3 fixed); control is a GET link against a POST-only view (405); targets no specific revision | Confirmed defect (latent) | Medium |
| F-5 | "Current effective revision" card reads release metadata off `DocumentRevision` (attributes live on `DocumentRelease`) → who/when/why/previous always renders "—" | Confirmed defect | Medium |
| F-6 | `current_effective_revision` is an **editable field in the Document admin form** → staff System Administrator/superuser can repoint effective state with no SoD, no sequence/workflow checks and **no `DocumentRelease` row** | Confirmed defect (integrity) | Medium |
| F-7 | `release_revision` docstring documents locking `WorkflowTask` rows as step 3; implementation never locks them (safe today, contract wrong) | Confirmed defect (documentation) | Low |
| P-1 | SoD does not block the accepted **review** actor (only owner/uploader/final approver) — dual-role edge | Potential risk (needs requirement confirmation) | Low |
| P-2 | `DocumentRelease` immutability is application-level only (no DB trigger); admin-disabled + `PROTECT` FKs + no mutating code paths today | Potential risk | Low |
| P-3 | No in-repo concurrency test covers `release_revision` (only this audit's external probes do) | Potential risk (coverage) | Low |
| P-4 | Migration `0006` **not applied** to the development DB (no release table, no pointer column) | Operational finding | Medium (ops) |
| P-5 | `check --deploy` (dev settings) reports W004/W008/W012/W016/W018; prod settings configure them but could not be executed without a production environment | Unverifiable / informational | Low |
| P-6 | Stray untracked debug scripts at repo root (`check_tests.py`, `fix_tests*.py`, `debug_*.py`, `_probe_tmp/`, …) from prior sessions | Informational | Low |

**Verdict: REJECT.**
The confirmed defects are not cosmetic or minor: the audited feature cannot be exercised
through the HTTP endpoint or the UI at all (F-1, F-3), its success path is corrupt (F-2),
its audit metadata is never displayed to users (F-5), and its central integrity invariant
(pointer ↔ release history) is bypassable through the admin UI (F-6). A green test suite
does not offset this: no existing test exercises the release HTTP endpoint, the release
UI, or the admin pointer field, which is precisely why 376 passing tests coexist with a
non-functional feature. Remediation is proposed as Task 6.3.1 (fixes), 6.3.2 (regression
tests) and 6.3.3 (migration deployment) in §9.

---

## 2. Scope and Methodology

### 2.1 Required audit areas (all covered)

Authorization · Separation of duties · Workflow integrity · Transaction atomicity ·
Concurrency safety · Revision integrity · Release history integrity · Download
confidentiality · Django admin restrictions · Database consistency.

### 2.2 Method

1. **Phase A — Environment baseline (read-only):** git state, Django version, migration
   state on both development and test databases, settings/middleware/storage
   configuration, file inventory, confirmation that no concurrent agent was editing
   (file mtimes traced to the prior 6.2.2 session).
2. **Phase B — Full source review** of `release_revision()` and every workflow service
   (`submit_revision_for_review`, `withdraw_from_review`, `assign_workflow_task`,
   `reassign_workflow_task`, `start_workflow_task`, `complete_review_task`,
   `complete_approval_task`, `add_revision`) with pre-lock and post-lock revalidation
   paths.
3. **Phase C — Transaction/lock-order audit:** lock acquisition sites across all
   services, deadlock-cycle analysis, atomicity of release event + pointer, migration
   SQL and model constraints.
4. **Phase D — Release history integrity:** `DocumentRelease` model, constraints,
   `previous_effective_revision` chain, mutability surfaces (ORM, admin, views).
5. **Phase E — Download confidentiality:** every download route, policy, storage
   backend, `Content-Disposition`/`nosniff` headers, media/static exposure, settings
   guard rails.
6. **Phase F — Workflow integration invariants** (see §7, R1–R10).
7. **Phase G — Test verification (independent re-run):** full suite + per-app run +
   purpose-built external probes reproducing suspected defects and concurrency
   behavior on the isolated test DB.
8. **Phase H/I — Risk classification and verdict.**

### 2.3 Read-only compliance

- No application/test/migration/config/settings/`.env` file modified; no migration
  generated or applied; no `git` state-changing operation performed.
- Tests executed exclusively with `--keepdb` against `test_dms_dev`; the development
  database was only read (`information_schema`, `django_migrations`, `pg_indexes`).
- Workspace artifacts created by this audit are log outputs only
  (`audit_tests_run.txt`, `audit_probe*_run.txt`, `audit_documents_only_run.txt`);
  probe scripts live outside the workspace. Existing reports and temp files were not
  removed. This report (`TASK_63_RELEASE_SECURITY_AUDIT_REPORT.md`) did not previously
  exist and was created new.

---

## 3. Environment Baseline

| Item | Observed |
|------|----------|
| Repository | `C:\Local Disk D\Document Management System`, branch `master`, **zero commits**, working tree untracked (read-only inspection) |
| Django | 6.0, PostgreSQL backend only (`config/settings/base.py:136-149`) |
| Dev DB migrations | `documents` 0001–0005 applied; **0006 unapplied**; `documents_documentrelease` table **absent**; `current_effective_revision_id` column **absent** (verified via `information_schema`) |
| Test DB migrations | 0006 applied; unique index `one_revision_released_per_document` present; 0 release rows |
| `manage.py check` | 0 issues (exit 0) |
| `makemigrations --check --dry-run` | No changes (model ↔ migration consistent) |
| `sqlmigrate documents 0006` | Valid single-transaction SQL (BEGIN…COMMIT), FKs `DEFERRABLE INITIALLY DEFERRED`, unique constraint present |
| `check --deploy` (dev settings) | 5 warnings: W004 (HSTS), W008 (SSL redirect), W012 (session cookie secure), W016 (CSRF cookie secure), W018 (DEBUG) — all are dev-mode settings; `config/settings/prod.py` sets HSTS, `SECURE_SSL_REDIRECT`, `SESSION_COOKIE_SECURE`, `CSRF_COOKIE_SECURE`, `DEBUG=False` |
| Secrets | `.env` exists locally but is **untracked** (`git ls-files` shows no `.env`); `.env.example` contains placeholders only; `SECRET_KEY` requires env + ≥32 chars (`base.py:79-82`) |
| Storage | Controlled files under `DOCUMENT_STORAGE_ROOT`, `base_url=None`, UUID filenames; settings refuse to start if storage root is inside `MEDIA_ROOT`/`STATIC_ROOT` (`base.py:259-266`); no media-serving URL route exists (`config/urls.py`) |
| Middleware | `SecurityMiddleware`, `SessionMiddleware`, `CsrfViewMiddleware`, `XFrameOptionsMiddleware` present (`base.py:108-116`) |
| Environment quirk | Machine defines user-scope `DJANGO_SETTINGS_MODULE=config.settings`; `manage.py` normalizes the bare value to `config.settings.dev` (observed and confirmed harmless) |

---

## 4. Execution Log (all commands read-only)

| # | Command | Result |
|---|---------|--------|
| 1 | `manage.py test apps.documents apps.dashboard apps.accounts apps.departments -v 1 --keepdb` | **Ran 376 tests in 395.736s — OK** |
| 2 | `manage.py test apps.documents -v 1 --keepdb` | **Ran 268 tests in 294.471s — OK** |
| 3 | `manage.py test t63_release_view_probe -v 1 --keepdb` (external module) | **Ran 11 tests in 64.764s — OK** |
| 4 | Earlier probe iterations (same external module) | 10 tests/1 intentional-failure (discovery of F-1); 1 test OK (both defects isolated) |
| 5 | `manage.py check` | 0 issues, exit 0 |
| 6 | `manage.py makemigrations --check --dry-run` | No changes, exit 0 |
| 7 | `manage.py sqlmigrate documents 0006` | Valid SQL, exit 0 |
| 8 | `manage.py check --deploy` | 5 dev-mode warnings (see §3) |
| 9 | Read-only SQL probes of dev + test DB | Migration/schema state per §3 |
| 10 | Admin form construction probe (no DB write) | See F-6 evidence |
| 11 | `git status --porcelain` before/after | No source file changes; only audit log files added |

**Probe evidence output (verbatim):**

```
[PROBE-D] raised=NameError("name 'ReleaseRevisionForm' is not defined") status='n/a' release_rows=0 pointer=None
[PROBE-D2] success-message expression -> AttributeError("'DocumentRevision' object has no attribute 'previous_effective_revision'")
[PROBE-A] results=['ok', 'WorkflowStateError']        # concurrent release of the SAME revision
[PROBE-B] results=['ok', 'WorkflowStateError'] / ['ok','ok']  # concurrent release of two revisions, monotonicity held both runs
[PROBE-E] status=200 hint_for_real_manager=True release_link_rendered=False release_reason_shown=False
```

---

## 5. Findings — Confirmed Defects (all reproduced by execution or definitive query)

### F-1 (High) — The release HTTP endpoint returns HTTP 500 on every request
`apps/documents/views.py:738` calls `ReleaseRevisionForm(request.POST)`, but the import
block at `views.py:35-46` never imports it (`forms.py:598` defines it).

*Evidence:* authenticated POST to
`/documents/<pk>/revisions/<rev_pk>/release/` as a Document Controller (fully authorized)
raised `NameError: name 'ReleaseRevisionForm' is not defined`; Django logged
`Internal Server Error`; `DocumentRelease` rows = 0, pointer = `None` — the service was
never invoked. No test in the suite posts to this endpoint, so 376 passing tests do not
detect it.
*Impact:* the audited feature's only HTTP entry point is non-functional (fail-closed:
no data corruption, but complete loss of the control).
*Reproduction:* probe class `ReleaseViewSuccessPathProbe`.

### F-2 (Medium, latent) — Success path raises `AttributeError` after the release commits
`views.py:756-762` builds the success message from
`self.revision.previous_effective_revision…`. `DocumentRevision` has no such attribute
(verified dynamically: `hasattr` False; reverse relations are `effective_for`,
`releases`, `superseded_by` only — the field exists on `DocumentRelease`).

*Evidence:* executing the exact expression shape against a genuinely released revision
returned `AttributeError("'DocumentRevision' object has no attribute 'previous_effective_revision'")`.
*Impact:* once F-1 is fixed, every successful release would commit the transaction and
then crash with HTTP 500 — the user sees an error although state changed; a retry then
takes the `WorkflowStateError` redirect path. Inconsistent state perception plus a
broken audit message.
*Fix direction:* read `release_event.previous_effective_revision`.

### F-3 (High) — The release control never renders for any user
`DocumentDetailView` computes `can_manage = policies.is_document_manager(user)`
(`views.py:273`) but the context dictionary (`views.py:352-366`) never includes it;
no context processor supplies it (`base.py:124-127`). In
`templates/documents/document_detail.html:84` the gate
`{% if request.user.is_authenticated and can_manage %}` is therefore permanently false.

*Evidence:* `[PROBE-E] status=200 hint_for_real_manager=True release_link_rendered=False`
— a real Document Controller, viewing a document that **has** an effective revision,
received HTTP 200 with the "Only document managers can release revisions…" hint
(template lines 92-97) and **no** release link.
*Impact:* even with F-1 fixed, the feature is unreachable through the UI. Fail-closed,
but the feature does not exist for users.

### F-4 (Medium, latent) — Release link is doubly broken (URL arity, HTTP method, target)
`document_detail.html:86` renders
`{% url 'documents:release_revision' document.pk %}` while the route requires
`<int:pk>/revisions/<int:revision_pk>/release/` (`urls.py:55-59`).

*Evidence:* `reverse("documents:release_revision", args=[pk])` raises `NoReverseMatch`
(asserted by probe). The gate at line 83 only checks `document.current_effective_revision`
(already-released state) and picks no target revision; the control is an `<a href>` GET
navigation while `ReleaseRevisionView` implements `post()` only → 405 even with a
correct URL; and no `{% csrf_token %}` would be involved.
*Impact:* the moment F-3 is fixed, managers get HTTP 500 on the detail page; the UI
design (release an already-effective revision, via GET) is wrong independently.

### F-5 (Medium) — Release provenance is never displayed (silent template failure)
`document_detail.html:54-77` reads `released_at`, `released_by`, `reason` and
`previous_effective_revision` off `document.current_effective_revision` — a
`DocumentRevision`. None of these attributes exist there (all live on
`DocumentRelease`). Django templates fail silently, so the card permanently renders
"—" for Released/Released-by and "— (first effective revision)" for the previous
revision, regardless of how many release rows exist. Additionally, no view renders
`DocumentRelease` rows at all (`views.py` contains zero references) — release history is
visible only in Django admin. (Line 53 also has a `</dt>`/`</dd>` markup typo.)

*Evidence:* `[PROBE-E] release_reason_shown=False` while
`DocumentRelease.objects.filter(revision=rev).count() == 1` with a unique reason token.
*Impact:* in a regulated DMS, the document detail page misrepresents release audit data
(who released, when, why, superseded revision) as absent.

### F-6 (Medium) — Admin can repoint `current_effective_revision` without any release record
`DocumentAdmin` declares `readonly_fields = ("created_by", "created_at", "updated_at")`
(`admin.py:63`) — `current_effective_revision` is not among them, and the admin defines
no `fields`/`fieldsets`, so the FK is an editable select in the change form.

*Evidence (definitive, no DB write):*
```
Document admin form fields: ['document_number', 'title', 'description', 'category',
'department', 'owner', 'is_active', 'current_effective_revision']
current_effective_revision editable in admin form: True
```
*Impact:* a staff member in the System Administrator group (grants **all** permissions,
`provision_roles.py:23`) or any superuser can set the effective revision to any
arbitrary revision — bypassing SoD (owner/uploader/approver checks), the
accepted-review/approval preconditions and sequence monotonicity — and crucially
**without creating a `DocumentRelease` row**, silently breaking the
pointer ↔ history pairing invariant. This directly contradicts the documented design
"no administrator bypass for SoD" (`policies.py:481`) and "maintained by the release
service" (`models.py:582`). `DocumentRelease` itself is correctly protected
(§7, R10); the pointer it pairs with is not. No test covers this field.

### F-7 (Low) — Documentation contract mismatch in lock ordering
`services.py:764-767` documents release lock order as Document → Revision →
WorkflowTask rows "in ascending PK order (under the revision lock)", but the
implementation (`services.py:781-906`) never locks `WorkflowTask` rows — it reads them
plain (`services.py:807-838`). This is *functionally safe* because every task-mutating
service acquires the revision row lock first (verified: `services.py:611-612, 658-660,
731-733, 939-941, 1007-1009`), so the revision lock already serializes those reads.
The module docstring (`services.py:10-19`) also omits the Document-first order used by
`release_revision`/`add_revision`. Wrong documentation of a concurrency contract is a
maintainability hazard.

---

## 6. Test Verification (independent re-run)

| Run | Command | Discovered | Passed / Failed | Runtime |
|-----|---------|-----------|-----------------|---------|
| Full suite | `manage.py test apps.documents apps.dashboard apps.accounts apps.departments -v 1 --keepdb` | 376 | **376 OK, 0 failed** | 395.736s |
| `apps.documents` alone | `manage.py test apps.documents -v 1 --keepdb` | 268 | **268 OK, 0 failed** | 294.471s |
| Audit probes (external module) | `manage.py test t63_release_view_probe -v 1 --keepdb` | 11 | **11 OK** (1 view-path probe, 6 inherited workflow-concurrency tests, 3 new release-concurrency/SoD probes, 1 release-UI probe) | 64.764s |

All pre-existing test classes re-verified green, including
`ReleaseServiceRegressionTests`, `DocumentReleaseAdminProtectionTests`,
`DownloadAuthorizationTests`, `DocumentDownloadTests`, `TransactionTests`,
`LifecycleTests`, `WorkflowConcurrencyTestCase` and the workflow UI tests.

**Passing tests ≠ compliance:** the suite exercises `services.release_revision`
directly and the admin protections, but contains **zero** tests that (a) POST to the
release endpoint, (b) render the release UI, (c) touch
`Document.current_effective_revision` through admin, or (d) run concurrent release
calls (`grep "release"` in `test_workflow.py` → no matches). This gap is why F-1…F-6
survived a green suite.

---

## 7. Audit-Area Results

| # | Area | Result | Basis |
|---|------|--------|-------|
| 1 | **Authorization** | **Pass** | Every release/download path re-checks policy server-side (`views.py:713, 733, 778`; `services.py:866`); inactive users blocked at dispatch and policy layers (`views.py:60, 769`; `policies.py:492`); 404 on unauthorized download avoids existence disclosure |
| 2 | **Separation of duties** | **Pass (service layer) / Gap** | Service blocks document owner (`services.py:847`), uploader (`:853`), final approval actor (`:859`) and inactive users — before the policy check, so **no role bypasses it** (probe C: all three raise `WorkflowPermissionDenied`, 0 release rows). Gaps: review actor not blocked (P-1); admin bypass (F-6) |
| 3 | **Workflow integrity** | **Pass** | Release requires `IN_REVIEW` + accepted review **and** approval in the *current* cycle with a recorded `acted_by` (`services.py:801-844`), re-validated under locks; approval-accept deliberately does not release (`services.py:989`; `test_workflow_ui.py:1090`); reject/withdraw cancel active tasks and preserve cycle counters (`services.py:963-975, 1042-1054, 501-565`); reviewer ≠ approver per cycle (`services.py:188-194, 1020-1024`) |
| 4 | **Transaction atomicity** | **Pass** | Release event + pointer written in one `transaction.atomic()` (`services.py:892-903`); any pre-write failure leaves 0 rows (probe C, probe D); migration 0006 is a single BEGIN/COMMIT block |
| 5 | **Concurrency safety** | **Pass (evidence-based)** | Global lock order **Document → Revision → Task** is acyclic: release/add take Document then Revision (`services.py:374, 783, 786`); all workflow services take Revision then Task(s) in ascending PK (`services.py:64-69, 175-181`) and never take a Document lock — no cycle ⇒ no deadlock. Rechecks happen post-lock. Probes: same-revision double release → exactly `['ok', 'WorkflowStateError']`, 1 row; cross-revision → serialized, pointer always the highest released sequence (both observed orders). Existing `WorkflowConcurrencyTestCase` covers submit/complete/reassign (barrier + real row locks, PostgreSQL-only guard) |
| 6 | **Revision integrity** | **Pass** | Unique `(document, sequence)` and case-insensitive unique `(document, revision_label)` (`models.py:255-265`); sequence assigned under Document lock in `add_revision` (`services.py:374-380`); revision immutability of file fields enforced through admin read-only + upload service |
| 7 | **Release history integrity** | **Pass (model) / Gap (integration)** | `DocumentRelease`: `PROTECT` FKs on document/revision/user/previous, unique `one_revision_released_per_document`, append-only by admin (`admin.py:129-136`) and by code (only `objects.create` exists). Gaps: F-6 (pointer mutable without row), P-2 (no DB-level immutability), F-5 (history not surfaced to users) |
| 8 | **Download confidentiality** | **Pass** | Single download route (`urls.py:40-42`); fresh policy check per request; effective-only general access, otherwise active task-scoped participation (`policies.py:434-460`); 404 (not 403) on denial and missing file; `FileResponse` attachment + sanitized `safe_filename` + `X-Content-Type-Options: nosniff`, `application/octet-stream` (`views.py:793-800`); storage outside MEDIA/STATIC enforced at startup (`base.py:259-266`), `base_url=None`, UUID paths; no media-serving route (`config/urls.py`) |
| 9 | **Django admin restrictions** | **Partial** | `DocumentReleaseAdmin`: add/change/delete all denied, readonly fields, view-only (code + HTTP tests 9–12). `DocumentRevisionInline`: read-only, `can_delete=False`, no add. **But** F-6: `current_effective_revision` editable on `DocumentAdmin` |
| 10 | **Database consistency** | **Pass (schema) / Ops pending** | Model ↔ migration consistent (`makemigrations --check`: no changes; `sqlmigrate` valid); FK chain `PROTECT`; unique constraints present in test DB; pointer nullable. **P-4:** 0006 not deployed to the development DB |

---

## 8. Workflow Integration Invariants (Phase F, R1–R10)

| # | Invariant | Verified |
|---|-----------|----------|
| R1 | Approval acceptance alone never releases or makes effective | ✔ `services.py:989`, `test_workflow_ui.py:1090`, `tests.py:2259` |
| R2 | Release requires accepted review **and** approval in the current cycle | ✔ `services.py:806-844` (+ probe setup) |
| R3 | Release never mutates workflow tasks or cycle counters | ✔ `services.py:781-906` writes only `DocumentRelease` + pointer |
| R4 | Rejection/withdrawal cancel all active tasks, keep history rows | ✔ `services.py:172-185, 963-975, 1042-1054, 501-565` |
| R5 | Exactly one cycle increment per successful submission | ✔ `services.py:474-476`; `test_two_simultaneous_submissions_produce_one_cycle` |
| R6 | Reviewer ≠ approver within a cycle | ✔ `services.py:188-194, 1020-1024` |
| R7 | Only the effective revision is generally downloadable; others require active task scope | ✔ `policies.py:434-460`, download tests |
| R8 | A superseded revision loses general download access | ✔ `tests.py:2245` (test_15) |
| R9 | Release sequence strictly increases (no downgrade, no duplicate) | ✔ `services.py:877-886`, probe B (both orders), DB unique constraint |
| R10 | Release history append-only; admin read-only | ✔ model + `admin.py:129-136` + tests 9–12 — **except F-6 on the paired pointer** |

---

## 9. Proposed Corrective Tasks (no code changed in this audit)

**Task 6.3.1 — Release path corrections (all findings above)**
1. Import `ReleaseRevisionForm` (F-1).
2. Build the success message from `release_event.previous_effective_revision` (F-2).
3. Add `can_release`/`can_manage` to the document-detail context; replace the release
   control with a real `<form method="post">` + `{% csrf_token %}` that targets
   `<document.pk>, <revision.pk>` of an approved-but-unreleased revision (F-3, F-4).
4. Render the effective-revision card from the `DocumentRelease` row
   (`document.releases.first()` / release event), fixing Released/By/Reason/Previous
   (F-5), plus the `</dt>` typo.
5. Protect the pointer: add `current_effective_revision` to
   `DocumentAdmin.readonly_fields` (or exclude it) and/or guard `save_model` to reject
   changes without a service-created release event (F-6).
6. Correct both lock-order docstrings (F-7); remove the redundant `released_at=`
   kwarg (auto_now_add ignores it).

**Task 6.3.2 — Regression tests (close the coverage gap that hid F-1…F-6)**
- HTTP release happy path + full authorization/SoD matrix (403/404/redirect/200).
- Document-detail assertions: release control presence/absence per role, metadata card
  content after a real release.
- Admin test: `current_effective_revision` is not editable through
  `/admin/documents/document/<id>/change/`.
- In-repo `TransactionTestCase` release-concurrency tests (same-revision and
  cross-revision), mirroring this audit's probes A/B.

**Task 6.3.3 — Deployment:** apply migration `0006` to the development database after
review (P-4); verify `documents_documentrelease` + pointer column; re-run `check --deploy`
under `config.settings.prod` in a properly configured environment (P-5).

**Requirement clarifications (non-blocking):** P-1 (should the accepted review actor be
SoD-blocked?), P-2 (optional DB-level trigger/`REVOKE UPDATE/DELETE` for
`documents_documentrelease`), P-6 (housekeeping of stray debug scripts — left untouched
per instructions).

---

## 10. Unverifiable / Out of Scope

- **U-1:** `config.settings.prod` runtime validation — requires a production
  environment (mandatory env vars); static review only.
- **U-2:** Regulatory compliance (21 CFR Part 11 / GxP / ALCOA) — passing tests are not
  evidence of compliance; requires a formal validation process beyond this audit.
- **U-3:** Multi-host deployment behavior — concurrency probes used threads with real
  PostgreSQL row locks on one host; this is strong but not identical to a distributed
  deployment.
- **U-4:** Production data history — no production dataset exists (dev DB has 0 release
  rows; repo has no commits).
- **U-5:** `.env` contents were deliberately not examined (secrecy); only
  `.env.example` (placeholders) and tracked-file state were reviewed.

---

## 11. Verdict

# ❌ REJECT

**Reason:** confirmed, reproducible defects make the release feature non-operable
end-to-end (F-1 endpoint 500, F-3 control never rendered), corrupt its success path
once the first blocker is removed (F-2), misrepresent its audit metadata to users
(F-5), and allow the effective-state pointer to be altered outside the service with no
history record (F-6). These are integrity and functional-integrity failures at the core
of the audited feature, not minor findings.

**What is accepted as sound (carries forward):** the release service layer
(authorization, SoD, preconditions, atomicity, monotonicity), lock ordering and
concurrency behavior, revision and release-table DB constraints, `DocumentRelease`
admin protection, and download confidentiality.

**Next step:** implement Task 6.3.1 + 6.3.2 as a separate correction task, apply
migration 0006 (6.3.3), then re-audit this report's findings as a targeted
re-verification.

---

*Prepared by the independent Task 6.3 audit pass — read-only; all evidence reproducible
from the commands in §4.*
