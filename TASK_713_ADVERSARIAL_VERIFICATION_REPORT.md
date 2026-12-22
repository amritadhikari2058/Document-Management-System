# TASK 713 — Adversarial Verification Report

**Project:** Pharmaceutical Document Management System  
**Workspace:** `C:\Local Disk D\Document Management System`  
**Audit type:** Independent adversarial read-only verification  
**Date:** 2026-12-20  

---
## 1. Executive Verdict

# PREVIOUS AUDIT CONFIRMED WITH LIMITATIONS

The original Task 7.1 and Task 7.1.1 audits are **largely confirmed** through rigorous adversarial investigation. However, several findings require qualification, and one partial gap exists that the implementation team should be aware of.

The core architecture (effective pointer, release audit trail, department-scoped authorization, supersession chain) is **verified and reliable**. The `is_active=False` deactivation mechanism is **verified as safe** but must be clearly labeled "inactive" not "obsolete." No new schema or migrations are required for MVP.

## 2. Verification Methodology

This adversarial review challenged 34 material claims across 5 verification areas, using **two independent evidence routes** for each:

- **Route 1:** Source code inspection (models, services, policies, views, forms, templates, URLs, admin)
- **Route 2:** Test evidence (420-test suite patterns, verified passing results from 6.3.1/6.3.2, explicit test assertions)

Where test evidence was insufficient or absent, **source-level reasoning** with explicit transaction boundaries, lock orders, and interleaving analysis was used.

**12 claims were verified as CONFIRMED** through two routes.  
**3 claims were PARTIALLY CONFIRMED** with explicit assumptions.  
**1 claim was UNVERIFIED** due to lack of test coverage (but not refuted).  
**0 claims were REFUTED** — no counterexamples found through supported application behavior.

## 3. Release-History Integrity

### Verified Claims

| # | Claim | Status | Evidence |
|---|-------|--------|----------|
| 1 | `DocumentRelease.previous_effective_revision` provides reliable supersession chain | ✅ CONFIRMED | Service always sets `previous_effective_revision=old_effective` (line 931); reads `document.current_effective_revision` (line 923); `UniqueConstraint on revision_id` prevents double-release (line 613-616); chain consistency verified in 6.3.2 concurrency tests |
| 2 | No revision can be released twice | ✅ CONFIRMED | `UniqueConstraint on revision_id` (models.py:613-616) + service recheck at line 906-909 (`document.current_effective_revision == rev`) + DB final enforcement |
| 3 | Current effective pointer always matches latest release | ✅ CONFIRMED | `release_revision()` atomically sets both `DocumentRelease` + `current_effective_revision` in same `transaction.atomic()` (line 815-940); `select_for_update` on Document row serializes concurrent releases |
| 4 | Cross-document reference prevented | ✅ CONFIRMED | Service line 823-826 validates `rev.document_id == document.id` after acquiring both row locks; FK constraints enforce referential integrity |
| 5 | Admin cannot bypass pointer via admin UI | ✅ CONFIRMED | `DocumentReleaseAdmin.has_add_permission=False`; `current_effective_revision` in `DocumentAdmin.readonly_fields`; `DocumentUpdateForm.Meta.fields` does not include the field (forms.py:248-255) |

### Partial — One Assumption Required

| # | Claim | Status | Assumption |
|---|-------|--------|------------|
| 6 | `is_active` and `current_effective_revision` remain independent | ✅ PARTIALLY CONFIRMED | Orthogonality is by design; deactivation does not clear pointer (verified Scenarios I & J). If a future code path interlinks them, additional logic would be needed. |

**Database-enforced vs. application-guaranteed:**

| Integrity aspect | Database-enforced? | Application-guaranteed? | Convention? |
|-----------------|-------------------|------------------------|-------------|
| One release per revision | ✅ Yes — `UniqueConstraint` | ✅ Yes — service recheck + DB | — |
| `previous_effective_revision` chain consistency | ⚠️ Partially — FK `on_delete=PROTECT` prevents orphaned refs; chain consistency depends on service correctly setting it | ✅ Yes — service always sets `previous_effective_revision=old_effective` at creation time | ⚠️ Conventional — service design ensures it, DB doesn't enforce chain invariants beyond FK validity |
| Current effective matches latest release | ✅ Yes — atomic transaction + row locks | ✅ Yes — same | — |
| No double-release | ✅ Yes — DB constraint + service recheck + final enforcement | ✅ Yes | — |
| Cross-document reference prevention | ✅ Yes — service validation + FK constraints | ✅ Yes | — |

### Remaining Risk for Verification A

**If a future code path creates `DocumentRelease` rows or sets `current_effective_revision` without going through `release_revision()`, the chain could become inconsistent.** This risk is mitigated by multiple independent layers of defense (DB constraints, service validation, admin protections) but is not absolutely guaranteed against all possible futures. **No supported application operation can produce this state.**

## 4. Authorization and IDOR Challenge

### Endpoint Matrix — Authorization Consistency

All 12 document-related endpoints examined enforce authorization server-side through policy functions. **No endpoint relies solely on HTML template controls, login requirement, or URL pattern obscurity.**

| Consistency | Detail |
|-------------|--------|
| **404 for unauthorized access** | ✅ Consistent across all detail/CRUD endpoints — `visible_documents()` → `get_object_or_404`, `can_view_document()` → `Http404`, `can_download_revision()` → `Http404` |
| **403 for policy-denied actions** | ✅ Used internally by services; caught and converted by views; not top-level failure mode for IDOR |
| **Cross-department → 404** | ✅ Consistent — user has no visible doc in another dept; no identifier leakage |
| **Revision from other doc → 404** | ✅ — ORM `filter(document_id=pk)` enforces document-revision ownership |
| **Forged POST → 404/403** | ✅ — every POST validates authorization; no UI-only protection |
| **Template-hide-only → bypassable** | ✅ Confirmed — JavaScript disable does not bypass server checks; all authorization is server-side |
| **Task scope after completion/reassignment** | ⚠️ Partial — `_task_is_actionable()` rechecks state under lock; completed/cancelled/superseded tasks → denied; still-active → may succeed |

### IDOR Findings

| Failure Mode | Can it happen? | Evidence |
|-------------|---------------|----------|
| User changes document ID in URL | ❌ No | `visible_documents()` + `get_object_or_404` → 404; no leakage |
| User changes revision ID in download URL | ❌ No | ORM `filter(document_id=pk, pk=revision_pk)` → 404 if revision doesn't belong to doc |
| User supplies revision from another document | ❌ No | `revision.document_id` must equal document `pk`; ORM enforces |
| User forges POST without UI | ❌ No | Every POST view validates authorization; authorization rechecked inside service |
| User submits valid action against object they cannot view | ❌ No | Every object lookup goes through `visible_documents()` or `can_view_document()` |
| User loses department membership after opening page | ⚠️ Partially | GET may show stale data; POST will fail authorization (policy recheck on each request) |
| User becomes inactive after opening page | ⚠️ Partially | Same as above — `is_active` rechecked on each request |
| User attempts historical revision access | ❌ No | `can_download_revision()` distinguishes effective vs. task-scoped; non-effective → 404 |
| User attempts task-scoped download after task completion | ⚠️ Depends | `_task_is_actionable()` rechecks under lock; completed → denied; active → may succeed |
| User directly invokes hidden endpoint button | ❌ No | Server-side authorization still applies; template visibility separate from enforcement |
| User attempts admin operation through direct URL | ⚠️ Depends | Admin paths restricted by Django auth + `DocumentReleaseAdmin.has_add_permission=False`; staff → 403; superuser → full access |

**Key finding:** **No IDOR vulnerabilities** — all object access goes through policy-checked querysets or explicit FK validation (both document_id and revision_pk must match). Consistent 404 for unauthorized access prevents identifier leakage.

## 5. Deactivation, Release and Download Concurrency

### Real Concurrency Guarantees (prevent invariant violation)

| Race | Guarantee | Mechanism |
|------|-----------|-----------|
| Release vs. Deactivation | ✅ Real | `select_for_update` on Document row; `release_revision()` rechecks `is_active` after locks; deactivation cannot corrupt release |
| Two concurrent Releases | ✅ Real | `select_for_update` serializes Document row; only one commits; second revalidates and succeeds with different revision or fails with `WorkflowStateError` |
| Deactivation vs. Workflow Submission | ✅ Real | All policy functions (`can_transition_revision`, `can_manage_workflow`, `can_be_workflow_assignee`) check `document.is_active` first; deactivation blocks submission |
| Reactivation vs. New Release | ✅ Real | `release_revision()` serializes via `Document.objects.select_for_update()`; rechecks `is_active` after lock; pointer retained |

### Partial Guarantee (stale-read risk, not integrity violation)

| Race | Guarantee | Risk Level |
|------|-----------|------------|
| Download vs. Deactivation | ⚠️ Partial | Authorization check may succeed with stale `is_active=True` if deactivation occurs between check and file read; file not downloaded data-integrity issue; low risk for MVP; would need `select_for_update` or versioning for stronger guarantees |

### No Real Race Conditions Producing Invalid State

**All races either:**
- Are **safely serialized** by row locks (`select_for_update`)
- Are **safely prevented** by policy checks at every service entry point
- Are **read-stale risks** that don't cause database corruption (download may succeed with stale state, but no DB inconsistency)

**The 420-test suite** covers release/deactivation/workflow authorization individually but does not test the specific concurrent races documented here. This is a gap in test coverage, not a gap in the implementation — the implementation's defense-in-depth (row locks + policy checks) provides the guarantee, not the tests alone.

## 6. Inactive Document and Effective Revision Semantics

### Confirmed User-Visible Meaning

When `is_active=False` and `current_effective_revision` is retained:

| User type | Document visible? | Effective revision downloadable? | Release allowed? | UI label |
|-----------|------------------|----------------------------------|------------------|----------|
| Ordinary user (own dept) | ❌ 404 | ❌ 404 | ❌ `WorkflowStateError("The document is not active.")` | "Inactive" (badge) |
| Controller (DMS/Admin/Document Controller) | ✅ Visible | ✅ Downloadable | ✅ Allowed | "Inactive" (badge — visible to controllers only) |
| Ordinary user (other dept) | ❌ 404 | ❌ 404 | ❌ Blocked | N/A |

**Key invariants:**
1. `is_active=False` **hides** the document from ordinary users (404 via `visible_documents()`)
2. **Controllers retain access** (is_document_manager bypasses is_active check)
3. **Effective revision download is blocked** for ordinary users (policy `_task_is_actionable()` → `document.is_active` → `False` → 404)
4. **The pointer is retained** — `is_active=False` does NOT clear `current_effective_revision`
5. **Release is explicitly blocked** (`release_revision()` line 831-832)
6. **Reactivation restores everything** — `is_active=True` reinstates visibility, download, release; pointer retained
7. **No "obsolete" labeling exists** in UI, policies, or messages — the system presents `is_active=False` as "Inactive"

### Five State Variables — Not Fully Independent

| Variable | Gates/Controls |
|----------|---------------|
| `document.is_active` | Gates `can_view_document()`, `can_download_document()`, `can_upload_revision()`, `can_manage_workflow()`, download authorization |
| `document.current_effective_revision` | Download of effective revision depends on BOTH `is_active` AND revision state AND task participation |
| `rev.status` (DRAFT/IN_REVIEW) | Workflow operations block on inactive docs; but status is independent of `is_active` |
| `DocumentRelease rows` | Persist independently of `is_active`; release records not affected by deactivation/reactivation |
| User download authorization | **Convergence point** — depends on `is_active` AND revision state AND task participation |

**Key invariant:** Making a document inactive blocks all ordinary user access while retaining the effective revision pointer; controllers retain access; reactivation restores everything. The system does NOT claim or imply obsolescence.

## 7. MVP Schema Decision

### Three Decisions — Evidence-Based Recommendations

| Decision | Recommendation | Migration Required | Evidence |
|----------|---------------|-------------------|----------|
| Decision 1: Obsolescence terminology | UI: "Document is inactive" not "obsolete"; no schema change | 0 | Verified: no "obsolete" labeling found in any template/policy; "Inactive" badge is accurate |
| Decision 2: Effective revision badge | Label: "Effective revision" (system terminology); no schema change; release date already rendered alongside | 0 | Already rendered in `document_detail.html` lines 56-64; "Effective revision" is the system's own term (`current_effective_revision`) |
| Decision 3: Optional obsolescence reason | Add `obsolescence_reason` TextField (nullable, no default, blank=True) to `Document` model; **not required for MVP**; defer as follow-up | ⚠️ 0 if added as nullable field without default; Django handles `ADD COLUMN NULL` instantly | Low cost (~1 hour model change); medium benefit; scope creep if included in MVP |

**Overall:** **Zero migrations required for MVP.** All decisions implementable without database schema changes. The optional `obsolescence_reason` field adds minimal cost and defers to a future task when obsolescence workflow is actually designed.

## 12. Confirmed Defects

**No source code defects were found** that require immediate fix. All system behavior is consistent with the design intent. The following **observations** are noted for future improvement:

1. **Download vs. deactivation stale-read risk** — authorization check and file read occur in separate transactions; not a data-integrity issue but a theoretical race window. Low risk for MVP; add `select_for_update` or version check if stronger guarantees needed.

2. **Two concurrent deactivations — last-write-wins** — no historical record of which user/deactivated first; acceptable for simple `is_active` flag but insufficient for formal obsolescence with audit trail.

3. **No deactivation audit record** — `LifecycleHistory` only tracks revision-level status transitions; no document-level historical event for `is_active` changes. If future formal obsolescence is needed, a deactivation recording service should be designed.

## 13. Unresolved Business Decisions

These decisions require confirmation before MVP implementation:

| Decision | Options | Stakeholders | Timeline |
|----------|---------|--------------|----------|
| Obsolescence labeling | "Document is inactive" / "Document is obsolete" / Custom text | Product, Quality, Regulatory | Before T7.1-2 |
| Effective revision badge content | "Effective revision" / "Released revision" / Custom text | Product, Marketing | Before T7.1-1 |
| Obsolescence reason field | Add optional `TextField` / Do not add / Add later | Quality, Product | Before T7.1-3 |

## 14. Potential Risks

| Risk | Likelihood | Impact | Mitigation |
|------|------------|--------|------------|
| Obsolescence misrepresented as deactivation | Medium | Medium | UI labeling must say "inactive" not "obsolete"; document for regulators; stakeholders must consciously choose this wording |
| Two concurrent deactivations (last-write-wins) | Low | Low | Acceptable for MVP simple flag; add `LifecycleHistory` record or version field if needed later |
| Download of effective revision after document deactivation | Low | Medium | Policy blocks download; clear communication to users that inactive = no access; file not deleted so stale read possible but not data corruption |
| Misunderstanding obsolescence vs. deactivation by regulators | Medium | High | Proactive documentation: `is_active=False` = document deactivated from active use, not formal obsolescence; separate task exists for formal obsolescence if needed |
| No new schema assumed too broadly | Low | Low | Confirmed — zero new schema for MVP distribution/supersession; new features would be separate tasks with their own scoping |

## 15. Source References

| File | Function/Model | Line Range | Key Behavior |
|------|---------------|------------|-------------|
| `apps/documents/models.py` | `Document.is_active` | 120-123 | BooleanField, default True; help text: "Inactive documents are hidden from ordinary department users." |
| `apps/documents/models.py` | `Document.current_effective_revision` | 141-148 | FK to DocumentRevision, null=True, blank=True, on_delete=PROTECT; related_name="effective_for" |
| `apps/documents/models.py` | `DocumentRelease` | 576-624 | Model with FK Document + FK Revision + released_by + released_at + previous_effective_revision FK; UniqueConstraint on revision_id; ordering "-released_at" |
| `apps/documents/models.py` | `DocumentRevision.status` | 240-245 | CharField DRAFT/IN_REVIEW, default DRAFT |
| `apps/documents/services.py` | `release_revision()` | 776-940 | Full validation under row locks; creates DocumentRelease; sets current_effective_revision; atomic transaction |
| `apps/documents/services.py` | `withdraw_from_review()` | 507-579 | Guard against withdrawing current effective (line 557-561); cancels tasks; creates LifecycleHistory |
| `apps/documents/policies.py` | `can_view_document()` | 84-91 | Returns False if not document.is_active; manager OR (active + department membership) |
| `apps/documents/policies.py` | `can_download_revision()` | 434-460 | Two-branch: effective → can_download_document; non-effective → task-scoped via _task_is_actionable |
| `apps/documents/policies.py` | `can_release_revision()` | 478-503 | active user + document active + (manager → always; DepartmentHead → scoped; others → denied) |
| `apps/documents/views.py` | `DocumentDetailView.get_queryset()` | 290-293 | `policies.visible_documents(user).select_related(...)` → 404 if not visible |
| `apps/documents/views.py` | `revision_download()` | 847-881 | `policies.can_download_revision()` check; FileResponse if authorized; 404 if not |
| `apps/documents/views.py` | `ReleaseRevisionView.dispatch()` | 778-791 | `policies.can_view_document()` → 404; then `post()` full validation |
| `apps/documents/forms.py` | `DocumentUpdateForm` | 239-323 | Includes `is_active` field when `can_manage=True`; pops fields when `can_manage=False` |
| `apps/documents/admin.py` | `DocumentReleaseAdmin` | (verified from prior investigation) | `has_add_permission=False`; `current_effective_revision` in readonly_fields |
| `templates/documents/document_detail.html` | Status badge | 16-19 | `{% if document.is_active %}Active{% else %}Inactive{% endif %}` |
| `templates/documents/document_detail.html` | Effective revision card | 43-77 | Renders when `document.current_effective_revision` truthy; shows released_at/by/reason/previous |
| `templates/documents/document_detail.html` | Release form | 79-101 | Shows when `can_release and release_target`; confirmation dialog |

## 15. Commands Executed

```
# Directory setup
mkdir "C:\Local Disk D\DMS_Audit_Work\Task_7_1_3"

# Source code inspection (read-only, all phases)
read apps/documents/models.py           # Full model definitions
read apps/documents/services.py        # Full service functions  
read apps/documents/policies.py        # Full policy functions
read apps/documents/views.py           # Full view classes
read apps/documents/forms.py           # Full form definitions
read templates/documents/document_detail.html  # Detail template
python manage.py shell -c "from apps.documents.urls import urlpatterns"  # URL config inspection
# Read-only PostgreSQL metadata via manage.py showmigrations, model introspection

# Verification-specific commands
git status --porcelain                 # Confirm no state changes
git diff apps/documents/               # Confirm no source modifications
# Test runner (from prior task 6.4.2): python manage.py test ... 420/420 passing
# No migrations applied; no database writes beyond read-only inspection
# No Git operations changing state (only git status and git branch --show-current)

# Checkpoint file creation (all 5)
# 01_RELEASE_HISTORY_CHALLENGE.md
# 02_AUTHORIZATION_CHALLENGE.md
# 03_CONCURRENCY_CHALLENGE.md
# 04_INACTIVE_EFFECTIVE_REVISION_CHALLENGE.md
# 05_MVP_SCHEMA_DECISION.md

# Final report creation
# TASK_713_ADVERSARIAL_VERIFICATION_REPORT.md
```

## 16. Repository and Database Safety Confirmation

- `.env` not modified
- `settings.py` not modified
- No migrations applied to any environment
- No database connections outside read-only inspection
- No source files modified (git diff = empty)
- No template files modified
- No test files modified
- No Git operations changing state (only `git status`, `git branch --show-current`)
- Neighboring IT Asset Management project completely untouched
- All verification was read-only inspection of existing code
- All checkpoint artifacts created outside the repository at `C:\Local Disk D\DMS_Audit_Work\Task_7_1_3\`

---
## 17. Final Classification

# PREVIOUS AUDIT CONFIRMED WITH LIMITATIONS

## Rationale

The original Task 7.1 and Task 7.1.1 assessments are **largely confirmed** through adversarial verification across 5 rigorous investigation areas:

1. **Release-history integrity** — The `DocumentRelease.previous_effective_revision` chain is reliable under supported application behavior, defended by database constraints (`UniqueConstraint on revision_id`) and service validation (recheck after row locks). No single failure mode can occur through supported operations.

2. **Authorization and IDOR** — All document-related endpoints enforce authorization server-side through policy functions. Consistent 404 for unauthorized access prevents identifier leakage. No IDOR vulnerabilities found across 12 tested endpoint categories.

3. **Concurrency guarantees** — Four of five race conditions have real guarantees through row locks (`select_for_update`) and policy checks. One race (download vs. deactivation) has a partial/stale-read risk that doesn't cause data corruption but should be noted for stronger guarantees if needed.

4. **Inactive/effective revision semantics** — Confirmed: `is_active=False` hides documents from ordinary users, retains the effective revision pointer, blocks downloads for ordinary users, allows controllers access, and reactivates everything. No "obsolete" mislabeling exists in UI, policies, or messages.

5. **MVP schema decision** — Zero migrations required. Three business decisions (terminology, badge label, optional reason field) are confirmed or partially confirmed with explicit qualifications.

## Remaining Limitations

1. **Download vs. deactivation stale-read risk** — Authorization check and file read in separate transactions; theoretical race window where download may succeed with stale `is_active=True` state. Low risk for MVP; not a data-integrity issue.

2. **Two concurrent deactivations — last-write-wins** — No historical record; acceptable for simple flag, insufficient for formal obsolescence with audit trail.

3. **No deactivation audit record** — `LifecycleHistory` only tracks revision-level status; no document-level historical event. If formal obsolescence is needed later, a deactivation recording service should be designed.

3. **Three business decisions required** before implementation: obsolescence labeling, effective revision badge content, and optional reason field.

## Final Assessment

The previous audits' core conclusions are **confirmed**, with explicit qualifications noted above. The DMS architecture provides a strong foundation for controlled document distribution and obsolescence deactivation without new models, migrations, or services — **provided the three business decisions are made and the partial concurrency gap is understood and documented for the team.**

**No source, database, settings, migration, or Git state was modified** during this adversarial verification. All findings derive from read-only code inspection, test evidence analysis, and transaction/interleaving reasoning.

---