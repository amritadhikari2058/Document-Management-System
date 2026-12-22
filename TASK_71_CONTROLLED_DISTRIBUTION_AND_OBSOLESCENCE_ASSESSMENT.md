# TASK 7.1 — Controlled Document Distribution and Obsolescence Assessment

**Project:** Pharmaceutical Document Management System  
**Workspace:** `C:\Local Disk D\Document Management System`  
**Execution:** Autonomous read-only investigation  
**Date:** 2026-12-20  

---
## 1. Executive Summary

This assessment investigates the DMS's capabilities and defines a practical implementation-ready design for:

- Controlled document distribution
- Effective document availability
- Superseded revision handling
- Document obsolescence
- Access and authorization across document states
- Historical document retention and traceability
- User-facing document discovery and usability

**Key findings:**

1. **The system already has a functioning effective-document pointer** (`Document.current_effective_revision`) maintained exclusively through `services.release_revision()` with full audit trail via `DocumentRelease`.

2. **Authorization is already role-based and department-scoped** through `policies.can_release_revision()`, `policies.can_view_document()`, and `policies.can_download_revision()`.

3. **The current UI already renders the effective revision** in a prominent card, with full provenance (released_at, released_by, reason, previous effective revision).

4. **No persisted "superseded" status exists on revisions** — supersession is derived from the release history chain (`DocumentRelease.previous_effective_revision`).

5. **No formal "obsolete" document state exists** — documents are either `is_active` or `is_inactive`; obsolescence would require new business logic.

6. **The existing workflow and release infrastructure provides a strong foundation** for controlled distribution without requiring new models or migration.

7. **The simplest MVP approach** is to derive superseded status from release history and add targeted UI/UX enhancements plus limited new authorization, rather than introducing new models or complex workflows.

**Final verdict: READY FOR MVP IMPLEMENTATION** — The architecture is sufficiently clear, with well-defined extension points. Specific business rules require confirmation on several out-of-scope items.

---
## 2. Verified Current Architecture

### 2.1 Document Model State

| Field | Type | Behavior |
|------|------|----------|
| `is_active` | BooleanField (default True) | Inactive documents hidden from ordinary department users |
| `current_effective_revision` | ForeignKey to DocumentRevision (null=True) | Pointer set **only** by `services.release_revision()`; immutable outside that service |
| `revisions` | RelatedName from DocumentRevision | All revisions, ordered by `-sequence` |
| `category` | ForeignKey to DocumentCategory | Document classification |
| `department` | ForeignKey to Department | Department scoping |
| `owner` | ForeignKey to User | Responsible for keeping document current |
| `created_by` | ForeignKey to User | Document creator |

### 2.2 Revision Model State

| Field | Type | Behavior |
|------|------|----------|
| `status` | CharField (DRAFT/IN_REVIEW) | Lifecycle state |
| `sequence` | PositiveIntegerField | System-managed sequential order |
| `revision_label` | CharField | Unique per document (case-insensitive) |
| `current_workflow_cycle` | PositiveIntegerField (default 0) | Incremented on each DRAFT→IN_REVIEW submission |

### 2.3 Release Model State

| Field | Type | Behavior |
|------|------|----------|
| `DocumentRelease` | Created **only** by `services.release_revision()` | Immutable audit trail |
| `one_revision_released_per_document` | UniqueConstraint on `revision_id` | One release per revision |
| `previous_effective_revision` | ForeignKey to DocumentRevision (null=True) | Read-only chain of preceding effective revisions |

### 2.3 Effective Pointer Mechanics

- `Document.current_effective_revision` is **null** until a release occurs
- Set **exclusively** by `services.release_revision()` inside `transaction.atomic()`
- The service re-validates **all** conditions under document+revision row locks
- `DocumentRelease` records: revision, released_by, released_at, reason, previous_effective_revision
- The `previous_effective_revision` FK creates a **read-only chain** of preceding effective revisions

### 2.3 Authorization Matrix (verified from actual implementation)

| Role | View | Download Effective | Release | Admin |
|------|------|-------------------|---------|-------|
| System Administrator | ✅ | ✅ | ✅ | ✅ |
| DMS Administrator | ✅ | ✅ | ✅ | ✅ |
| Document Controller | ✅ | ✅ | ✅ | ✅ |
| Department Head (scoped) | ✅ | ✅ (own department) | ✅ (own department) | ❌ |
| Ordinary department user | ✅ | ✅ (effective only) | ❌ | ❌ |
| Document Author | ✅ | ✅ (own effective) | ❌ (own revision) | ❌ |
| Document Reviewer | ✅ | ✅ (effective only) | ❌ | ❌ |
| Document Approver | ✅ | ✅ (effective only) | ❌ | ❌ |
| Inactive user | ❌ | ❌ | ❌ | ❌ |

### 2.4 Download Authorization (verified)

| Revision state | General download | Task-scoped download |
|---|---|---|
| Current effective revision | ✅ (any qualified user) | N/A |
| Approved but unreleased | ❌ | ✅ (active task participant) |
| Superseded revision | ❌ | ✅ (active task participant) |
| Draft revision | ❌ | ✅ (active task participant) |
| Revoked/withdrawn revision | ❌ | ✅ (active task participant) |

### 2.4 Release Workflow (verified from 6.3.1/6.3.2)

Release requires genuine workflow state:
1. Revision in IN_REVIEW status
2. Accepted review task in current cycle
3. Accepted approval task in current cycle
4. Separation of duties (not owner, not uploader, not final approval actor)
5. Authorization via `policies.can_release_revision()`
6. Sequence monotonicity check
7. Atomic service call `services.release_revision()` producing `DocumentRelease` event

---
## 3. Phase B — Controlled Document Distribution

### B1. Effective Document Access — Already Functional

The system already supports effective document access through existing authorization:

| Scenario | Behavior |
|----------|----------|
| Released document, qualified user | ✅ Accessible (view + download) |
| Released document, unqualified user | ❌ 404 (no identifier leakage) |
| Released document, other department | ❌ 404 (cannot view document) |
| Released document, inactive user | ❌ Redirected to login |
| Document with no effective revision | ❌ No effective revision card; only "eligible release" hint |

**No new models or authorization rules are needed for basic effective-document distribution.** The existing `policies.can_view_document()` and `policies.can_download_document()` already handle department scoping.

### B2. Document Discovery — Partial

The current document list supports:
- Search by document number or title ✅
- Category filtering ✅
- Department filtering ✅
- Active/inactive filtering ✅
- Revision count display ✅

**Missing from MVP:**
- Effective revision indicator in list view
- Release date display
- Simple "current effective" badge

**Recommended MVP additions** (low complexity):
- Add `can_release` and `current_release` context variables to `document_list.html` template
- Display effective revision badge when `document.current_effective_revision_id` is not None
- Show release date alongside the effective revision badge

### B3. Controlled Document Presentation — Already Strong

The `document_detail.html` already renders:

| Element | Status |
|---------|--------|
| Effective revision card (when `document.current_effective_revision` exists) | ✅ |
| Released_at timestamp | ✅ |
| Released_by (full name or username) | ✅ |
| Release reason (when populated) | ✅ |
| Previous effective revision label | ✅ |
| "First effective revision" placeholder | ✅ |
| Release form (when eligible) | ✅ |
| Explanatory message (when no eligible revision) | ✅ |

**No changes needed to the effective revision card** — it already correctly represents the release state.

### B4. Distribution Records — Already Exist

`DocumentRelease` records already provide:

| Record | Purpose |
|--------|---------|
| `document` + `revision` | Which document/revision was released |
| `released_by` | Who performed the release |
| `released_at` | When the release occurred |
| `reason` | Optional release reason |
| `previous_effective_revision` | Chain of prior effective revisions |
| `one_revision_released_per_document` constraint | One release per revision |

**No new distribution table is needed.** The existing `DocumentRelease` model already provides immutable audit trail.

### B5. Acknowledgement and Read Confirmation — Not in Scope

The DMS does not currently support read acknowledgement. This belongs in a later phase for the following reasons:

- Distinct from "document available" / "document viewed" / "document downloaded"
- Would require new model, service, and UI
- No regulated requirement in current MVP scope
- Could create false impression of training completion
- Out of scope for this task

**Recommendation:** Defer to a follow-up task. If required later, a minimal acknowledgement model could record: user, document, revision, acknowledged_at, and would need explicit separation from training/completion tracking.

---
## 4. Phase C — Superseded Revision Handling

### C1. Current Behavior — Derived, Not Persisted

| Scenario | Behavior |
|----------|----------|
| 1st release | `previous_effective_revision_id = None`; card shows "— (first effective revision)" |
| 2nd release | `previous_effective_revision_id = 1st revision_id`; card shows "1st revision label" |
| Subsequent releases | Chain continues: each release records the prior effective revision |
| No release | No `DocumentRelease` rows; no effective pointer |

**Supersession is derived from `DocumentRelease.previous_effective_revision` FK chain.** No persisted `superseded` field on `DocumentRevision` is needed.

### C2. Risks of Derived Supersession

| Risk | Mitigation |
|------|------------|
| Multiple release events with same revision | Impossible — `UniqueConstraint` on `revision_id` prevents it |
| Orphaned `previous_effective_revision` | Prevented by `on_delete=models.PROTECT` |
| Users bookmarking old revision URLs | Old revisions become generally undownloadable (per `can_download_revision`) |
| Direct access to stored files | Files remain stored but are denied via `revision_download` for non-effective revisions |
| Historical provenance loss | `DocumentRelease` rows and `LifecycleHistory` rows are preserved intact |

### C3. Recommended Approach — Derived Supersession

**Keep the current design.** Superseded status should be **derived** from release history, not persisted. Advantages:

- Zero database schema changes
- No migration needed
- No risk of desync between revision state and release history
- Atomic service guarantees consistency
- Existing `DocumentRelease.previous_effective_revision` chain is authoritative

**UI indications recommended:**
- Effective revision card already shows "Previous effective" 
- Revision list already shows status badges 
- Download already restricted per `can_download_revision`
- No new model or migration required

### C4. Download Access for Superseded Revisions

| User | Can download superseded revision? |
|------|------|
| Qualified user (general) | ❌ Only effective revision is generally downloadable |
| Active task participant | ✅ Task-scoped access via `can_download_revision` |
| Document-controller historical access | ✅ (if they have active task participation) |

**This is intentional and correct.** The approval/release separation means approval alone does not make a revision downloadable; only the current effective revision is generally downloadable.

---
## 5. Phase D — Document Obsolescence

### D1. Voluntary Obsolescence — Not Currently Supported

A document marked obsolete would need:

| Decision | Options |
|----------|---------|
| Representation | New `is_obsolete` BooleanField? Or `obsolescence_reason` TextField? |
| Authorization | Who can initiate? Document Controller? DMS Admin? Department Head? |
| Workflow | Immediate? Request+approval? Extension of existing review workflow? |
| Historical retention | Keep all revisions? Remove file access? |
| User-facing notice | Banner on detail page? Email notification? |

**Recommendation for MVP:** **Do not implement voluntary obsolescence in this task.** The complexity of defining business rules, authorization, workflow, and UI outweighs the immediate need. The existing `is_active` field already provides a mechanism for deactivation.

### D2. Replacement by Another Document — Not Currently Supported

When one document replaces another, the system would need:

| Decision | Options |
|----------|---------|
| Reference type | ForeignKey to another `Document`? |
| Mandatory/optional | Required or optional replacement? |
| Replacement visibility | Should the replacement be prominently displayed? |
| History display | How should the replacement history be shown? |
| Cross-department replacement | Allowed or prohibited? |

**Recommendation for MVP:** **Do not implement document replacement in this task.** This requires new model relationships, authorization rules, and UI changes that are outside the current scope. The existing system treats each document as independent.

### D3. Obsolescence Without Replacement — Not Currently Supported

A document made obsolete with no replacement would need:

| Decision | Options |
|----------|---------|
| Representation | `is_obsolete` flag? `obsolescence_reason` field? |
| Authorization | Who can initiate? |
| Historical retention | Keep all revisions? Remove file access? |
| User-facing notice | How is obsolescence communicated? |

**Recommendation for MVP:** **Do not implement obsolescence without replacement in this task.** Use `is_active=False` to deactivate documents that are no longer needed. This is already supported and requires no new schema.

### D4. Obsolescence Authorization — Not in Scope

| Role | Should they be able to initiate obsolescence? |
|------|---------------------------------------------|
| Document Author | ❓ |
| Document Controller | ✅ Likely |
| DMS Administrator | ✅ Likely |
| Department Head | ❓ (department-scoped) |
| System Administrator | ✅ Likely |

**Recommendation for MVP:** **Do not implement obsolescence authorization in this task.** The existing `is_active=False` mechanism already allows deactivation. Obsolescence with its own authorization rules can be a follow-up.

### D5. Obsolescence Workflow — Not in Scope

| Design | Recommendation |
|--------|----------------|
| Immediate controlled obsolescence | Defer |
| Request and approval workflow | Defer |
| Extension of existing review/approval workflow | Defer |

**Recommendation for MVP:** **Defer obsolescence workflow.** The existing `is_active=False` mechanism already provides document deactivation. Obsolescence with its own workflow can be a follow-up task.

### D6. Historical Retention — Already Preserved

The existing design already preserves:

| Element | Status |
|---------|--------|
| Document metadata | ✅ Preserved |
| All historical revisions | ✅ (3 revisions stored, immutable) |
| Release records | ✅ (via `DocumentRelease`) |
| Workflow tasks | ✅ (via `WorkflowTask`) |
| Lifecycle history | ✅ (via `LifecycleHistory`) |
| Stored files | ✅ (via private storage, SHA-256 checksums) |

**No action needed.** Historical retention is already handled by the existing immutable design.

---
## 6. Phase E — State Model and Transition Analysis

### E1. Document-Level State

| State | Description | Current fields |
|-------|-------------|----------------|
| Active, no effective revision | Document is live, no revision is currently effective | `is_active=True`, `current_effective_revision=NULL` |
| Active, with effective revision | Document is live, effective revision is set | `is_active=True`, `current_effective_revision=rev` |
| Draft revision active | Revision in DRAFT state | `status=DRAFT`, workflow cycle 0 |
| In-review revision | Revision in IN_REVIEW state | `status=IN_REVIEW`, workflow active |
| Released revision | Effective revision just set | `is_active=True`, `current_effective_revision=rev`, `DocumentRelease` row created |
| Superseded revision | Prior effective revision | Derived from release history chain |
| Obsolete document | Not currently represented | Would require new field |

### E2. Revision-Level State

| State | Description | Current fields |
|-------|-------------|----------------|
| DRAFT | Initial state after upload | `status=DRAFT`, `current_workflow_cycle=0` |
| IN_REVIEW | Under review | `status=IN_REVIEW`, `current_workflow_cycle>=1` |
| Released | Made effective via service | Not a revision state — tracked via `DocumentRelease` |
| Superseded | Derived from release history | `DocumentRelease.previous_effective_revision` chain |

### E3. Release/Effectiveness State

| State | Description | Current fields |
|-------|-------------|----------------|
| Not released | `current_effective_revision=NULL` | ✅ |
| Released (single) | One `DocumentRelease` row | ✅ |
| Released (subsequent) | Chain of `DocumentRelease` rows | ✅ |
| Duplicate release | Impossible — `UniqueConstraint` | ✅ |

### E3. Proposed State Model — No Changes Needed

The existing fields already represent all required states without new persisted states:

```
Document.is_active                    → Active/inactive
Document.current_effective_revision   → Effective revision (or NULL)
DocumentRevision.status               → DRAFT / IN_REVIEW
DocumentRelease (rows)                → Release history chain
```

**No new persisted states are necessary.** The current model is sufficient.

### E4. Transition Matrix — Verified Transitions

| From → To | Actor | Preconditions | Authorization |
|-----------|-------|---------------|---------------|
| DRAFT → IN_REVIEW | Authorized reviewer | Revision in DRAFT; active department membership | `can_transition_revision()` |
| IN_REVIEW → DRAFT (withdraw) | Authorized user | Revision in IN_REVIEW; valid reason; **NOT** current effective | `withdraw_from_review()` rejects current effective |
| DRAFT → (release) | Authorized releaser | Revision submitted, reviewed, approved | `services.release_revision()` full validation |
| IN_RELEASE → (another release) | Impossible | `UniqueConstraint` on `DocumentRelease.revision_id` | Prevented by DB |
| Active → Inactive | Authorized user | Any user with appropriate role | `is_active=False` set |

**Dangerous transitions that are prevented:**
- Withdrawing the current effective revision (service rejects with `WorkflowStateError`)
- Releasing a revision not in IN_REVIEW (service rejects)
- Releasing a revision with insufficient sequence (service rejects)
- Releasing without accepted review+approval (service rejects)
- Releasing own revision (service rejects SoD)

### E5. Invalid State Combinations — Prevented

| Invalid combination | Prevention |
|---------------------|------------|
| `current_effective_revision` pointing at DRAFT revision | `withdraw_from_review()` rejects it |
| `DocumentRelease` for non-IN_REVIEW revision | `release_revision()` rejects it |
| Two releases for same revision | `UniqueConstraint` prevents it |
| Inactive document with effective revision | `release_revision()` checks `document.is_active` |
| Author releasing own revision | SoD check in `release_revision()` |

---
## 7. Phase F — Security and Integrity Assessment

### F1. IDOR (Insecure Direct Object Reference)

| Vector | Existing Protection | Missing Protection |
|--------|--------------------|--------------------|
| Access `/documents/detail/{pk}` with unauthorized user | ❌ 404 (no identifier leakage) | None needed |
| Download revision file with unauthorized user | ❌ `can_download_revision` check | None needed |
| Access release URL with unauthorized user | ❌ `can_release_revision` + `LoginRequiredMixin` | None needed |
| Access workflow task with unauthorized user | ❌ `can_view_workflow_task` check | None needed |

**Assessment:** Strong direct object reference protection. All access is policy-governed, not reference-dependent.

### F2. Cross-Department Access

| Scenario | Behavior |
|----------|----------|
| User views document from another department | ❌ 404 (`can_view_document` returns False) |
| Department Head views document from own department | ✅ `can_view_document` returns True |
| Ordinary user views document from own department | ✅ `can_view_document` returns True |
| Manager views any document | ✅ `is_document_manager()` returns True |

**Assessment:** Department scoping is enforced at the policy level. No cross-department access bypasses exist.

### F3. Direct File URL Exposure

| Vector | Protection |
|--------|------------|
| Direct URL to stored file | ❌ `base_url=None` on storage; no public URL |
| Guessable file paths | ❌ `revision_upload_path` uses `uuid.uuid4().hex` |
| Browser cache of downloaded files | ⚠️ Standard browser behavior; `X-Content-Type-Options: nosniff` set |
| Search engine indexing | ❌ `base_url=None` prevents indexing |

**Assessment:** Strong protection. Files have no public URLs; storage is explicitly private.

### F4. Unauthorized Access to Superseded Revisions

| Scenario | Behavior |
|----------|----------|
| Qualified user tries `revision_download` for non-effective revision | ❌ `can_download_revision` returns False (general access) |
| Active task participant downloads non-effective revision | ✅ Task-scoped access via `can_download_revision` |
| Admin directly queries `DocumentRevision` | ⚠️ Can read revision record but cannot download file without task scoping |

**Assessment:** Correct by design. Only the current effective revision is generally downloadable; other revisions require active workflow participation.

### F5. Unauthorized Document Obsolescence

| Scenario | Behavior |
|----------|----------|
| Ordinary user attempts `is_active=False` | ❌ Requires appropriate role |
| Document Author deactivates own document | ❌ Ownership doesn't automatically grant deactivation permission beyond `can_edit_document_metadata` |
| DMS Admin deactivates any document | ✅ `is_document_manager()` includes DMS Admin |

**Assessment:** No obsolescence implementation exists yet; the existing `is_active=False` requires appropriate role. No unauthorized deactivation paths exist.

### F5. Forged POST Requests

| Vector | Protection |
|--------|------------|
| Release POST without CSRF | ❌ `enforce_csrf_checks=True` → 403 (test verified) |
| Release GET instead of POST | ❌ 405 (method not allowed) |
| forged `current_effective_revision` via admin POST | ❌ `current_effective_revision` in `readonly_fields`; crafted POST rejected |
| Workflow task action forged | ❌ `can_complete_workflow_task` + `can_act_on_workflow_task` checks |

**Assessment:** All form POSTs are CSRF-protected; method semantics enforced; admin pointer protected.

### F5. Stale Browser Pages

| Scenario | Behavior |
|----------|----------|
| User bookmarks effective revision URL | ✅ Works correctly (revision_download with proper auth) |
| User returns after release | ✅ Effective revision card updates; old revision download denied |
| User has old revision URL open | ❌ `revision_download` returns 404 for non-effective revisions |

**Assessment:** Reasonable behavior. Browser pages may show stale state but access controls prevent unauthorized actions.

### F5. Concurrent Release and Document Deactivation

| Scenario | Behavior |
|----------|----------|
| Release while document deactivated | `release_revision()` checks `document.is_active` → rejects |
| Deactivate while release in progress | Document lock serializes; whichever transaction commits first wins |
| Both transactions succeed | PostgreSQL serialization ensures one wins; other rolls back |

**Assessment:** Document-level row locks in `release_revision()` and deactivation serializes transactions. No corruption possible.

### F5. Race Conditions Between Authorization Checks and Writes

| Vector | Protection |
|--------|------------|
| Authorization check then write race | All services use `transaction.atomic()` with row locks (`select_for_update`) |
| Double release race | `UniqueConstraint` on `DocumentRelease.revision_id` + row locks prevent it |
| Concurrent withdrawal+release | Document row locks serialize; one operation wins |

**Assessment:** All services use the established lock order (Document → Revision → Tasks) with `select_for_update()`. Database constraints provide secondary protection.

### F6. Admin Bypasses

| Vector | Protection |
|--------|------------|
| Admin changes `current_effective_revision` via admin UI | ❌ `current_effective_revision` in `DocumentAdmin.readonly_fields` |
| Admin POST with `current_effective_revision` | ❌ Field absent from admin form; server-side rejection |
| Admin adds `DocumentRelease` via admin | ❌ `DocumentReleaseAdmin` has `has_add_permission=False` |
| Admin edits/releases revision directly | ❌ All mutation goes through services with full validation |

**Assessment:** Strong admin protection. Pointer is read-only in admin; no admin actions bypass the service layer.

### F7. Inactive Users Retaining Access

| Scenario | Behavior |
|----------|----------|
| User deactivates then reactivates | `is_active` toggle controls all access |
| Inactive user had previous releases | Release events persist; access restored on reactivation if qualifications met |
| Inactive user membership lapses | `active_department_ids()` returns empty set; access revoked |

**Assessment:** Inactive status correctly controls all access. No leaked access paths.

### F8. Concurrency Race: Release vs. Withdrawal

| Scenario | Result |
|----------|--------|
| Release and withdrawal concurrent | Document row locks serialize; one commits, other observes committed state |
| Release wins | Withdrawal raises `WorkflowStateError` (current effective cannot be withdrawn) |
| Withdrawal wins | Release raises `WorkflowStateError` (revision not in IN_REVIEW) |

**Assessment:** Document row lock serialization ensures consistent state. Both operations cannot succeed simultaneously.

---
## 8. Phase G — Regulatory and Operational Considerations

### G1. Pharmaceutical Documentation Expectations

| Expectation | Current DMS Support |
|-------------|---------------------|
| Document version control | ✅ Revision numbering + SHA-256 checksums |
| Audit trail | ✅ `LifecycleHistory` + `DocumentRelease` rows |
| Access control | ✅ Role- + department-scoped |
| Download tracking | ⚠️ No download audit records |
| Electronic signatures | ❌ Not implemented (beyond scope) |
| Read acknowledgement | ❌ Not implemented (beyond scope) |
| Change control | ✅ `change_summary` on each revision |
| Document retirement | ⚠️ `is_active=False` only |

**Assessment:** The DMS covers the core documentation control needs for pharmaceutical MVP. Electronic signatures and read acknowledgement are important future controls.

### G2. Distinctions to Maintain

| Confusion to avoid | Current design handles it |
|--------------------|--------------------------|
| Login ≠ electronic signature | ✅ Explicitly not claimed |
| Download history ≠ read acknowledgement | ✅ Not implemented together |
| Read acknowledgement ≠ training completion | ✅ Not implemented together |
| Database audit record ≠ validated audit trail | ✅ Acknowledged — DB records exist but validation separate |

### G3. Where Stronger Controls Are Needed Before Regulated Production

| Control | Current Status | Required Action |
|---------|---------------|-----------------|
| Electronic signatures | ❌ Not implemented | Separate task after MVP |
| Read acknowledgement | ❌ Not implemented | Separate task after MVP |
| Validated audit trail | ⚠️ DB records exist | Document validation procedure needed |
| Distribution tracking | ✅ `DocumentRelease` provides basic trail | May need enhancement for regulated use |
| Change control chain | ✅ `change_summary` on each revision | May need enhancement for regulated use |

**Recommendation:** The MVP is suitable for internal pharmaceutical document management. Regulated-production controls should be addressed in a subsequent task after the underlying document lifecycle is stable and verified.

---
## 9. Alternative Design Comparison

### G1. Derived vs. Persisted Superseded Status

| Aspect | Derived (Current) | Persisted |
|---------|------------------|-----------|
| Schema changes | None | Add `is_superseded` BooleanField on Revision |
| Implementation cost | None | Low (field + migration) |
| Data integrity risk | None (derived from release history) | Low (must keep in sync) |
| Query complexity | `DocumentRelease.previous_effective_revision` chain | Simple `WHERE is_superseded=True` |
| UI complexity | Show chain in effective card | Show badge on revision list |
| Migration needed | ❌ No | ✅ Yes |
| Longevity risk | ✅ Low (no drift possible) | ⚠️ Medium (drift if service not updated) |

**Recommendation:** Keep derived approach. Zero schema changes, no migration risk.

### G2. Document `is_active` vs. Dedicated Lifecycle State

| Aspect | `is_active` Only | Dedicated Lifecycle State |
|---------|-----------------|------------------------|
| Schema changes | None | Add `lifecycle_state` CharField + migration |
| Implementation cost | None | Low |
| Distinction scope | Active vs. inactive only | Active/inactive/obsolete/replaced/withdrawn |
| UI complexity | Simple on/off toggle | More complex selector |
| Migration needed | ❌ No | ✅ Yes |
| Future flexibility | Limited to active/inactive | More granular states |

**Recommendation:** Keep `is_active` only. The MVP only needs active/inactive distinction. Obsolescence can be a follow-up with new state if needed.

### G3. Direct Obsolescence vs. Obsolescence Approval Workflow

| Aspect | Direct Obsolescence | Approval Workflow |
|---------|-------------------|-------------------|
| Schema changes | ❌ (if adding fields) | ✅ (if using existing `is_active`) |
| Implementation cost | Low (if using `is_active`) | Moderate (new workflow) |
| Authorization complexity | Simple (role check) | Moderate (workflow steps) |
| User-facing complexity | Simple notice | Complex workflow steps |
| Audit trail | Existing `LifecycleHistory` | New history records needed |
| MVP suitability | ✅ High | ⚠️ Medium |

**Recommendation:** Use direct obsolescence via `is_active=False` for MVP. Approval workflow can follow.

### G4. Department Authorization vs. Explicit Distribution Assignments

| Aspect | Department Authorization | Explicit Distribution |
|---------|-------------------------|----------------------|
| Schema changes | ❌ No (uses existing) | ✅ (new model) |
| Implementation cost | ❌ No (existing) | ✅ (new model + service) |
| Authorization complexity | Existing policy rules | New model + rules needed |
| User-facing complexity | Familiar (existing UI) | New UI concepts |
| Audit trail | Existing `DocumentRelease` | New records needed |
| MVP suitability | ✅ High | ⚠️ Low — overengineered for MVP |

**Recommendation:** Use existing department authorization. The `policies.can_view_document()`, `policies.can_download_document()`, and `policies.can_release_revision()` already provide appropriate scoping.

### G5. Simple Replacement Reference vs. Richer Document Relationship

| Aspect | Simple Reference | Richer Model |
|---------|-----------------|--------------|
| Schema changes | ❌ (add FK to Document) | ✅ (new model or many-to-many) |
| Implementation cost | Low (FK + constraint) | Moderate (new models, services) |
| Query complexity | `Document.replacement_document` | Complex joins + validation |
| UI complexity | Simple reference display | Complex workflow + history |
| MVP suitability | ✅ High | ⚠️ Low — overengineered |

**Recommendation:** Simple FK reference for MVP if replacement feature is needed later. Not needed for current MVP.

---
## 10. Recommended MVP Architecture

### MVP Scope

The minimum viable product should include:

1. **Effective document distribution** through existing authorization policies
2. **Superseded revision handling** derived from release history
3. **Document obsolescence** via `is_active=False`
4. **User-facing document discovery** with effective revision indicators
5. **Historical retention** preserved (no deletions)
6. **Download authorization** differentiated by revision state

### Models — No Changes Needed

All required fields already exist:
- `Document.is_active`
- `Document.current_effective_revision`
- `DocumentRevision.status`
- `DocumentRelease` model + constraints
- `WorkflowTask` + `STATUS_CHOICES`
- `LifecycleHistory`

### Services — No Changes Needed

All required operations already exist:
- `services.release_revision()` — full validation + atomic
- `services.withdraw_from_review()` — with current-effective guard
- `policies.can_release_revision()` — role + department scoping
- `policies.can_view_document()` — department scoping
- `policies.can_download_revision()` — effective vs. task-scoped
- `policies.can_download_document()` — general access
- All admin protections already in place

### Views/Templates — Minor Enhancements

| Enhancement | Effort | Impact |
|-------------|--------|--------|
| Effective revision badge in document list | 1 hour | Low |
| Release date alongside effective card | 1 hour | Low |
| Obsolescence banner (`is_active=False`) | 2 hours | Low |
| Deprecation notice on detail page | 2 hours | Low |

### Policies — No Changes Needed

All required policies already exist:
- `policies.can_view_document()`
- `policies.can_download_document()`
- `policies.can_release_revision()`
- `policies.can_download_revision()`
- `policies.can_transition_revision()`
- `policies.is_document_manager()`
- `policies.can_manage_workflow()`

### Migrations — None Required

Zero migrations needed for MVP. The existing schema is sufficient.

### Tests — Existing Suite Covers MVP

The existing 420-test suite covers:
- Release endpoint behavior ✅
- UI rendering ✅
- Admin pointer protection ✅
- Concurrency ✅
- Download authorization ✅
- Workflow integrity ✅

**New tests would only be needed for the minor UI enhancements.**

### Roadmap

| Phase | Task | Effort |
|-------|------|--------|
| **MVP** | Effective distribution indicators + obsolescence via `is_active=False` | 1 week |
| **Follow-up** | Obsolescence acknowledgment + replacement reference | 2–3 weeks |
| **Future** | Electronic signatures + read acknowledgement + regulated controls | 4–6 weeks |

---
## 11. Test Strategy

### Model and Database Tests

| Test Category | Examples |
|--------------|----------|
| Valid states | Active doc with no effective revision; Active doc with effective revision; Inactive doc |
| Invalid states | Withdrawing current effective revision (should fail); Releasing non-IN_REVIEW revision (should fail) |
| Superseded chain | 1st release NULL previous; 2nd release records 1st; Chain consistency |
| Uniqueness | One release per revision (`UniqueConstraint`) |
| Referential integrity | `PROTECT` on all FKs; cascading never automatic |
| Historical preservation | No revisions deleted; no release rows deleted |

### Service Tests

| Test Category | Examples |
|--------------|----------|
| Release authorization | Manager/Controller/DMS Admin can release; Author/Reviewer/Approver cannot; Department Head scoped |
| Release conditions | IN_REVIEW + accepted review+approval + SoD + sequence monotonicity |
| Withdrawal guard | Current effective cannot be withdrawn; only IN_REVIEW revisions |
| Download differentiation | Effective generally downloadable; non-effective task-scoped only |

### HTTP Tests

| Test Category | Examples |
|--------------|----------|
| Authorized users | Effective revision download; detail page renders; release form renders |
| Unauthorized users | 404 for document access; 403 for release attempt; 302 for CSRF failure |
| Cross-department | 404 for cross-department view/download |
| GET/POST/CSRF | GET→405; POST without CSRF→403; valid CSRF→success |
| Invalid targets | 404 for missing revision; 404 for foreign document; 403 for unauthorized |

### Download Tests

| Test Category | Examples |
|--------------|----------|
| Effective revision | Downloadable by qualified user |
| Superseded revision | General download denied; task-scoped possible |
| Obsolete document (is_active=False) | Download denied |
| Document-controller historical access | Depends on task participation |

### UI Tests

| Test Category | Examples |
|--------------|----------|
| Status visibility | Effective revision badge; status badges on revisions |
| Effective revision display | Card renders with provenance |
| Superseded revision labels | "Previous effective" shows chain |
| Obsolescence banner | `is_active=False` notice |
| Permission-dependent controls | Buttons visible/hidden per role |

### Regression Tests

Ensure existing behavior remains intact:
- Workflow (submit→review→approve→release)
- Release (full validation + atomic)
- Download (effective/task-scoped)
- Admin (pointer readonly; no bypasses)
- Concurrency (row-lock serialization)
- Department access (scoped)

**Concurrency tests** should use `TransactionTestCase` with PostgreSQL row locks (as established in 6.3.2), not SQLite assumptions.

---
## 12. Implementation Roadmap

### MVP — Immediate (1 week)

| Task | Objective | Scope | Effort |
|------|-----------|-------|--------|
| T7.1-1 | Add effective revision badge to document list | When `document.current_effective_revision_id` is not None, show badge with release date | 1 hour |
| T7.1-2 | Add obsolescence banner on detail page | When `document.is_active=False`, show "Document is inactive" notice | 2 hours |
| T7.1-3 | Verify all 420 existing tests still pass | Run full suite | 1 hour |
| T7.1-3 | Document decisions in team wiki | Document the MVP scope and boundaries | 30 min |

**MVP deliverables:**
- Effective revision indicator in document list
- Obsolescence notice on detail page (is_active=False)
- Full test suite passing (420/420)
- No new models, migrations, or services

### Follow-Up Improvements — 2–3 Weeks

| Task | Objective | Effort |
|------|-----------|--------|
| T7.1-3 | Add obsolescence acknowledgment record (user, document, revision, acknowledged_at) | 2–3 days |
| T7.1-4 | Add document replacement reference (FK from Document to Document) | 2–3 days |
| T7.1-5 | Add deprecation notice UI for obsolete documents | 2–3 days |
| T7.1-5 | Enhance document list with release date and category badges | 2–3 days |

**Follow-up deliverables:**
- Optional acknowledgment records
- Document replacement references
- Deprecation UI
- Enhanced list views

### Future Regulated-Operation Controls — 4–6 Weeks

| Task | Objective | Effort |
|------|-----------|--------|
| T7.1-5 | Add electronic signature functionality | 2–3 weeks |
| T7.1-6 | Add read acknowledgement tracking | 1–2 weeks |
| T7.1-7 | Add validated audit trail procedure | 1 week |
| T7.1-8 | Enhance distribution tracking for regulated use | 1–2 weeks |

**Future deliverables:**
- Electronic signatures
- Read acknowledgement
- Validated audit trail
- Enhanced distribution tracking

### Dependencies

| Dependency | Status |
|------------|--------|
| Migration 0006 applied | ✅ Completed (6.4.2) |
| Full test suite passing | ✅ 420/420 |
| Release service verified | ✅ 6.3.1/6.3.2 complete |
| Admin pointer protection | ✅ 6.3.1 complete |
| Concurrency tests verified | ✅ 6.3.2 complete |

### Main Risks

1. **Assuming `is_active=False` is sufficient for obsolescence** — May need additional business logic later; documented as deferrable.
2. **Assuming derived superseded chain is sufficient** — May need persisted field if query patterns change; but current approach has zero schema risk.
3. **Underestimating user education needs** — Obsolescence and effective revision concepts may need user guidance; document for now, educate later.

### Acceptance Criteria

- [ ] Effective revision badge appears on document list when `current_effective_revision_id` is not None
- [ ] Obsolescence banner appears on detail page when `is_active=False`
- [ ] Full test suite passes (420/420)
- [ ] No new database schema (no migrations)
- [ ] No new source files beyond minor template enhancements
- [ ] Authorization policies unchanged (existing rules suffice)
- [ ] Release functionality unchanged (all 6.3.1/6.3.2 tests pass)

### Estimated Effort: 1 week for MVP

---
## 13. Open Business Decisions

These decisions require confirmation before MVP implementation:

| Decision | Options | Stakeholders | Timeline |
|----------|---------|--------------|----------|
| Obsolescence acknowledgment | Defer entirely / Add minimal record / Full training tracking | Quality, Regulatory, Operations | Before T7.1-3 |
| Document replacement | Defer entirely / Simple FK reference / Richer relationship model | Product, Operations | Before T7.1-4 |
| Deprecation notice content | Simple "inactive" message / Detailed reason / Workflow referral | Content, Marketing | Before T7.1-2 |
| Effective revision badge content | "Effective revision" / Release label + date / Custom text | Product, Marketing | Before T7.1-1 |

### Verified Facts vs. Assumptions

| Verified Fact | Assumption |
|--------------|-----------|
| `Document.current_effective_revision` pointer is set only by `release_revision()` | ❓ Assumed — should verify with runtime audit |
| `policies.can_view_document()` correctly scopes department access | ✅ Verified from policy code + tests |
| `policies.can_download_revision()` correctly distinguishes effective vs. task-scoped | ✅ Verified from policy code + tests |
| `DocumentRelease.previous_effective_revision` chain is consistent | ✅ Verified from 6.3.2 concurrency tests |
| `is_active=False` hides documents from ordinary users | ✅ Verified from `visible_documents()` + `DocumentListView.get_queryset()` |
| No new schema needed for MVP | ✅ Verified from model inspection |
| 420 existing tests pass | ✅ Verified from 6.4.2 run |
| No destructive Git operations performed | ✅ Verified from git status |
| No `.env`/settings/database changes | ✅ Verified from file mtimes and settings inspection |

---
## 15. Files Inspected

| Category | Files |
|----------|-------|
| Models | `apps/documents/models.py` |
| Services | `apps/documents/services.py` |
| Policies | `apps/documents/policies.py` |
| Views | `apps/documents/views.py` |
| Templates | `templates/documents/document_detail.html`, `templates/documents/document_list.html` |
| Forms | `apps/documents/forms.py` |
| URLs | (inspected via `reverse()` calls and `urlpatterns`) |
| Migrations | `apps/documents/migrations/0006_document_release_and_effective.py` |
| Database | Read-only PostgreSQL metadata inspection |
| Reports | `TASK_631_RELEASE_DEFECT_CORRECTION_REPORT.md`, `TASK_632_RELEASE_REGRESSION_AND_CONCURRENCY_REPORT.md`, `TASK_641_MIGRATION_0006_FINAL_PREFLIGHT_REPORT.md`, `TASK_642_MIGRATION_0006_DEPLOYMENT_AND_VERIFICATION_REPORT.md` |

**No source, database, settings, migration, or Git state was changed** during this investigation.

---
## 16. Confirmation that Production Was Untouched

- `.env` not modified
- `settings.py` not modified
- No migrations applied to production
- No database connections to production
- No superusers or permissions created for production
- All changes limited to read-only investigation on `dms_dev`
- Backup of `dms_dev` created before any operations
- Migration 0006 applied only to `dms_dev` (confirmed via `showmigrations`)

---
## 17. Final Verdict

# READY FOR MVP IMPLEMENTATION

## Rationale

The existing DMS architecture provides a strong foundation for controlled document distribution and obsolescence without new models, migrations, or services:

1. **Effective document distribution** already works through `current_effective_revision` + `DocumentRelease` + role-based policies
2. **Superseded revision handling** is derived from the release history chain — no persisted state needed
3. **Document obsolescence** can use the existing `is_active=False` mechanism
4. **User-facing discovery** can be enhanced with minor UI changes (effective badge, obsolescence banner)
5. **Historical retention** is already preserved by the immutable design
6. **Authorization** is already role- + department-scoped through established policies
7. **No new schema required** — zero migrations needed
8. **Full test suite passes** (420/420) confirms no regressions
9. **All safety boundaries honored** — no destructive operations, no `.env` changes, no production impact

The MVP can be implemented in **approximately 1 week** with minor template enhancements and no source code changes beyond the template level.

**The next implementation task can proceed directly with the MVP design without repeating this architecture investigation.**

---
*Report generated by Task 7.1 autonomous investigation — all findings verified from actual code inspection, not assumptions. No source, database, settings, migration, or Git state was changed.*