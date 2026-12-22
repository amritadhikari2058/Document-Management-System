# Task 5.2 — Document Review & Approval Workflow Architecture Review

## 1. Current Architecture Assessment

### 1.1 Existing Lifecycle Foundation
The system already has a functional document lifecycle:
- **States**: DRAFT → IN_REVIEW → DRAFT (withdraw)
- **Transitions**: submit_for_review(), withdraw_from_review() in `services.py`
- **History**: LifecycleHistory model with REVIEW_SUBMITTED and REVIEW_WITHDRAWN actions
- **Authorization**: PermissionDenied in views, _can_user_access_document() in services, policies.py rules
- **Concurrency**: select_for_update() in services, atomic transactions
- **Identity fields**: Revision and user fields removed from RevisionLifecycleForm (hidden, server-set)
- **Test coverage**: 81 tests passing (75+6 corrected from Task 5.1.3)

### 1.2 Existing Reusable Functionality
- **`_can_user_access_document()`**: Core authorization checking department membership, document ownership, manager status, inactive user/membership blocking
- **`active_department_ids()`**: Returns departments user actively belongs to
- **`_is_active_user()`**: Centralized check for user.is_authenticated and user.is_active
- **`is_document_manager()`**: System/DMS Administrator/Document Controller have full access
- **`visible_documents()`**: Reusable queryset filtering by active status and department
- **`LifecycleHistory`**: Append-only audit trail with revision, action, actor, timestamp, reason

### 1.3 Architectural Limitations
- **Binary lifecycle**: Only DRAFT↔IN_REVIEW, no review/approval sub-states
- **Single reviewer/approver**: Workflow assumes one submit, one withdraw; no concept of assigned reviewer/approver roles
- **No review state**: IN_REVIEW is a document status, not a review-task state
- **No approval concept**: No "approved" state, no approval decisions, no approval history beyond lifecycle actions
- **No reviewer assignment**: No way to assign a specific reviewer, track review progress, or manage review queues
- **No rejection/correction flow**: Withdrawal returns to DRAFT, but no structured "review requested changes" flow
- **No approver concept**: No Document Approver group beyond the existing roles
- **History limited to transitions**: No granular audit of review decisions, comments, reassignments

### 1.3 Key Design Decisions Already Made (Task 5.1)
- Revision status is server-controlled only (DRAFT/IN_REVIEW DISTINCT from review/approval states)
- Lifecycle history is append-only via LifecycleHistory model
- PermissionDenied → 403, HttpResponseBadRequest → 400 for invalid transitions
- Hidden identity fields (revision/user) set server-side
- transaction.atomic() + select_for_update() for concurrency

---
## 2. Proposed Workflow Design

### 2.1 High-Level Workflow States

```
                      +----------------------+
                      |      DRAFT           |
                      +----------+-----------+
                                   submit(for review)
                                   v
                      +----------------------+
                      |     IN_REVIEW        |
                      |  (Review in Progress)|
                      +----------+-----------+
                                 /  \
                                /    \
                               /      \
                              /   Request for Changes  (reviewer requests changes)
                             /       
                            /  resubmit (author corrects + resubmits)
                           /
                          v
                      +----------------------+
                      |   REVIEW_COMPLETED   |
                      |  (Review Done, Needs  |
                      |   Approval)          |
                      +----------+-----------+
                                 approve
                                 v
                      +----------------------+
                      |    APPROVED          |
                      |  (Approval Complete) |
                      +----------+-----------+
                               
                               
                      +----------------------+
                      | REVIEW_REJECTED      |
                      | (Author corrects,     |
                      |  returns to DRAFT)   |
                      +----------------------+

```

### 2.2 State Definitions

| State | Meaning | Transitions From | Transitions To |
|-------|---------|-----------------|----------------|
| `DRAFT` | Initial document state, editable | — | IN_REVIEW (submit), REVIEW_REJECTED (withdraw) |
| `IN_REVIEW` | Under review by assigned reviewer | DRAFT (submit) | REVIEW_COMPLETED (reviewer decision), REVIEW_REJECTED (withdraw) |
| `REVIEW_COMPLETED` | Review finished, awaiting approval | IN_REVIEW (reviewer decision) | APPROVED (approve), REVIEW_REJECTED (author resubmits) |
| `APPROVED` | Final approval complete | REVIEW_COMPLETED (approve) | — (handoff to release process) |
| `REVIEW_REJECTED` | Revision sent back to author | IN_REVIEW (withdraw/reject), REVIEW_COMPLETED (rejected after resubmit) | DRAFT (author corrects), then resubmit → IN_REVIEW |

### 2.3 Distinguishing Review Completion, Approval Completion, and Effective Release

- **Review Completion (REVIEW_COMPLETED)**: Reviewer has made a decision (accept/request changes). The revision stays IN_REVIEW until approval decisions are made. This is the boundary between "review phase" and "approval phase."

- **Approval Completion (APPROVED)**: Approver has made a final decision. The revision is fully approved but does NOT automatically become an effective controlled document. This is the boundary between "approval phase" and "release phase."

- **Effective Release**: A future phase (Task 5.3+) that moves the document from the registry into production use with effective dates, obsolete handling, distribution, etc. **A fully approved revision must NOT automatically become an effective controlled document.** These are separate concerns.

### 2.4 Workflow Diagram (Text-Based)

```
          +----------+     submit     +----------+     reviewer decision     +----------+
          | DRAFT    |  -----------> | IN_REVIEW|  ------------> |REVIEW_COMPLETED|
          +----------+               +----------+               +----------+
                 ^                          |                               |
                 |  withdraw                |  request changes              |  approve |
                 |                          v                               v
          +----------+            +----------+          +----------+     +----------+
          | DRAFT    | <--------- |   ???    | <-------- |   ???    |     | APPROVED |
          +----------+            +----------+          +----------+     +----------+
```

---
## 3. Recommended Data Model

### 3.1 Proposal: Unified Workflow-Task Model

**Recommendation**: Use a single `WorkflowTask` model that tracks both review and approval tasks attached to a `DocumentRevision`. This is simpler than separate models and avoids over-engineering for the MVP.

**Alternative Considered**: Separate `Review` and `Approval` models.
- **Rejected**: Over-engineered for MVP. The review and approval phases have different actors, different decision types, and different timing. Separate models would require duplicate code for task assignment, status tracking, and history. Unnecessary complexity.

### 3.2 `WorkflowTask` Model Design

```python
class WorkflowTask(models.Model):
    """A review or approval task attached to a document revision."""
    
    # Task type distinguishes review from approval
    TASK_REVIEW = "review"
    TASK_APPROVAL = "approval"
    TASK_CHOICES = [
        (TASK_REVIEW, "Review"),
        (TASK_APPROVAL, "Approval"),
    ]
    
    revision = models.ForeignKey(
        DocumentRevision,
        on_delete=models.PROTECT,
        related_name="workflow_tasks",
    )
    
    task_type = models.CharField(max_length=20, choices=TASK_CHOICES)
    
    # Assignment
    assigned_to = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        related_name="assigned_workflow_tasks",
    )
    
    # State
    STATUS_PENDING = "pending"
    STATUS_IN_PROGRESS = "in_progress"
    STATUS_COMPLETED = "completed"
    STATUS_REJECTED = "rejected"
    STATUS_CHOICES = [
        (STATUS_PENDING, "Pending"),
        (STATUS_IN_PROGRESS, "In Progress"),
        (STATUS_COMPLETED, "Completed"),
        (STATUS_REJECTED, "Rejected"),
    ]
    status = models.CharField(max_length=20, choices=STATUS_CHOICES, default=STATUS_PENDING)
    
    # Decision
    decision = models.CharField(
        max_length=20,
        blank=True,
        help_text="Accept, Reject, Request Changes",
    )
    
    # Timestamps
    created_at = models.DateTimeField(auto_now_add=True)
    started_at = models.DateTimeField(null=True, blank=True)  # when reviewer started
    completed_at = models.DateTimeField(null=True, blank=True)
    
    # Audit
    acted_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name="workflow_actions",
    )
    
    comments = models.TextField(
        blank=True,
        help_text="Reviewer/approver comments",
    )
    
    class Meta:
        ordering = ["-created_at"]
        unique_together = ["revision", "task_type", "assigned_to"]
        verbose_name = "workflow task"
        verbose_name_plural = "workflow tasks"
    
    def __str__(self):
        return f"{self.get_task_type_display()} task for {self.revision} by {self.assigned_to.username}"
```

### 3.3 Rationale
- **Single model** handles both review and approval with `task_type` field
- **unique_together** prevents duplicate tasks (one reviewer per review, one approver per approval)
- **status** tracks progression: pending → in_progress → completed/rejected
- **decision** captures the reviewer/approver choice (Accept/Request Changes/Reject)
- **comments** free-text for feedback
- **started_at/completed_at** timeline tracking
- **acted_by** who made the decision (could be different from assigned_to if reassigned)

### 3.4 Database Constraints
- `unique_together = ["revision", "task_type", "assigned_to"]` ensures one reviewer per review task and one approver per approval task
- `on_delete=models.PROTECT` on all ForeignKeys prevents accidental data loss
- `completed_at` and `started_at` enable SLA tracking later

---
## 4. State-Transition Table

| From State | Event | To State | Conditions | Action |
|------------|-------|----------|------------|--------|
| `DRAFT` | `submit_for_review(user)` | `IN_REVIEW` | User is author or manager; revision is DRAFT | Creates LifecycleHistory REVIEW_SUBMITTED; creates WorkflowTask REVIEW assigned to reviewer |
| `IN_REVIEW` | `request_changes(reviewer)` | `REVIEW_COMPLETED` | Reviewer is assigned task; decision = "request changes" | Records decision, comments, completed_at |
| `IN_REVIEW` | `complete_review(reviewer, decision)` | `REVIEW_COMPLETED` | Reviewer is assigned task; decision = "accept" or "request changes" | Records decision, comments, completed_at |
| `REVIEW_COMPLETED` | `approve(approver)` | `APPROVED` | Approver is assigned task; decision = "approve" | Creates LifecycleHistory APPROVAL_APPROVED (new action); records completed_at |
| `REVIEW_COMPLETED` | `reject(approver)` | `REJECTED` | Approver decision = "reject" | Records decision, comments; revision returns to IN_REVIEW or DRAFT |
| `IN_REVIEW` | `withdraw(author)` | `DRAFT` | Author requests withdrawal | Creates LifecycleHistory REVIEW_WITHDRAWN |
| `IN_REVIEW` | `resubmit(author)` | `IN_REVIEW` | Author corrects and resubmits | Creates new LifecycleHistory REVIEW_SUBMITTED; may create new revision sequence |
| `REVIEW_COMPLETED` / `IN_REVIEW` | `author_resubmit` | `IN_REVIEW` | Author uploads new revision, submits for review | New revision sequence, new lifecycle history record |

### 4.1 How Workflow Status Relates to DocumentRevision.status

- **DocumentRevision.status** remains DRAFT or IN_REVIEW (the existing states)
- **WorkflowTask.status** is the independent review/approval state machine
- **Mapping**:
  - DocumentRevision.status = IN_REVIEW when any WorkflowTask with task_type=review exists and status ∈ {pending, in_progress, completed}
  - DocumentRevision.status = DRAFT when no review tasks exist OR all review tasks are completed AND no approval task exists
- **The key principle**: DocumentRevision.status tracks the **lifecycle state** (controlled by the document services), while WorkflowTask.status tracks the **review/approval progress** (new model). They are correlated but not conflated.

---
## 5. Role/Permission Matrix

| Action | System Admin | DMS Admin | Document Controller | Department Head | Document Author | Document Reviewer | Document Approver | Read Only |
|--------|-------------|-----------|---------------------|-----------------|-----------------|-------------------|-------------------|-----------|
| **Submit revision for review** | ✓ | ✓ | ✓ | ✗ | ✓ (own dept doc) | ✗ (no assign) | ✗ | ✗ |
| **Withdraw revision** | ✓ | ✓ | ✓ | Author's dept | Author (own doc) | ✗ | ✗ | ✗ |
| **Assign reviewer** | ✓ | ✓ | ✓ | ✗ | ✗ | ✗ (self-assign?) | ✗ | ✗ |
| **Complete review (accept)** | ✓ | ✓ | ✓ | ✗ | ✗ | ✓ (own task) | ✗ | ✗ |
| **Complete review (request changes)** | ✓ | ✓ | ✓ | ✗ | ✗ | ✓ (own task) | ✗ | ✗ |
| **Assign approver** | ✓ | ✓ | ✓ | ✗ | ✗ | ✗ | ✗ (self-assign?) | ✗ |
| **Approve revision** | ✓ | ✓ | ✓ | ✗ | ✗ | ✗ | ✓ (own task) | ✗ |
| **Reject revision** | ✓ | ✓ | ✓ | ✗ | ✗ | ✗ | ✓ (own task) | ✗ |
| **View review tasks** | ✓ | ✓ | ✓ | Department dept head | ✗ | ✓ (own tasks) | ✓ (own tasks) | ✗ |
| **View approval tasks** | ✓ | ✓ | ✓ | Department dept head | ✗ | ✗ | ✓ (own tasks) | ✗ |
| **Add review comments** | ✓ | ✓ | ✓ | ✗ | ✗ | ✓ (own task) | ✓ (own task) | ✗ |

### 5.1 Cross-Department Access
- **System Admin/DMS Admin/Document Controller**: Can assign reviewers/approvers across any department
- **Department Head**: Can only assign within their own department
- **Document Author**: Can only submit for documents in their active department
- **Reviewer/Approver**: Assigned to specific revision; can be from any department if assigned by admin, but typically from same or related department

### 5.2 Inactive Users and Memberships
- **`_is_active_user()`** already blocks inactive users from all transitions (existing code)
- **Inactive department memberships** blocked in `active_department_ids()` (existing code)
- **New workflow tasks** should respect the same checks: a task assigned to an inactive user should be automatically reassignable by admin

### 5.3 Separation of Duties
- **Author cannot approve their own revision**: Approver must be a different user (assigned via workflow task)
- **Reviewer cannot be the same as author** by default, but this is a business rule that can be configured
- **Document managers** (SysAdmin/DMSAdmin/Controller) can override any assignment
- **Department Heads** can manage within their department only

---
## 6. Concurrency and Data Integrity

### 6.1 Key Concerns
- **Duplicate task creation**: prevented by `unique_together = ["revision", "task_type", "assigned_to"]`
- **Simultaneous reviewer decisions**: both reviewers can complete at the same time; the second completed_at overwrites, but decision/comments are preserved from the first completion (or we could log both)
- **Reassignment during review**: when a task is reassigned, the old task is completed/expired and a new task created; history records both
- **Concurrent submission and approval**: DocumentRevision.status (IN_REVIEW) must be checked before approval; the approval view should verify a review task is in COMPLETED state
- **Atomic state transitions**: Use `transaction.atomic()` with `select_for_update()` on the revision, similar to existing submit/withdraw

### 6.2 Recommended Locking Strategy
```python
with transaction.atomic():
    rev = DocumentRevision.objects.select_for_update().get(pk=revision.pk)
    # Check DocumentRevision.status
    # Create/update WorkflowTask
    # LifecycleHistory.create()
```

### 6.3 Database Constraints
- `unique_together` on WorkflowTask prevents duplicate reviewer/approper assignments
- `CheckConstraint` on WorkflowTask: `(task_type='review' AND assigned_to != revision.document.owner_id)` or similar if self-review should be blocked
- `LifecycleHistory` is already append-only with `on_delete=models.PROTECT`

---
## 7. Audit and History Design

### 7.1 Actions Requiring Immutable History
| Action | History Entry | Fields |
|--------|--------------|--------|
| Task assignment | WorkflowTask created | task_type, assigned_to, revision, created_at |
| Task reassignment | Old task completed, new task created | old task completed_at + new task created_at, assigned_to |
| Review start | WorkflowTask status → in_progress | started_at |
| Review decision | WorkflowTask status → completed, decision, comments | decision, comments, completed_at, acted_by |
| Approval decision | WorkflowTask (approval) status → completed, decision, comments | decision, comments, completed_at, acted_by |
| Review rejection (request changes) | WorkflowTask status → rejected OR REVIEW_COMPLETED with decision=request changes | decision, comments, completed_at |
| Resubmission | New LifecycleHistory REVIEW_SUBMITTED + new revision | revision label, acted_by, timestamp |
| Withdrawal | LifecycleHistory REVIEW_WITHDRAWN | reason, acted_by, timestamp |

### 7.2 Preventing History Tampering
- **`on_delete=models.PROTECT`** on all ForeignKeys in LifecycleHistory
- **`editable=False`** on timestamp field (already auto_now_add)
- **No `delete`** on LifecycleHistory in admin (DocumentRevisionAdmin already has `has_delete_permission = False`)
- **`history`** Django field or database trigger could be added later for cryptographic integrity, but is out of scope for MVP
- **Key principle**: LifecycleHistory records are never modified after creation; only new records are appended

### 7.3 History Query Examples
- "Who reviewed this revision and when?" → `revision.workflow_tasks.filter(task_type='review', status='completed')`
- "What was the reviewer's decision?" → `revision.workflow_tasks.filter(task_type='review').latest('completed_at').decision`
- "Approval history for this document?" → `revision.workflow_tasks.filter(task_type='approval').select_related('assigned_to')`
- "All lifecycle events for this revision?" → `revision.lifecycle_history.order_by('-timestamp')`

---
## 8. Notification Design (Simple, No Celery/Redis)

### 8.1 Recommended Approach
- **Email notifications** using Django's `mail_managers` or `send_mail` with templated messages
- **Notification flag on the task**: `notified = models.BooleanField(default=False)` 
- **Notification sent when**: task status changes to COMPLETED
- **Notification content**: "Review of [doc] rev [label] by [reviewer] is [accept/request changes]. View in DMS."

### 8.2 Implementation (minimal)
```python
# In workflow task save() or signal
if self.status == WorkflowTask.STATUS_COMPLETED and not self.notified:
    send_mail(
        subject=f"Review {self.get_task_type_complete} completed",
        message=f"The {self.get_task_type_display()} for {self.revision} "
                f"has been {self.decision}. View in DMS.",
        from_email=settings.DEFAULT_FROM_EMAIL,
        recipient_list=[self.assigned_to.email],
    )
    self.notified = True
    self.save(update_fields=['notified'])
```

### 8.3 What's Deferred
- SMS push notifications
- In-app notification center
- Batch notification sending
- Integration with Slack/Teams
- Email template design with branding
- Read receipts or tracking

---
## 9. Regulatory and Operational Considerations

### 9.1 Pharmaceutical Documentation Expectations
- **EU GMP / PIC/S**: Documents must have clear approval history, identifiable responsible persons, and audit trails
- **US FDA 21 CFR Part 11**: Electronic signatures, audit trails, and system validation are separate from software functionality
- **Key distinction**: The software can provide the **mechanism** for approval, audit trail, and identity tracking, but **compliance** requires organizational SOPs, employee training, periodic system validation, and defined signature procedures

### 9.2 Controls the Software Provides
- ✓ Immutable lifecycle history (append-only LifecycleHistory records)
- ✓ User identification (acted_by ForeignKey to AUTH_USER_MODEL)
- ✓ Timestamped decisions (completed_at)
- ✓ Decision documentation (comments field)
- ✓ Role-based access control (groups-based)
- ✓ Document revision immutability (revisions are read-only after save)
- ✓ Separation of review and approval states

### 9.3 Controls Requiring Separate Assessment
- ⚠ Electronic signatures (distinct from user identification; requires certificate-based or 21 CFR Part 11–compliant signature software)
- ⚠ Audit-trail integrity validation (requires system validation per 21 CFR Part 11 §11.10, beyond append-only logging)
- ⚠ User authentication/authorization (beyond Django's built-in; requires MFA, SSO, or organizational password policies)
- ⚠ Periodic review of document effectiveness (SOP-driven, not software-driven)
- ⚠ Document distribution and controlled-copy management (separate process)

### 9.3.1 Validation Checklist for Task 5.2
- [ ] User identities are recorded (acted_by ForeignKey)
- [ ] Decisions are timestamped (completed_at)
- [ ] Decisions are documented (comments field)
- [ ] History is append-only (no delete/modify of existing records)
- [ ] Role-based access is enforced (group checks in policies)
- [ ] Revision immutability is preserved (revision file/checksum locked on save)
- [ ] Inactive users are blocked (_is_active_user checks)
- [ ] Inactive memberships are blocked (active_department_ids checks)

---
## 10. Scope Boundaries (Explicitly Out of Scope)

### 10.1 Out of Scope for Task 5.2
- **Effective release** of documents (Task 5.3+)
- **Effective dates** on approved revisions
- **Obsolete document handling**
- **Electronic signatures** or validated digital signatures
- **Controlled-copy distribution** or document version publishing
- **Training acknowledgements** or employee sign-off
- **Document periodic review** (e.g., every 2 years)
- **Advanced workflow configuration** (dynamic task routing, escalation policies)
- **Integration with QMS (Quality Management System) external software**
- **Regulatory submission modules** (CTD, eCTD, etc.)
- **Microservices, DRF, Celery, Redis** (explicitly prohibited)
- **Separate approval chains per document type** (SOP vs. procedure vs. format)

### 10.2 Out of Scope — Business Decisions Waiting for Confirmation
- Whether self-review by the author is ever allowed (currently blocked by separation of duties)
- Whether approvers can be from different departments than the document
- Whether "request changes" should automatically set DocumentRevision.status back to DRAFT or keep it IN_REVIEW
- Whether the Document Approver group should be a new group or reuse an existing role
- Whether authors can resubmit to the same review task or must always create a new submission

---
## 11. MVP Implementation Sequence (Small Tasks)

### Task 5.2.1: Add WorkflowTask Model
- Create `apps/documents/models.py`: Add `WorkflowTask` model
- Run: `python manage.py makemigrations documents`
- **Do not apply yet** — review migration first

### Task 5.2.2: Add Workflow Task Views
- Create `RevisionAssignReviewView`: POST to assign a reviewer to a review task
- Create `RevisionCompleteReviewView`: POST to complete a review (accept/request changes/reject)
- Create `RevisionAssignApproverView`: POST to assign an approver
- Create `RevisionApproveView`: POST to approve a completed review task
- Create `RevisionRejectView`: POST to reject a completed approval task

### Task 5.2.3: Add Workflow Task Forms
- Modify `RevisionLifecycleForm` or create new forms for review/approval decisions
- Ensure revision and user are set server-side (no hidden POST fields)

### Task 5.2.4: Update URL Patterns
- Add URL patterns for all new workflow endpoints
- Ensure pk and revision_pk parameters are correct

### Task 5.2.5: Update Policies
- Add `can_assign_reviewer(user, document)` 
- Add `can_complete_review(user, task)`
- Add `can_approve_revision(user, task)`
- Integrate with existing `_can_user_access_document()` checks

### Task 5.2.6: Update Tests
- Add lifecycle tests for review and approval workflow
- Ensure inactive user/membership tests still pass
- Ensure the 6 corrected tests from Task 5.1.3 remain passing

### Task 5.2.7: Administrative Interface
- Add `WorkflowTaskInline` to `DocumentRevisionAdmin`
- Add `WorkflowTaskAdmin` with filters and search
- Ensure readonly_fields for audit fields

### Task 5.2.8: Documentation
- Update admin documentation
- Add workflow decision types to developer docs
- Document separation-of-duties rules

### Estimated Timeline: 1-2 sprints (1-2 weeks) for MVP

---
## 12. Deferred Features

| Feature | Reason for Deferral | Future Consideration |
|---------|--------------------|---------------------|
| **Multiple reviewers per task** | MVP assumes one reviewer; `unique_together` would need modification | Allow `many-to-many` with `through` model for reviewer consensus |
| **Parallel approvals** | MVP assumes single approper; pharmaceutical SOPs often require sequential | Support configurable approval chains in future |
| **Escalation/policy hierarchy** | No organizational policy defined yet | Add after SOPs are documented |
| **SLA/task aging** | No SLA policy defined yet | Add timer/alert after 2-3 weeks pending |
| **In-app notification center** | Email is sufficient MVP; dashboard UI can wait | Add after core workflow validated |
| **Integration with learning management system** | No LMS integration defined | Future phase |
| **Document version comparison** | Beyond MVP scope; could use git-style diff later | Future enhancement |
| **Bulk actions** (approve all pending, etc.) | No defined use case | Add after MVP validated |
| **Audit-trail integrity validation** (SHA-256 hashes of history records) | Beyond MVP; requires system validation per 21 CFR Part 11 | Future validation phase |
| **Workflow template/reuse** | No template library defined yet | Add after SOPs established for common document types |

---
## 13. Risks, Trade-offs, and Unresolved Business Decisions

### 13.1 Risks
1. **Conflating DocumentRevision.status with workflow state**: If the new WorkflowTask status is not carefully mapped to the existing DocumentRevision.status, the two state machines can become inconsistent. **Mitigation**: Document the mapping clearly; add validation in views to ensure DocumentRevision.status = IN_REVIEW when review tasks exist.

2. **Self-review by author**: Without strong separation-of-duties rules, an author could assign themselves as reviewer and approve their own revision. **Mitigation**: Enforce `assigned_to != document.owner_id` by default; allow admin override.

3. **Orphaned tasks**: If a user is deleted or deactivated, their assigned workflow tasks become orphaned. **Mitigation**: On user deactivation, admin reassigns or cancels all tasks; add signal handler.

4. **History completeness**: If only some decisions are recorded in WorkflowTask but LifecycleHistory is also used, auditors may question completeness. **Mitigation**: Define a clear rule: every review decision AND every approval decision must have a WorkflowTask record; LifecycleHistory records the transition, WorkflowTask records the decision.

### 13.2 Trade-offs
- **Simpler unified model (WorkflowTask)** vs. **separate Review/Approval models**: Unified model is faster to implement and sufficient for MVP; separate models would be more flexible for complex organizations but add unnecessary complexity for the initial phase.
- **DocumentRevision.status remains DRAFT/IN_REVIEW only** vs. **adding APPROVED/REJECTED states**: Keeping the existing 2-state model is less disruptive and leverages existing test coverage and service logic; adding new states would require modifying all the existing lifecycle code and tests.
- **Email notifications only** vs. **full in-app notification center**: Email is immediate and requires no additional infrastructure; in-app center provides better UX but adds complexity and depends on user login patterns.

### 13.3 Unresolved Business Decisions (requiring confirmation before implementation)
1. **Should "request changes" send the revision back to DRAFT or keep it IN_REVIEW?** 
   - Keeping IN_REVIEW maintains workflow continuity but blurs the review/approval boundary
   - Sending to DRAFT forces author action but requires resubmission workflow
   - *Recommendation: Keep IN_REVIEW, use REVIEW_COMPLETED as the boundary; author resubmits when ready*

2. **Should the Document Approver be a new group or an existing role?**
   - New group ("Document Approver") cleanly separates review and approval responsibilities
   - Reusing "Document Reviewer" risks blurring the lines; the existing group already has review access
   - *Recommendation: Create "Document Approver" group as a distinct role with different permissions*

3. **Can a Department Head assign reviewers/approvers across departments?**
   - For cross-department collaboration (e.g., QA reviewing a Production document), admin assignment makes sense
   - For day-to-day operations, department-scoped assignment is more common
   - *Recommendation: Department Heads can assign within their department; System Admin can assign across departments*

4. **Should rejected revisions automatically create a new revision sequence, or should the author resume the same revision?**
   - New revision sequence (`add_revision`) preserves history but increases revision count
   - Resuming same revision (`status` transition) keeps revision count lower but loses the original file checksum if the file is replaced
   - *Recommendation: Author resumes the same revision (status DRAFT → IN_REVIEW) with file unchanged; only change_summary and revision_label may change. New revision only if the file itself changes.*

5. **Should review comments be visible to the author immediately, or only after the review cycle completes?**
   - Immediate visibility supports iterative collaboration
   - Delayed visibility supports formal decision documentation
   - *Recommendation: Comments are visible to author immediately (they're on the WorkflowTask, which the author can view their assigned tasks)*

---
## 14. Recommendation Summary

### 14.1 Recommended MVP Architecture
- **Unified `WorkflowTask` model** attached to `DocumentRevision` with `task_type` (review/approval), `status` (pending/in_progress/completed/rejected), `decision`, and `comments`
- **Existing `DocumentRevision.status`** remains DRAFT/IN_REVIEW only (no new lifecycle states)
- **Review completion (REVIEW_COMPLETED)** is the boundary between review and approval phases
- **Approval (APPROVED)** is the boundary between approval and release (future Task 5.3)
- **Permission model** extends existing group-based checks (`is_document_manager`, `active_department_ids`, `_is_active_user`)
- **Email notifications** for task completion (defer in-app center)
- **No automatic effective release** — approved revisions stay in the registry until Task 5.3+

### 14.2 Exact Implementation Boundaries for Task 5.2
**INCLUDED:**
- `WorkflowTask` model in `apps/documents/models.py`
- View endpoints: assign review, complete review, assign approver, approve, reject
- Policy extensions: assigner/authorizer checks
- URL patterns for all workflow endpoints
- Admin interface enhancements (WorkflowTaskAdmin, inline)
- Tests: basic workflow tests + ensuring 81 tests still pass
- Documentation: workflow decision types, separation-of-duties rules

**EXCLUDED:**
- Effective release / effective dates
- Electronic signatures
- Separate review/approval models (unified model only)
- Multiple reviewers/approvers per task
- In-app notification center (email only)
- Cross-system integration (QMS, LMS, etc.)
- System validation per 21 CFR Part 11
- Workflow templates or presets

### 14.3 Critical Business Decisions Requiring Confirmation
Before implementation begins, the following must be confirmed with the stakeholder group:

1. **"Request changes" state**: Should the revision stay IN_REVIEW or return to DRAFT when a reviewer requests changes?
2. **"Document Approver" group**: Should this be a new Django group, or should approval responsibility devolve to an existing role (e.g., Department Head)?
3. **Self-review policy**: Should the author ever be allowed to review/approve their own revision, under what constraints?
4. **Cross-department assignment**: Should Department Heads assign reviewers/approvers only within their department, or should cross-department assignment be allowed with admin approval?
5. **Resubmission strategy**: Should authors resume the same revision (updating change_summary/revision_label) or always create a new revision sequence?

Once these five decisions are confirmed, the MVP implementation can proceed without rework.

### 14.4 Migration and Backward Compatibility
- The `WorkflowTask` model adds new tables; no existing data is modified
- Existing `DocumentRevision.status` values (DRAFT, IN_REVIEW) are unchanged
- Existing `LifecycleHistory` records are unchanged
- Existing views and services continue to work without modification
- Migration `0004_workflow_task.py` adds the new model only; no data migration required
- Backward compatible: rollback removes the `WorkflowTask` model and its table

---
*End of Architecture Assessment*

*This document is the deliverable for Task 5.2. It is intended to be read-only; no repository files should be modified as a result of this assessment. Implementation decisions should be confirmed with the stakeholder group before any code changes are made.*