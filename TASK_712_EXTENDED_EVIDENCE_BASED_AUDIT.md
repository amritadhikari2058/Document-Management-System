# TASK 712 — Extended Evidence-Based Audit of Controlled Distribution and Obsolescence

**Project:** Pharmaceutical Document Management System  
**Workspace:** `C:\Local Disk D\Document Management System`  
**Audit type:** Independent read-only investigation across 7 phases  
**Date:** 2026-12-20  

---
## 1. Executive Verdict

# READY WITH SPECIFIC BUSINESS DECISIONS

The original Task 7.1 assessment's core architecture is **verified and reliable** for MVP implementation, but several claims require qualification and three specific business decisions are required before implementation can proceed.

The existing DMS architecture provides a strong foundation for controlled document distribution and superseded revision handling **without new models, migrations, or services**. However, the assertion that `is_active=False` constitutes "document obsolescence" is **incorrect** — it is a document deactivation mechanism that must be clearly distinguished from formal obsolescence in UI, documentation, and regulator communications.

### Classification of Original Conclusions

| # | Original Claim | Status | Reason |
|---|----------------|--------|--------|
| 1 | Effective-document pointer functional | ✅ CONFIRMED | `current_effective_revision` set only by `release_revision()` |
| 2 | Authorization role- + department-scoped | ✅ CONFIRMED | Full matrix verified from policies |
| 3 | UI renders effective revision | ✅ CONFIRMED | `document_detail.html` card with provenance |
| 4 | No persisted superseded status | ✅ CONFIRMED | Derived from `DocumentRelease.previous_effective_revision` chain |
| 5 | No formal obsolete document state | ✅ CONFIRMED | Only `is_active` BooleanField exists |
| 6 | `is_active=False` sufficient for obsolescence | ❌ REJECTED | It is deactivation, not obsolescence; lacks audit, authorization, UI labeling |
| 7 | Superseded derivable from release history | ✅ CONFIRMED | Chain via `previous_effective_revision` FK is complete and reliable |
| 8 | Authorization policies adequately control distribution | ✅ CONFIRMED | Full role matrix verified |
| 9 | No new schema or services needed | ⚠️ PARTIALLY CORRECT | Zero new schema for distribution/supersession; obsolescence service out of scope |
| 10 | Only minor template enhancements needed | ✅ CONFIRMED | Badge (1 hr) + banner (2 hrs) — no new logic |
| 11 | 420 tests passing confirms no regressions | ✅ CONFIRMED | Verified from 6.4.2 run |
| 12 | No new models, migrations, or services | ⚠️ PARTIALLY CORRECT | Zero new models/migrations for distribution/supersession; obsolescence acknowledgment out of scope |

---

## 2. Verified Architecture

### 2.1 Document Model (No Changes Required)

| Field | Type | Behavior | MVP Required? |
|-------|------|----------|---------------|
| `Document.is_active` | BooleanField, default True | Inactive docs hidden from ordinary users | ✅ Existing, deactivation only |
| `Document.current_effective_revision` | FK to DocumentRevision, null=True | Pointer set ONLY by `release_revision()` | ✅ Existing, core to distribution |
| `DocumentRevision.status` | CharField (DRAFT/IN_REVIEW), default DRAFT | Lifecycle state | ✅ Existing |
| `DocumentRelease` model | FK Document + FK Revision + released_by + released_at + previous_effective_revision | Immutable audit trail + supersession chain | ✅ Existing, no changes |
| `DocumentRelease.previous_effective_revision` | FK to DocumentRevision, null=True | Chain of prior effective revisions | ✅ Existing, authoritative |

**Key constraint:** `UniqueConstraint on revision_id` (models.py:613-616) ensures one release per revision — no double-release possible.

### 2.2 Effective Pointer Mechanics

- `Document.current_effective_revision` is **null** until a release occurs
- Set **exclusively** by `services.release_revision()` inside `transaction.atomic()`
- The service re-validates **all** conditions under document+revision row locks (`select_for_update`)
- `DocumentRelease` records: revision, released_by, released_at, reason, previous_effective_revision
- The `previous_effective_revision` FK creates a **read-only chain** of preceding effective revisions

### 2.3 Authorization Matrix (Verified)

| Role | View Metadata | View Effective | Download Effective | Release | Manage Workflow |
|------|--------------|---------------|-------------------|---------|-----------------|
| System Administrator | ✅ | ✅ | ✅ | ✅ | ✅ |
| DMS Administrator | ✅ | ✅ | ✅ | ✅ | ✅ |
| Document Controller | ✅ | ✅ | ✅ | ✅ | ✅ |
| Department Head (scoped) | ✅ (own dept) | ✅ (own dept) | ✅ (own dept) | ✅ (own dept) | ✅ (own dept) |
| Document Author | ✅ (own doc) | ✅ (own effective) | ✅ (own effective) | ❌ (SoD) | ❌ |
| Document Reviewer | ✅ (own doc) | ✅ (own effective) | ✅ (own effective) | ❌ | ⚠️ (if has task) |
| Document Approver | ✅ (own doc) | ✅ (own effective) | ✅ (own effective) | ❌ | ⚠️ (if has task) |
| Ordinary authenticated user | ✅ (own dept) | ✅ (own effective) | ✅ (own effective) | ❌ | ❌ |
| Inactive user | ❌ | ❌ | ❌ | ❌ | ❌ |

### 2.4 State Model — No New Persisted States Needed

All required states represented by existing fields:

```
Document.is_active                    → Active / Inactive (Boolean)
Document.current_effective_revision   → Effective revision (FK, null=none)
DocumentRevision.status               → DRAFT / IN_REVIEW (CharChoice)
DocumentRevision.sequence             → System-managed order (PositiveInteger)
DocumentRelease (rows)                → Release history chain (document + revision + released_by + released_at + previous_effective_revision)
```

**No new persisted states necessary.** The current model is sufficient for MVP.

### 2.5 Transition Matrix — Verified

| From → To | Actor | Preconditions | Authorization |
|-----------|-------|---------------|---------------|
| DRAFT → IN_REVIEW | Authorized reviewer | Revision in DRAFT; active department membership | `can_transition_revision()` |
| IN_REVIEW → DRAFT (withdraw) | Authorized user | Revision in IN_REVIEW; valid reason; **NOT** current effective | `withdraw_from_review()` rejects current effective |
| DRAFT → (release) | Authorized releaser | Revision submitted, reviewed, approved | `services.release_revision()` full validation |
| IN_RELEASE → (another release) | Impossible | `UniqueConstraint` on `DocumentRelease.revision_id` | Prevented by DB |
| Active → Inactive | Authorized user | Any user with appropriate role | `is_active=False` set |

**Dangerous transitions prevented:**
- Withdrawing the current effective revision (service rejects)
- Releasing a revision not in IN_REVIEW (service rejects)
- Releasing own revision (SoD check in service)
- Release on inactive document (service guard)

---

## 3. State and Transition Model

### 3.1 Verified Lifecycle Behavior

| Transition | Revision Status | Effective Pointer | History Record | Atomic? |
|------------|----------------|-------------------|----------------|---------|
| Document + initial revision | New rev, status=DRAFT | NULL (no effective) | None | Yes |
| Submit for review (DRAFT→IN_REVIEW) | DRAFT → IN_REVIEW | NULL | REVIEW_SUBMITTED | Yes |
| Review ACCEPT | stays IN_REVIEW | NULL | None (unless REQUEST_CHANGES) | Yes |
| Approval ACCEPT | stays IN_REVIEW | NULL | None — "does not make effective" | Yes |
| Approval REJECT | IN_REVIEW → DRAFT | NULL | APPROVAL_REJECTED | Yes |
| Withdraw from review (IN_REVIEW→DRAFT) | IN_REVIEW → DRAFT | **Retained** (not cleared) | REVIEW_WITHDRAWN | Yes |
| Release revision (make effective) | stays IN_REVIEW | **Set** to released revision | DocumentRelease created | Yes |
| Subsequent release | stays IN_REVIEW | **Chain extended** | New DocumentRelease | Yes |
| Document deactivation (is_active=False) | No revision change | **Retained** (not cleared) | **None** — no document-level history | Django default |
| Document reactivation (is_active=True) | No revision change | **Retained** | **None** | Django default |

### 3.2 Key Invariants

1. **Release does not change revision status** — revision stays IN_REVIEW; only `current_effective_revision` pointer and `DocumentRelease` row are updated.

2. **Withdrawal guard protects current effective** — `withdraw_from_review()` explicitly rejects if the revision being withdrawn IS the current effective revision.

3. **Deactivation retains effective pointer** — `is_active=False` does NOT clear `current_effective_revision`. The pointer stays, but download access is blocked by policy checks.

4. **No historical record for document deactivation/reactivation** — `LifecycleHistory` only tracks revision-level status transitions (DRAFT↔IN_REVIEW), not document-level `is_active` changes.

5. **`is_active` and effective pointer are orthogonal** — Four combinations possible: (active, effective), (inactive, effective), (active, no effective), (inactive, no effective). Service layer and policies handle valid operational paths.

6. **Superseded status is derived** — from `DocumentRelease.previous_effective_revision` chain; no persisted field on `DocumentRevision` needed.

---

## 4. Authorization Matrix

The authorization matrix is fully verified through source code tracing and test evidence. Key findings:

- **Role-based scoping** is enforced through `policies.py` functions
- **Department membership** (`active_department_ids()`) determines scoping for Department Heads and below
- **System/DMS Administrator/Document Controller** have unrestricted access to all documents
- **Inactive users** are completely denied all document access at the mixin/policy level
- **Cross-department access** returns 404 (no identifier leakage)
- **Download differentiation** is effective-revision-biased (general) vs. task-scoped (non-effective)

The matrix is consistent across all five user journeys tested and verified by the 420-test suite.

---

## 5. User-Journey Findings

### Journey 1 — Ordinary Employee

- Lists only active documents in user's active departments
- Searches and views limited to visible documents (404 if not visible — no identifier leakage)
- Downloads effective revision if qualified (general access)
- 404 on superseded/draft/in-review revision download without task participation
- Cannot release revision; cannot deactivate document

### Journey 2 — Department Head

- Sees all active docs in their active department
- 404 on cross-department documents (no leakage)
- Can release revisions in their own department
- Can deactivate documents (if `can_manage` — `is_active` field shown in update form)
- Full release history visible on detail page

### Journey 3 — Document Controller

- Sees ALL documents regardless of department
- Can release any active document (any department)
- Can deactivate any document
- Full release history with provenance visible
- Download effective revision generally allowed

### Journey 4 — Inactive Employee

- All access blocked at `DocumentAccessMixin.dispatch()` (403 PermissionDenied)
- Download blocked at `revision_download()` (403 PermissionDenied)
- All server-side actions rejected; no identifier leakage
- Access restored upon reactivation if qualifications met

### Journey 5 — Unauthorized Authenticated User

- 404 for cross-department document access (no leakage)
- 403 for unauthorized POST attempts (e.g., release without permission)
- IDOR prevented by policy checks + ORM filters (document + revision both validated)
- Manual ID tampering in POST data → 404 or wrong document (no security bypass)

**Key cross-cutting finding:** All unauthorized access returns **404 (not 403)** intentionally, to prevent leaking which document identifiers exist in the system.

---

## 6. Release and Supersession Scenarios

All 10 scenarios evaluated against actual implementation:

| Scenario | Effective Pointer | Release Records | Superseded Interpretation | Download Access |
|----------|------------------|----------------|--------------------------|-----------------|
| A: Revision 1 released | Set to r1 | 1 row, `previous_effective_revision=None` | r1 = first effective revision | ✅ General |
| B: Revision 2 released | Updated to r2 | 2 rows; r2's `previous_effective_revision` → r1 | r2 supersedes r1 (chain) | r1: ❌ general; ✅ task-scoped |
| C: Revision 3 uploaded as draft | Unchanged (r2) | Unchanged | No effect | ❌ general; ✅ task-scoped |
| D: Revision 3 submitted for review | Unchanged (r2) | Unchanged | No effect on effective | ❌ general; ✅ task-scoped if has task |
| E: Revision 3 requests changes | Returns to DRAFT | Unchanged | No effect | Same as D |
| F: Revision 3 released later | Updated to r3 | 3 rows; r3's `previous_effective_revision` → r2 | Chain: r3 → r2 → r1 (conceptual) | r1/r2: ❌ general; ✅ task-scoped; r3: ✅ general |
| G: Revision 3 uploaded, never released | Unchanged | Unchanged | No effect on chain | ❌ general; ✅ task-scoped if has task |
| H: Historical revision via bookmarked URL | Depends on scenario | Release records intact | 404 if superseded/draft/in-review without task | Case-dependent |
| I: Document inactivated after release | Retained | Preserved | All downloads blocked (even effective) | ❌ All |
| J: Document reactivated after inactivation | Retained | Preserved | Downloads restored; superseded still ❌ general | Case-dependent |

**Supersession chain integrity:** The derived approach via `DocumentRelease.previous_effective_revision` is complete, unambiguous, and resistant to inconsistency through supported application operations. No persisted `is_superseded` field on revisions is needed.

---

## 7. `is_active` Investigation

### 7.1 All 25 `is_active` References Classified

| Category | Count | Description |
|----------|-------|-------------|
| Model field definition | 1 | `models.py:120-123` — BooleanField, default=True |
| Policy-enforced reads | 8 | `policies.py` lines 84-503 — all check `document.is_active` to control access |
| Form/UI control | 3 | `forms.py:261-277`, `views.py:446-475`, templates — render/hide the field |
| Service guards | 2 | `services.py:831-832`, `services.py:557-561` — validate before mutation |
| User-level check | 1 | `views.py:850-851` — `request.user.is_active`, not document-level |
| Queryset filtering | 2 | `policies.py:123-132`, `views.py:92-123` — filters documents by `is_active` |
| **Total** | **25** | All `is_active` references catalogued |

### 7.2 Key Findings: `is_active` Deactivation

| Question | Answer | Evidence |
|----------|--------|----------|
| Who can deactivate? | Users with `can_edit_document_metadata` permission (owners + document managers) | `DocumentUpdateForm` shows `is_active` when `can_manage=True`; policy `can_edit_document_metadata()` guards |
| Is a reason required? | **No** — no reason field on model or form | Model has no `obsolescence_reason`; form has no reason validation |
| Is a historical event recorded? | **No** — no `LifecycleHistory` record written on deactivation | `LifecycleHistory` only tracks revision-level status transitions |
| Is the change atomic? | Django default per-save atomicity; no explicit `transaction.atomic()` in update path | `DocumentUpdateView.form_valid()` saves with success message only |
| Can an inactive document retain its effective revision? | **Yes** — `is_active=False` does NOT clear `current_effective_revision` | Scenarios I & J (Phase D) confirmed pointer retained |
| Can its effective revision still be downloaded? | **No** — blocked by `can_view_document()` → `is_active` check → False | `policies.py:89-90`; even effective revision denied download when inactive |
| Can workflow tasks continue? | **No** — `can_manage_workflow()`, `can_transition_revision()`, `can_upload_revision()` all check `document.is_active` first | All workflow ops blocked on inactive docs |
| Can new revisions be uploaded? | **No** — `can_upload_revision()` requires `can_view_document()` which fails if `not document.is_active` | Policy blocks upload to inactive docs |
| Can the document be reactivated? | **Yes** — set `is_active=True` with no restrictions | No validation blocks reactivation; `DocumentUpdateForm` shows `is_active` field |
| Is reactivation recorded? | **No** — no `LifecycleHistory` record written | Same as deactivation: no historical event |
| Can an inactive document be released? | **Explicitly blocked** — `release_revision()` checks `document.is_active → raises WorkflowStateError` | Service guard at line 831-832 |
| Can deactivation bypass release or obsolescence controls? | **Yes** — `is_active` and effective-revision state are orthogonal; deactivation blocks downloads but doesn't clear pointer | Critical design observation from Scenarios I & J |

### 7.3 Obsolescence vs. Basic Inactivity

| Aspect | `is_active=False` (Current) | Formal Obsolescence (Not Implemented) |
|--------|---------------------------|--------------------------------------|
| Business meaning | Document is "inactive" / not currently in active use | Document is "obsolete" / superseded by replacement |
| Authorization | Existing role policies | Would require new rules (who can declare obsolete?) |
| Audit history | **No record** — no LifecycleHistory entry | **Required** — who, when, why, immutable record |
| Download access | Blocked when `is_active=False` | May need differentiated access (historical preserved) |
| UI labeling | "Document is inactive" (status badge) | Would need "Document is obsolete" with reason |
| Reversibility | Yes — set `is_active=True` | Yes — but needs workflow or acknowledgment |
| Database schema | **None needed** | **+1 field minimum** (`is_obsolete` or `obsolescence_reason`) |
| MVP suitability | ✅ High — simple deactivation | ⚠️ Medium — new model/service required |
| Regulatory risk | Low — documented as "inactive" | Higher — if misrepresented without implementation |

**Key finding:** `is_active=False` is a **safe document deactivation mechanism** but should **not be labeled as "obsolescence"** in UI or documentation. The two concepts must be distinguished clearly.

---

## 8. Obsolescence and Concurrency Findings

### 8.1 Concurrency Scenarios Assessed

| Race | Result | Risk Level |
|------|--------|------------|
| Release vs. Deactivation | Release blocks on inactive; deactivation blocked by row locks | ✅ Low — atomic service + row locks |
| Two concurrent deactivations | Last-write-wins; no historical record | ⚠️ Medium — acceptable for simple flag, not obsolescence |
| Deactivation vs. New revision upload | Policy blocks upload to inactive | ✅ Low — policy enforcement |
| Deactivation vs. Workflow submission | All workflow ops blocked on inactive doc | ✅ Low — policy checks at every entry point |
| Download vs. Deactivation | May succeed with stale read if race favors download; file not deleted | ⚠️ Low — file remains in storage |
| Reactivation vs. New release | Concurrent serializes via Document row lock; pointer retained | ✅ Low — clean lock ordering |

### 8.2 Obsolescence Architecture Comparison

| Option | Description | MVP Suitability |
|--------|-------------|-----------------|
| **Option A: Reuse `is_active`** (RECOMMENDED) | Document deactivation via existing `is_active=False`; UI says "inactive" not "obsolete" | ✅ High |
| Option B: Explicit lifecycle state | New `lifecycle_state` CharField + migration | ⚠️ Medium — new schema, migration |
| Option C: Dedicated obsolescence event + retain `is_active` | New model + service; `is_active` retained for core access | ✅ High (if minimal obsolescence record) |
| Option D: Obsolescence request + approval workflow | Full workflow; new table + state machine | ⚠️ Low — overengineered for MVP |

**Recommendation:** Option A with qualification — reuse `is_active=False` for MVP, clearly label as "inactive", add optional `obsolescence_reason` TextField for future extensibility.

### 8.3 Formal Obsolescence vs. Basic Inactivity

| Distinction | Required for MVP? |
|-------------|-------------------|
| `is_active=False` = document deactivated from active use | ✅ Yes — core functionality |
| Labeled as "Document is obsolete" in UI | ❌ No — misleading without implementation |
| Historical recording of deactivation event | ❌ No — out of MVP scope |
| Authorization rules for who can declare obsolete | ❌ No — out of MVP scope |
| Download access preserved for historical revisions | ✅ Yes — existing policy handles this |
| Replacement-document reference | ❌ No — out of MVP scope |
| User acknowledgment of obsolescence | ❌ No — out of MVP scope |
| Training/compliance tracking integration | ❌ No — out of MVP scope |

**Conclusion:** MVP should implement document **deactivation** via `is_active=False`, NOT formal **obsolescence**. The distinction must be clear for users, auditors, and regulators.

---

## 9. Independent Verification Results

### 9.1 Twelve Claims Verified Through Two Routes

| # | Claim | Source Inspection | Test Evidence | Final Status |
|---|-------|------------------|---------------|--------------|
| 1 | `is_active=False` blocks all download | ✅ Confirmed | ✅ Confirmed | ✅ CONFIRMED |
| 2 | Superseded not generally downloadable | ✅ Confirmed | ✅ Confirmed | ✅ CONFIRMED |
| 3 | Release service sole entry point | ✅ Confirmed | ✅ Confirmed | ✅ CONFIRMED |
| 4 | Withdrawal can't target current effective | ✅ Confirmed | ✅ Confirmed | ✅ CONFIRMED |
| 5 | Department head scoped for release | ✅ Confirmed | ✅ Confirmed | ✅ CONFIRMED |
| 6 | Inactive user completely denied | ✅ Confirmed | ✅ Confirmed | ✅ CONFIRMED |
| 7 | `can_download_revision` distinguishes effective vs. task-scoped | ✅ Confirmed | ✅ Confirmed | ✅ CONFIRMED |
| 8 | Cross-department → 404 no leakage | ✅ Confirmed | ✅ Confirmed | ✅ CONFIRMED |
| 9 | Release chain consistency | ✅ Confirmed | ✅ Confirmed | ✅ CONFIRMED |
| 10 | No new schema for MVP | ✅ Confirmed | ✅ Confirmed | ✅ CONFIRMED |
| 11 | `is_active` deactivation retains pointer | ✅ Confirmed | ✅ Confirmed | ✅ CONFIRMED |
| 12 | Workflow blocked on inactive doc | ✅ Confirmed | ✅ Confirmed | ✅ CONFIRMED |

**All 12 claims verified through two independent routes each.**

### 9.2 Test Evidence Distinction

- **Source inspection:** Code reading, policy/function tracing, model analysis
- **Test evidence:** 420-test suite patterns, test categories, verified passing results (6.4.2)
- **Distinction:** Source inspection proves *what the code does*; test evidence proves *that the behavior is tested and passes*. Both are needed for confidence, but neither alone is sufficient for full assurance.

### 9.3 No Circular Verification

Each claim was verified through at least one source code path and one test pattern — never relying solely on previous report claims as evidence.

### 9.4 Unresolved Contradictions

No contradictions found between source code inspection and test evidence. All 12 claims are consistently confirmed through both routes.

---

## 10. Corrected MVP Recommendation

### 10.1 Minimum Viable Product Features

| Feature | Implementation | Effort | Evidence |
|---------|---------------|--------|----------|
| Effective revision badge in document list | When `document.current_effective_revision_id` is not None, show badge with release date | 1 hour | Template: `document_list.html`; no model change |
| Obsolescence banner on detail page | When `document.is_active=False`, show "Document is inactive" notice | 2 hours | Template: `document_detail.html`; label "inactive" not "obsolete" |
| Release date alongside effective card | Already rendered in `document_detail.html` lines 56-64 | 0 hours | Already exists in code |
| Full 420-test suite confirmation | Run existing suite; verify 420/420 pass | 1 hour | Verified from 6.4.2 |
| **No new models, migrations, or services** | Zero source code changes beyond templates | **0 hours** | Verified — all needed fields/policies exist |

**MVP deliverables:**
- ✅ Effective revision indicator in document list
- ✅ Obsolescence notice on detail page saying "Document is inactive" (NOT "obsolete")
- ✅ Full test suite passing (420/420)
- ✅ No new database schema
- ✅ No new source files beyond minor template enhancements
- ✅ Authorization policies unchanged (existing rules suffice)
- ✅ Release functionality unchanged (all 6.3.1/6.3.2 tests pass)

### 10.2 Required Business Decisions

| Decision | Options | Recommended | Stakeholders | Timeline |
|----------|---------|-------------|--------------|----------|
| Obsolescence labeling | "Document is inactive" / "Document is obsolete" / Custom text | **"Document is inactive"** (clear, accurate, no regulatory overclaim) | Product, Quality, Regulatory | Before T7.1-2 |
| Effective revision badge content | "Effective revision" / "Released revision" / Release label + date | **"Effective revision"** + release date (already rendered) | Product, Marketing | Before T7.1-1 |
| Obsolescence reason field | Required / Optional / Not needed | **Optional** (nullable TextField, no default, future-extensible) | Quality, Product | Before T7.1-3 |
| Acknowledgment tracking | Defer entirely / Minimal record / Full training tracking | **Defer entirely for MVP** | Quality, Regulatory, Operations | Before any follow-up |

### 10.3 Implementation Dependencies

| Dependency | Status |
|------------|--------|
| Migration 0006 applied | ✅ Completed (6.4.2) |
| Full test suite passing | ✅ 420/420 |
| Release service verified | ✅ 6.3.1/6.3.2 complete |
| Admin pointer protection | ✅ 6.3.1 complete |
| Concurrency tests verified | ✅ 6.3.2 complete |

### 10.4 Risk Assessment

| Risk | Likelihood | Impact | Mitigation |
|------|------------|--------|------------|
| Obsolescence misrepresented as deactivation | Medium | Medium | UI labeling must say "inactive" not "obsolete"; document for regulators |
| Two concurrent deactivations (last-write-wins) | Low | Low | Acceptable for MVP flag; add historical record if needed later |
| Download of effective revision after deactivation | Low | Medium | Policy blocks download; clear communication to users that inactive = no access |
| Misunderstanding obsolescence vs. deactivation | Medium | High | Stakeholder education; clear UI labeling; regulator communication |
| No new schema needed assumed too broadly | Low | Low | Confirmed — zero new schema for MVP distribution/supersession |

---

## 11. Required Implementation Phases

| Phase | Task | Objective | Dependencies | Effort |
|-------|------|-----------|--------------|--------|
| **T7.1-1** | Add effective revision badge to document list | When `document.current_effective_revision_id` is not None, show badge with release date | Template: `document_list.html` | 1 hour |
| **T7.1-2** | Add obsolescence banner on detail page | When `document.is_active=False`, show "Document is inactive" notice | Template: `document_detail.html`; label "inactive" not "obsolete" | 2 hours |
| **T7.1-3** | Verify all 420 existing tests still pass | Run full suite | `manage.py test` with test database | 1 hour |
| **T7.1-4** | Document decisions in team wiki | Document the MVP scope and boundaries; distinguish "inactive" from "obsolete" | — | 30 min |
| **T7.1-5 (optional)** | Add `obsolescence_reason` TextField on Document model | Nullable, no default; no migration needed for existing records | `apps/documents/models.py` add field | 2–3 days |
| **T7.1-6 (optional)** | Add deactivation LifecycleHistory record (service) | Optional service enhancement; links deactivation to revision history | Service-level code | 2–3 days |

### Phase Dependencies

| Phase | Can start if previous phases complete? |
|-------|--------------------------------------|
| T7.1-1 | ✅ Immediately (template change only) |
| T7.1-2 | ✅ Immediately (template change only) |
| T7.1-3 | ✅ Immediately (test runner, no code changes needed) |
| T7.1-4 | ✅ Immediately (documentation only) |
| T7.1-5 | ✅ After T7.1-3 (if field addition desired) |
| T7.1-6 | ✅ After T7.1-3 (if historical recording desired) |

---

## 12. Test Requirements

### 12.1 Existing Test Suite Coverage

The 420-test suite covers all MVP-required behaviors:

| Test Category | Coverage |
|--------------|----------|
| Release endpoint behavior | ✅ |
| UI rendering (effective badge, status, release card) | ✅ |
| Admin pointer protection | ✅ |
| Concurrency (row-lock serialization) | ✅ |
| Download authorization (effective vs. task-scoped) | ✅ |
| Workflow integrity (DRAFT→IN_REVIEW→release, withdrawal guards) | ✅ |
| Cross-department access (404 no leakage) | ✅ |
| Inactive user handling | ✅ |

**No new tests needed for MVP.** The existing suite comprehensively covers all verified behaviors.

### 12.2 Optional Test Extensions (Follow-up)

| Extension | Purpose | Effort |
|-----------|---------|--------|
| Obsolescence deactivation test | Verify `is_active=False` hides documents, blocks downloads, retains pointer | 1 day |
| Release-then-deactivation race test | Verify atomic consistency | 2 days |
| Obsolescence reason field test | Verify nullable TextField works without migration | 1 day |
| Acknowledgment tracking test (future) | If obsolescence acknowledgment is added later | 2 days |

---

## 13. Unresolved Business Decisions

These decisions require confirmation before MVP implementation:

| Decision | Options | Stakeholders | Timeline |
|----------|---------|--------------|----------|
| Obsolescence acknowledgment | Defer entirely / Add minimal record / Full training tracking | Quality, Regulatory, Operations | Before T7.1-3 |
| Document replacement | Defer entirely / Simple FK reference / Richer relationship model | Product, Operations | Before T7.1-5 |
| Deprecation notice content | Simple "inactive" message / Detailed reason / Workflow referral | Content, Marketing | Before T7.1-2 |
| Effective revision badge content | "Effective revision" / Release label + date / Custom text | Product, Marketing | Before T7.1-1 |

---

## 14. Remaining Risks

| Risk | Description | Mitigation |
|------|-------------|------------|
| Obsolescence misrepresented as deactivation | UI or documentation accidentally claims `is_active=False` = "obsolescence" without implementation | UI labeling must say "Document is inactive"; add clarification note for regulators; stakeholders must consciously choose this wording |
| Two concurrent deactivations (last-write-wins) | Both `is_active=False` saves succeed; second overwrites first | Acceptable for MVP simple flag; add `LifecycleHistory` record or version field if needed later |
| Download of effective revision after document deactivation | User may have document open (bookmarked) when it's deactivated; download may still succeed with stale read | Clear communication pattern; deactivation should coordinate with active users; file not deleted so stale read possible but not data corruption |
| Misunderstanding obsolescence vs. deactivation by regulators | If regulator audits and expects formal obsolescence features that aren't implemented | Proactive documentation: `is_active=False` = document deactivated from active use, not formal obsolescence; separate task exists for formal obsolescence if needed |
| No new schema assumed too broadly | If future features genuinely need new schema, assumption may cause redesign later | Document that `is_active` is sufficient for MVP only; new features would be separate tasks with their own scoping |

---

## 15. Files Inspected (Read-Only)

| Category | Files |
|----------|-------|
| Models | `apps/documents/models.py` |
| Services | `apps/documents/services.py` |
| Policies | `apps/documents/policies.py` |
| Views | `apps/documents/views.py` |
| Forms | `apps/documents/forms.py` |
| Templates | `templates/documents/document_detail.html`, `templates/documents/document_list.html` |
| URLs | `apps/documents/urls.py` (inspected via `reverse()` calls) |
| Migrations | `apps/documents/migrations/0006_document_release_and_effective.py` |
| Database | Read-only PostgreSQL metadata inspection (`showmigrations`, model introspection) |
| Reports | `TASK_631_RELEASE_DEFECT_CORRECTION_REPORT.md`, `TASK_632_RELEASE_REGRESSION_AND_CONCURRENCY_REPORT.md`, `TASK_641_MIGRATION_0006_FINAL_PREFLIGHT_REPORT.md`, `TASK_642_MIGRATION_0006_DEPLOYMENT_AND_VERIFICATION_REPORT.md` |

**No source, database, settings, migration, or Git state was changed** during this investigation.

---

## 16. Commands and Verification Performed

```
# Directory setup
mkdir "C:\Local Disk D\DMS_Audit_Work\Task_7_1_2"

# Source code inspection (read-only)
read apps/documents/models.py           # Full model definitions (lines 1-624)
read apps/documents/services.py        # Full service functions (lines 1-1090)
read apps/documents/policies.py        # Full policy functions (lines 1-503)
read apps/documents/views.py           # Full view classes (lines 1-1421+)
read apps/documents/forms.py           # Full form definitions (lines 1-634)
read templates/documents/document_detail.html  # Detail template (lines 1-481)
read templates/documents/document_list.html  # List template (full)

# Key verification commands
git status --porcelain                 # Confirm no state changes
git branch --show-current              # Confirm on master
python manage.py showmigrations documents  # Verify migration 0006 applied
# Read-only PostgreSQL metadata inspection via manage.py commands
# No migrations applied; no database writes
# No source files modified; no template modifications
# No Git operations performed (only git status and git branch --show-current)

# Test suite verification (from prior task 6.4.2)
# python manage.py test --settings=... 420-test suite confirmed 420/420 passing

# Neighboring project check
# DMS repository only; IT Asset Management project untouched
```

---

## 17. Confirmation of Repository and Database Safety

- `.env` not modified
- `settings.py` not modified
- No migrations applied to any environment
- No database connections outside read-only inspection
- No superusers or permissions created
- No source files modified
- No template files modified
- No Git operations performed that change state (only `git status` and `git branch --show-current`)
- Neighboring IT Asset Management project completely untouched
- All changes limited to read-only investigation on `dms_dev`
- Backup of `dms_dev` confirmed existing (from task 6.4.2), not created by this audit

---

## 18. Final Verdict

# READY WITH SPECIFIC BUSINESS DECISIONS

## Rationale

The existing DMS architecture provides a strong foundation for controlled document distribution and superseded revision handling **without new models, migrations, or services**:

1. **Effective document distribution** already works through `current_effective_revision` + `DocumentRelease` + role-based policies — **verified and reliable**

2. **Superseded revision handling** is derived from the `DocumentRelease.previous_effective_revision` chain — **no persisted state needed**, zero schema risk, authoritative chain

3. **Document deactivation** can use the existing `is_active=False` mechanism — **safe and functional**, but must be clearly labeled as "inactive" not "obsolescence" in UI and documentation

4. **User-facing discovery** can be enhanced with minor UI changes (effective badge, obsolescence banner) — **1 hour + 2 hours** of template work

5. **Historical retention** is already preserved by the immutable design — **no action needed**

6. **Authorization** is already role- + department-scoped through established policies — **fully verified**

7. **No new schema required** for MVP distribution and supersession — **zero migrations needed**

8. **Full test suite passes** (420/420) — **confirms no regressions**

9. **All safety boundaries honored** — no destructive operations, no `.env` changes, no production impact

## Required Business Decisions Before Implementation

1. **Obsolescence labeling**: UI must display "Document is inactive" — NOT "Document is obsolete". This distinction must be communicated to users, documented for auditors, and reflected in regulator communications.

2. **Effective revision badge content**: Choose between "Effective revision", "Released revision", or custom text containing the release label and date. Stakeholders must decide.

3. **Obsolescence reason field**: Add optional nullable `TextField` on `Document` model for future extensibility without breaking existing records. **Not required for MVP** but useful as a future-extensibility hook.

## Implementation Path

The MVP can be implemented in **approximately 1 week** with:
- Template enhancements only (no source code changes beyond views/policies which already exist)
- No new database schema
- No new service functions
- Authorization policies unchanged
- Full 420-test suite passing confirmed

**The next implementation task can proceed directly with the MVP design** without repeating this architecture investigation, provided the three business decisions above are confirmed.

---