"""Transactional operations for the Document Registry.

Two groups of services live here:

* Registry services (documents, revisions) and the Task 5.1 lifecycle
  transitions (``submit_for_review`` / ``withdraw_from_review``).
* The review and approval workflow services (assignment, reassignment,
  starting and completing tasks).

Every workflow-changing service runs inside ``transaction.atomic()`` and takes
its locks in one fixed order:

1. ``DocumentRevision`` (``select_for_update``) - read the task's revision id
   without a lock first, if a task id is the entry point.
2. ``WorkflowTask`` rows in ascending primary-key order.
3. History / state writes.

The revision row is therefore always locked before any task row, which makes
the order total and prevents lock-order deadlocks between competing services.

Registry services that additionally mutate the ``Document`` row
(``add_revision`` and ``release_revision``) take the Document lock first and
then the revision lock, so the global order across the whole module is
Document -> DocumentRevision -> WorkflowTask; no service acquires locks in
the reverse order.
"""

from __future__ import annotations

from django.core.exceptions import PermissionDenied, ValidationError
from django.db import transaction
from django.db.models import Max
from django.utils import timezone

from .models import Document, DocumentRevision, LifecycleHistory, WorkflowTask


# ---------------------------------------------------------------------------
# Domain exceptions
# ---------------------------------------------------------------------------
# The view layer can map these onto HTTP responses without inspecting strings:
#   WorkflowPermissionDenied -> 403
#   WorkflowStateError       -> 409 / 400 (wrong lifecycle state)
#   WorkflowValidationError  -> 400 (invalid input)


class WorkflowError(Exception):
    """Base class for review/approval workflow failures."""


class WorkflowStateError(WorkflowError):
    """The requested transition is not valid for the current state."""


class WorkflowPermissionDenied(PermissionDenied, WorkflowError):
    """The acting user may not perform the requested workflow operation."""


class WorkflowValidationError(ValidationError, WorkflowError):
    """The request is well-formed but violates a workflow rule."""


# ---------------------------------------------------------------------------
# Locking helpers
# ---------------------------------------------------------------------------


def _lock_revision(revision_id: int) -> DocumentRevision:
    """Lock one revision row. Always the first lock of an operation."""
    return DocumentRevision.objects.select_for_update().get(pk=revision_id)


def _lock_task(task_id: int) -> WorkflowTask:
    """Lock one task row. Always taken after the revision row."""
    return WorkflowTask.objects.select_for_update().get(pk=task_id)


def _task_revision_id(task_id: int) -> int:
    """Read a task's revision id without taking a row lock."""
    return WorkflowTask.objects.values_list("revision_id", flat=True).get(
        pk=task_id
    )


def _active_tasks(revision, task_type: str, cycle_sequence: int):
    return WorkflowTask.objects.filter(
        revision=revision,
        task_type=task_type,
        cycle_sequence=cycle_sequence,
        status__in=WorkflowTask.ACTIVE_STATUSES,
    )


def _completed_accepted_review(
    revision: DocumentRevision, cycle_sequence: int
) -> WorkflowTask | None:
    """The accepted review task for one revision cycle, if it exists."""
    return (
        WorkflowTask.objects.filter(
            revision=revision,
            task_type=WorkflowTask.REVIEW,
            cycle_sequence=cycle_sequence,
            status=WorkflowTask.COMPLETED,
            decision=WorkflowTask.ACCEPT,
        )
        .order_by("-completed_at", "-pk")
        .first()
    )


# ---------------------------------------------------------------------------
# Validation helpers
# ---------------------------------------------------------------------------


def _require_active_user(user) -> None:
    from . import policies

    if not policies._is_active_user(user):
        raise WorkflowPermissionDenied("An active user account is required.")


def _validate_assignee(
    assignee, document: Document, task_type: str, *, actor
) -> None:
    """Reject ineligible reviewers/approvers before any row is written.

    The authoritative eligibility and department-scope rules live in
    ``policies.can_be_workflow_assignee``. Callers invoke this only while
    holding the revision row lock.
    """
    from . import policies

    if assignee is None:
        raise WorkflowValidationError("An assignee is required.")
    if not policies._is_active_user(assignee):
        raise WorkflowValidationError(
            "The assignee must be an active user account."
        )
    if assignee.pk == document.owner_id:
        raise WorkflowValidationError(
            "The document author cannot review or approve their own revision."
        )
    if not policies.has_workflow_role(assignee, task_type):
        raise WorkflowValidationError(
            "The assignee does not hold the required workflow role."
        )
    if not policies.can_be_workflow_assignee(
        assignee, document, task_type, actor=actor
    ):
        raise WorkflowValidationError(
            "The assignee is outside the department scope allowed to the "
            "acting user."
        )


def _ensure_task_slot_available(
    revision: DocumentRevision, task_type: str, cycle_sequence: int
) -> None:
    """At most one completed and one active task per type and cycle."""
    label = "review" if task_type == WorkflowTask.REVIEW else "approval"
    if WorkflowTask.objects.filter(
        revision=revision,
        task_type=task_type,
        cycle_sequence=cycle_sequence,
        status=WorkflowTask.COMPLETED,
    ).exists():
        raise WorkflowStateError(
            f"A completed {label} task already exists for this workflow "
            "cycle; a new cycle requires another submission."
        )
    if _active_tasks(revision, task_type, cycle_sequence).exists():
        raise WorkflowStateError(
            "An active task of this type already exists for the cycle."
        )


def _cancel_active_tasks(revision: DocumentRevision, now) -> None:
    """Cancel remaining active tasks for a revision in primary-key order."""
    active_tasks = (
        WorkflowTask.objects.select_for_update()
        .filter(
            revision=revision,
            status__in=WorkflowTask.ACTIVE_STATUSES,
        )
        .order_by("pk")
    )
    for task in active_tasks:
        task.status = WorkflowTask.CANCELLED
        task.cancelled_at = now
        task.save(update_fields=["status", "cancelled_at"])


def _ensure_separate_reviewer(review: WorkflowTask, approver) -> None:
    """Reviewer and approver of one cycle must be different people."""
    reviewer_id = review.acted_by_id or review.assigned_to_id
    if reviewer_id == approver.pk:
        raise WorkflowValidationError(
            "The reviewer and approver for a workflow cycle must be "
            "different people."
        )


def _assert_task_startable(
    task: WorkflowTask,
    user,
    revision: DocumentRevision,
) -> None:
    """Re-check identity, role, state and task access under lock."""
    from . import policies

    if not policies._is_active_user(user):
        raise WorkflowPermissionDenied("An active user account is required.")
    if task.assigned_to_id != user.pk:
        raise WorkflowPermissionDenied(
            "Only the user assigned to this task can start it."
        )
    if not policies.has_workflow_role(user, task.task_type):
        raise WorkflowPermissionDenied(
            "You no longer hold the workflow role required for this task."
        )
    if task.status not in WorkflowTask.ACTIVE_STATUSES:
        raise WorkflowStateError("Only a pending task can be started.")
    if revision.document.owner_id == user.pk:
        raise WorkflowPermissionDenied(
            "The document author cannot review or approve their own revision."
        )
    if revision.status != DocumentRevision.IN_REVIEW:
        raise WorkflowStateError("The revision is not in review.")
    if task.cycle_sequence != revision.current_workflow_cycle:
        raise WorkflowStateError(
            "This task belongs to a previous workflow cycle."
        )
    if not policies.can_start_workflow_task(
        user, task, revision=revision
    ):
        raise WorkflowPermissionDenied(
            "You are not authorised to start this task."
        )


def _assert_task_completable(
    task: WorkflowTask,
    user,
    revision: DocumentRevision,
    expected_type: str,
) -> None:
    """Re-check type, role, state, assignment and SoD under lock."""
    from . import policies

    if task.task_type != expected_type:
        raise WorkflowValidationError(
            f"This task is not a {expected_type} task."
        )
    if not policies._is_active_user(user):
        raise WorkflowPermissionDenied("An active user account is required.")
    if not policies.has_workflow_role(user, task.task_type):
        raise WorkflowPermissionDenied(
            "You no longer hold the workflow role required for this task."
        )
    if task.status not in WorkflowTask.ACTIVE_STATUSES:
        raise WorkflowStateError(
            "This task is already closed and cannot be completed again."
        )
    if task.assigned_to_id != user.pk:
        raise WorkflowPermissionDenied(
            "Only the user assigned to this task can complete it."
        )
    if revision.document.owner_id == user.pk:
        raise WorkflowPermissionDenied(
            "The document author cannot review or approve their own revision."
        )
    if revision.status != DocumentRevision.IN_REVIEW:
        raise WorkflowStateError("The revision is not in review.")
    if task.cycle_sequence != revision.current_workflow_cycle:
        raise WorkflowStateError(
            "This task belongs to a previous workflow cycle."
        )
    if not policies.can_complete_workflow_task(
        user, task, revision=revision
    ):
        raise WorkflowPermissionDenied(
            "You are not authorised to complete this task."
        )


def _create_task(
    *,
    revision: DocumentRevision,
    assignee,
    actor,
    task_type: str,
    cycle_sequence: int,
    reason: str = "",
) -> WorkflowTask:
    """Insert one task for an already locked revision.

    The caller must hold the revision row lock and have verified the actor's
    assignment permission.
    """
    _validate_assignee(
        assignee, revision.document, task_type, actor=actor
    )

    if task_type == WorkflowTask.APPROVAL:
        review = _completed_accepted_review(revision, cycle_sequence)
        if review is None:
            raise WorkflowStateError(
                "Approval cannot be assigned before the review is accepted."
            )
        _ensure_separate_reviewer(review, assignee)

    _ensure_task_slot_available(revision, task_type, cycle_sequence)

    return WorkflowTask.objects.create(
        revision=revision,
        task_type=task_type,
        assigned_to=assignee,
        assigning_user=actor,
        cycle_sequence=cycle_sequence,
        status=WorkflowTask.PENDING,
        assignment_reason=(reason or "").strip(),
    )


# ---------------------------------------------------------------------------
# Registry services
# ---------------------------------------------------------------------------


def create_document_with_initial_revision(
    *,
    document: Document,
    uploaded_file,
    revision_label: str,
    change_summary: str,
    uploaded_by,
) -> tuple[Document, DocumentRevision]:
    """Persist a document and its mandatory first revision together.

    The database transaction guarantees that a document is never visible
    without its initial controlled file.
    """
    with transaction.atomic():
        document.full_clean()
        document.save()

        revision = DocumentRevision(
            document=document,
            sequence=1,
            revision_label=revision_label,
            file=uploaded_file,
            change_summary=change_summary,
            uploaded_by=uploaded_by,
        )
        revision.full_clean()
        revision.save()

    return document, revision


def add_revision(
    *,
    document: Document,
    uploaded_file,
    revision_label: str,
    change_summary: str,
    uploaded_by,
) -> DocumentRevision:
    """Append an immutable revision with the next sequential number.

    ``select_for_update`` serialises concurrent uploads for the same document,
    and the unique constraints on ``(document, sequence)`` and the
    case-insensitive ``(document, revision_label)`` pair are the final
    database-level guard.

    A new revision always starts its own workflow counter at ``0``.
    """
    with transaction.atomic():
        locked_document = Document.objects.select_for_update().get(
            pk=document.pk
        )
        highest = locked_document.revisions.aggregate(
            highest=Max("sequence")
        )["highest"]
        next_sequence = (highest or 0) + 1

        revision = DocumentRevision(
            document=locked_document,
            sequence=next_sequence,
            revision_label=revision_label,
            file=uploaded_file,
            change_summary=change_summary,
            uploaded_by=uploaded_by,
        )
        revision.full_clean()
        revision.save()

    return revision


# ---------------------------------------------------------------------------
# Lifecycle services (Task 5.1, extended with the workflow cycle)
# ---------------------------------------------------------------------------


def submit_for_review(
    *,
    revision: DocumentRevision,
    user,
    reviewer,
    assignment_reason: str = "",
) -> WorkflowTask:
    """Compatibility entry point; a reviewer is mandatory.

    Submission always creates the review task for the new workflow cycle.
    There is deliberately no path that moves a revision to IN_REVIEW without
    an assigned reviewer.
    """
    return submit_revision_for_review(
        revision=revision,
        user=user,
        reviewer=reviewer,
        assignment_reason=assignment_reason,
    )


def submit_revision_for_review(
    *,
    revision: DocumentRevision,
    user,
    reviewer,
    assignment_reason: str = "",
) -> WorkflowTask:
    """Submit a draft and create its review task in one transaction.

    Verifies inside one transaction, under the revision row lock:
    - the acting user is active and authorised to submit the revision;
    - the revision is in DRAFT state (re-checked under the row lock);
    - the reviewer is an active, eligible holder of the Document Reviewer
      role and is not the document author;
    - ``current_workflow_cycle`` is incremented exactly once;
    - exactly one ``LifecycleHistory`` record and exactly one active review
      ``WorkflowTask`` for the new cycle are created.

    Any failure rolls back the whole submission, including the cycle
    increment, status change and history record.
    """
    from . import policies

    if not policies._is_active_user(user):
        raise WorkflowPermissionDenied("User account is inactive.")
    if reviewer is None:
        raise WorkflowValidationError(
            "A reviewer must be assigned when submitting for review."
        )

    with transaction.atomic():
        rev = _lock_revision(revision.pk)
        document = rev.document

        if not policies.can_transition_revision(user, document):
            raise WorkflowPermissionDenied(
                "User is not authorised to submit this revision for review."
            )

        if rev.status != DocumentRevision.DRAFT:
            raise WorkflowStateError(
                f"Revision is in {rev.status} state, not DRAFT."
            )

        # Validate the reviewer before mutating the revision so an invalid
        # assignment can never leave a half-submitted cycle behind.
        _validate_assignee(
            reviewer, document, WorkflowTask.REVIEW, actor=user
        )

        # The revision counter is authoritative: one increment per successful
        # DRAFT -> IN_REVIEW transition, performed under the revision lock.
        rev.current_workflow_cycle += 1
        rev.status = DocumentRevision.IN_REVIEW
        rev.save(update_fields=["status", "current_workflow_cycle"])

        LifecycleHistory.objects.create(
            revision=rev,
            previous_status=DocumentRevision.DRAFT,
            new_status=DocumentRevision.IN_REVIEW,
            action=LifecycleHistory.REVIEW_SUBMITTED,
            acted_by=user,
        )

        task = _create_task(
            revision=rev,
            assignee=reviewer,
            actor=user,
            task_type=WorkflowTask.REVIEW,
            cycle_sequence=rev.current_workflow_cycle,
            reason=assignment_reason,
        )

    # Keep the caller's instance in step with the committed row.
    revision.status = rev.status
    revision.current_workflow_cycle = rev.current_workflow_cycle
    return task


def withdraw_from_review(
    *,
    revision: DocumentRevision,
    user,
    reason: str,
) -> None:
    """Transition a revision from IN_REVIEW to DRAFT.

    Verifies:
    - user is active and authorised;
    - revision is in IN_REVIEW state;
    - revision is not the document's current effective revision (the pointer
      is controlled exclusively by ``release_revision`` and its immutable
      history; withdrawing an effective revision would silently leave
      ``Document.current_effective_revision`` pointing at a DRAFT row);
    - reason is provided and non-empty;
    - every active workflow task for the revision is cancelled so it can never
      be completed afterwards (historical rows are retained);
    - exactly one ``REVIEW_WITHDRAWN`` history record is written;
    - the workflow cycle counter is unchanged.
    """
    from . import policies

    if not policies._is_active_user(user):
        raise WorkflowPermissionDenied("User account is inactive.")

    reason = (reason or "").strip()
    if not reason:
        raise WorkflowValidationError("A withdrawal reason is required.")

    with transaction.atomic():
        # Lock the Document row before the revision row (the module-wide lock
        # order: Document -> DocumentRevision -> WorkflowTask), so the
        # effective-revision check below cannot race with a concurrent
        # release, which locks both rows in the same order.
        document = Document.objects.select_for_update().get(
            pk=revision.document_id
        )
        rev = _lock_revision(revision.pk)

        if not policies.can_transition_revision(user, document):
            raise WorkflowPermissionDenied(
                "User is not authorised to withdraw this revision."
            )

        if rev.status != DocumentRevision.IN_REVIEW:
            raise WorkflowStateError(
                f"Revision is in {rev.status} state, not IN_REVIEW."
            )

        if document.current_effective_revision_id == rev.pk:
            raise WorkflowStateError(
                "The current effective revision cannot be withdrawn from "
                "review; it is controlled by the release service."
            )

        # Cancel active assignments in primary-key order (after the revision
        # lock) so they cannot be completed once the revision is back in DRAFT.
        _cancel_active_tasks(rev, timezone.now())

        rev.status = DocumentRevision.DRAFT
        rev.save(update_fields=["status"])

        LifecycleHistory.objects.create(
            revision=rev,
            previous_status=DocumentRevision.IN_REVIEW,
            new_status=DocumentRevision.DRAFT,
            action=LifecycleHistory.REVIEW_WITHDRAWN,
            acted_by=user,
            reason=reason,
        )

    revision.status = rev.status


# ---------------------------------------------------------------------------
# Workflow assignment services
# ---------------------------------------------------------------------------


def assign_reviewer(
    *,
    revision: DocumentRevision,
    reviewer,
    actor,
    reason: str = "",
) -> WorkflowTask:
    """Create the review task for the revision's current cycle."""
    return _assign_task(
        revision=revision,
        assignee=reviewer,
        actor=actor,
        task_type=WorkflowTask.REVIEW,
        reason=reason,
    )


def assign_approver(
    *,
    revision: DocumentRevision,
    approver,
    actor,
    reason: str = "",
) -> WorkflowTask:
    """Create the approval task, which requires an accepted review."""
    return _assign_task(
        revision=revision,
        assignee=approver,
        actor=actor,
        task_type=WorkflowTask.APPROVAL,
        reason=reason,
    )


def _assign_task(
    *,
    revision: DocumentRevision,
    assignee,
    actor,
    task_type: str,
    reason: str = "",
) -> WorkflowTask:
    from . import policies

    _require_active_user(actor)

    with transaction.atomic():
        rev = _lock_revision(revision.pk)

        if not policies.can_manage_workflow(actor, rev.document):
            raise WorkflowPermissionDenied(
                "You are not authorised to assign workflow tasks."
            )
        if rev.status != DocumentRevision.IN_REVIEW:
            raise WorkflowStateError(
                "Workflow tasks can only be assigned while the revision is "
                "in review."
            )
        if rev.current_workflow_cycle < 1:
            raise WorkflowStateError(
                "The revision has no active workflow cycle."
            )

        return _create_task(
            revision=rev,
            assignee=assignee,
            actor=actor,
            task_type=task_type,
            cycle_sequence=rev.current_workflow_cycle,
            reason=reason,
        )


def reassign_workflow_task(
    *,
    task: WorkflowTask,
    assignee,
    actor,
    reason: str = "",
) -> WorkflowTask:
    """Supersede an active task and create its replacement.

    The original row keeps its assignee, assigning user, cycle and timestamps;
    only its status and ``superseded_at`` change. A brand-new row records the
    new assignment, so assignment history is never overwritten.
    """
    from . import policies

    _require_active_user(actor)

    # Read the revision id without a lock, then lock revision before task.
    revision_id = _task_revision_id(task.pk)

    with transaction.atomic():
        rev = _lock_revision(revision_id)
        locked = _lock_task(task.pk)

        if not policies.can_manage_workflow(actor, rev.document):
            raise WorkflowPermissionDenied(
                "You are not authorised to reassign workflow tasks."
            )
        if rev.status != DocumentRevision.IN_REVIEW:
            raise WorkflowStateError(
                "Workflow tasks can only be reassigned while the revision is "
                "in review."
            )
        if locked.status not in WorkflowTask.ACTIVE_STATUSES:
            raise WorkflowStateError(
                "Only an active task can be reassigned; closed tasks are "
                "historical records."
            )
        if locked.cycle_sequence != rev.current_workflow_cycle:
            raise WorkflowStateError(
                "This task belongs to a previous workflow cycle."
            )
        if WorkflowTask.objects.filter(
            revision=rev,
            task_type=locked.task_type,
            cycle_sequence=locked.cycle_sequence,
            status=WorkflowTask.COMPLETED,
        ).exists():
            raise WorkflowStateError(
                "A completed task of this type already exists for this "
                "workflow cycle."
            )

        _validate_assignee(
            assignee, rev.document, locked.task_type, actor=actor
        )

        if locked.task_type == WorkflowTask.APPROVAL:
            review = _completed_accepted_review(rev, locked.cycle_sequence)
            if review is None:
                raise WorkflowStateError(
                    "Approval cannot be assigned before the review is "
                    "accepted."
                )
            _ensure_separate_reviewer(review, assignee)

        now = timezone.now()
        locked.status = WorkflowTask.SUPERSEDED
        locked.superseded_at = now
        locked.save(update_fields=["status", "superseded_at"])

        return WorkflowTask.objects.create(
            revision=rev,
            task_type=locked.task_type,
            assigned_to=assignee,
            assigning_user=actor,
            cycle_sequence=locked.cycle_sequence,
            status=WorkflowTask.PENDING,
            assignment_reason=(reason or "").strip(),
        )


# ---------------------------------------------------------------------------
# Task progress and decisions
# ---------------------------------------------------------------------------


def start_workflow_task(*, task: WorkflowTask, user) -> WorkflowTask:
    """Move a pending task to in-progress for its assigned user."""
    _require_active_user(user)

    revision_id = _task_revision_id(task.pk)

    with transaction.atomic():
        rev = _lock_revision(revision_id)
        locked = _lock_task(task.pk)

        # Validate identity, role, state, cycle and task access before the
        # idempotent return for an already in-progress task.
        _assert_task_startable(locked, user, rev)
        if locked.status == WorkflowTask.IN_PROGRESS:
            # Starting twice is harmless and must not create new history.
            return locked

        locked.status = WorkflowTask.IN_PROGRESS
        locked.started_at = timezone.now()
        locked.save(update_fields=["status", "started_at"])

    return locked


# ---------------------------------------------------------------------------
# Release service (Task 6.2)
# ---------------------------------------------------------------------------


def release_revision(
    *,
    revision: DocumentRevision,
    released_by,
    reason: str = "",
) -> DocumentRelease:
    """Release an approved revision, making it the current effective revision.

    This is the single service entry point for all release operations.

    Lock order (taken inside one ``transaction.atomic()``):
      1. Document row (``select_for_update``)
      2. Revision row (``select_for_update``)

    WorkflowTask rows are NOT locked by this service; the accepted review and
    approval tasks are read with plain queries after the locks above are
    held.  That is safe because every task-mutating service (assign,
    reassign, start, complete, cancel) acquires the revision row lock first,
    so holding the revision lock serialises this service against all
    workflow-task changes for the same revision.

    All release conditions (document/revision state, workflow completion in
    the current cycle, separation of duties, authorization policy, sequence
    monotonicity and not-already-released) are rechecked after acquiring the
    locks.  The DocumentRelease event and the
    ``Document.current_effective_revision`` update are written in the same
    transaction, so any failure rolls back both together.  The lock order
    Document -> Revision -> (no task rows) is consistent with the rest of the
    module and introduces no lock-order cycle.

    Returns the created DocumentRelease record.

    Raises:
      WorkflowPermissionDenied: if the user is not authorised.
      WorkflowStateError: if the revision is not eligible for release.
    """
    from . import policies
    from .models import DocumentRelease

    with transaction.atomic():
        # 1. Lock the Document row
        document = Document.objects.select_for_update().get(pk=revision.document_id)

        # 2. Lock the Revision row (already held by caller, but re-fetch for safety)
        rev = DocumentRevision.objects.select_for_update().get(pk=revision.pk)

        # 3. Verify the revision belongs to the locked document
        if rev.document_id != document.id:
            raise WorkflowStateError(
                "The target revision does not belong to this document."
            )

        # 4. Revalidate all conditions after acquiring locks

        # Document must be active
        if not document.is_active:
            raise WorkflowStateError("The document is not active.")

        # Revision must be IN_REVIEW
        if rev.status != DocumentRevision.IN_REVIEW:
            raise WorkflowStateError(
                f"The revision is in {rev.status} state, not IN_REVIEW."
            )

        # Current workflow cycle must have accepted review task
        accepted_review = (
            WorkflowTask.objects.filter(
                revision=rev,
                task_type=WorkflowTask.REVIEW,
                cycle_sequence=rev.current_workflow_cycle,
                status=WorkflowTask.COMPLETED,
                decision=WorkflowTask.ACCEPT,
            )
            .order_by("-completed_at", "-pk")
            .first()
        )
        if accepted_review is None:
            raise WorkflowStateError(
                "The current workflow cycle has no accepted review task."
            )

        # Current workflow cycle must have accepted approval task
        accepted_approval = (
            WorkflowTask.objects.filter(
                revision=rev,
                task_type=WorkflowTask.APPROVAL,
                cycle_sequence=rev.current_workflow_cycle,
                status=WorkflowTask.COMPLETED,
                decision=WorkflowTask.ACCEPT,
            )
            .order_by("-completed_at", "-pk")
            .first()
        )
        if accepted_approval is None:
            raise WorkflowStateError(
                "The current workflow cycle has no accepted approval task."
            )

        # Approval task must have non-null acted_by
        if accepted_approval.acted_by_id is None:
            raise WorkflowStateError(
                "The approval task has no decision actor recorded."
            )

        # Separation of duties: release actor must differ from document owner
        if released_by == document.owner:
            raise WorkflowPermissionDenied(
                "The document owner cannot release their own revision."
            )

        # Separation of duties: release actor must differ from revision uploader
        if released_by == rev.uploaded_by:
            raise WorkflowPermissionDenied(
                "The revision uploader cannot release their own revision."
            )

        # Separation of duties: release actor must differ from approval decision actor
        if released_by == accepted_approval.acted_by:
            raise WorkflowPermissionDenied(
                "The final approval decision actor cannot release the same "
                "revision."
            )

        # Authorization policy check (managers scoped, heads department-scoped)
        if not policies.can_release_revision(released_by, document):
            raise WorkflowPermissionDenied(
                "User is not authorised to release this revision."
            )

        # The revision has not already been released (unique constraint)
        if document.current_effective_revision == rev:
            raise WorkflowStateError(
                "This revision has already been released."
            )

        # Target revision must have a strictly higher sequence than the current
        # effective revision (if one exists)
        if document.current_effective_revision is not None:
            if rev.sequence <= document.current_effective_revision.sequence:
                raise WorkflowStateError(
                    "Target revision sequence must be strictly greater than "
                    "the current effective revision sequence. "
                    f"Current effective: seq={document.current_effective_revision.sequence}, "
                    f"Requested: seq={rev.sequence}."
                )

        # 5. Read the previous effective revision
        old_effective = document.current_effective_revision

        # 6. Create the immutable DocumentRelease event
        release_event = DocumentRelease.objects.create(
            document=document,
            revision=rev,
            released_by=released_by,
            released_at=timezone.now(),
            previous_effective_revision=old_effective,
            reason=reason,
        )

        # 7. Update Document.current_effective_revision atomically
        document.current_effective_revision = rev
        document.save(update_fields=["current_effective_revision"])

        # 8. Commit - both changes are in the same transaction
        return release_event


def complete_review_task(
    *,
    task: WorkflowTask,
    user,
    decision: str,
    comments: str = "",
) -> WorkflowTask:
    """Record the reviewer's decision.

    ``accept`` leaves the revision in review and unlocks approval.
    ``request_changes`` completes the task, returns the revision to DRAFT and
    writes a ``REVIEW_CHANGES_REQUESTED`` history record. Neither decision
    changes the workflow cycle counter.
    """
    comments = (comments or "").strip()

    if decision not in (
        WorkflowTask.ACCEPT,
        WorkflowTask.REQUEST_CHANGES,
    ):
        raise WorkflowValidationError(
            "A review decision must be 'accept' or 'request_changes'."
        )
    if decision == WorkflowTask.REQUEST_CHANGES and not comments:
        raise WorkflowValidationError(
            "A comment is required when requesting changes."
        )

    revision_id = _task_revision_id(task.pk)

    with transaction.atomic():
        rev = _lock_revision(revision_id)
        locked = _lock_task(task.pk)

        _assert_task_completable(
            locked, user, rev, WorkflowTask.REVIEW
        )

        now = timezone.now()
        locked.status = WorkflowTask.COMPLETED
        locked.decision = decision
        locked.comments = comments
        locked.acted_by = user
        locked.completed_at = now
        locked.save(
            update_fields=[
                "status",
                "decision",
                "comments",
                "acted_by",
                "completed_at",
            ]
        )

        if decision == WorkflowTask.REQUEST_CHANGES:
            rev.status = DocumentRevision.DRAFT
            rev.save(update_fields=["status"])
            _cancel_active_tasks(rev, now)

            LifecycleHistory.objects.create(
                revision=rev,
                previous_status=DocumentRevision.IN_REVIEW,
                new_status=DocumentRevision.DRAFT,
                action=LifecycleHistory.REVIEW_CHANGES_REQUESTED,
                acted_by=user,
                reason=comments,
            )

    return locked


def complete_approval_task(
    *,
    task: WorkflowTask,
    user,
    decision: str,
    comments: str = "",
) -> WorkflowTask:
    """Record the approver's decision.

    ``accept`` leaves the revision in review (it does not make the document
    effective). ``reject`` returns the revision to DRAFT and writes an
    ``APPROVAL_REJECTED`` history record. Neither decision changes the cycle
    counter; the next successful submission starts a new cycle.
    """
    comments = (comments or "").strip()

    if decision not in (WorkflowTask.ACCEPT, WorkflowTask.REJECT):
        raise WorkflowValidationError(
            "An approval decision must be 'accept' or 'reject'."
        )
    if decision == WorkflowTask.REJECT and not comments:
        raise WorkflowValidationError(
            "A comment is required when rejecting approval."
        )

    revision_id = _task_revision_id(task.pk)

    with transaction.atomic():
        rev = _lock_revision(revision_id)
        locked = _lock_task(task.pk)

        _assert_task_completable(
            locked, user, rev, WorkflowTask.APPROVAL
        )

        review = _completed_accepted_review(rev, locked.cycle_sequence)
        if review is None:
            raise WorkflowStateError(
                "Approval cannot be completed before the review is accepted."
            )
        reviewer_id = review.acted_by_id or review.assigned_to_id
        if reviewer_id == user.pk:
            raise WorkflowPermissionDenied(
                "The reviewer cannot also approve the same workflow cycle."
            )

        now = timezone.now()
        locked.status = WorkflowTask.COMPLETED
        locked.decision = decision
        locked.comments = comments
        locked.acted_by = user
        locked.completed_at = now
        locked.save(
            update_fields=[
                "status",
                "decision",
                "comments",
                "acted_by",
                "completed_at",
            ]
        )

        if decision == WorkflowTask.REJECT:
            rev.status = DocumentRevision.DRAFT
            rev.save(update_fields=["status"])
            _cancel_active_tasks(rev, now)

            LifecycleHistory.objects.create(
                revision=rev,
                previous_status=DocumentRevision.IN_REVIEW,
                new_status=DocumentRevision.DRAFT,
                action=LifecycleHistory.APPROVAL_REJECTED,
                acted_by=user,
                reason=comments,
            )

    return locked
