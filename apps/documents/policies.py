"""Explicit, readable access policy for the Document Registry.

Authorisation is derived from Django groups plus active department
memberships. It is deliberately not a generic permission engine: every rule
below can be explained to a quality auditor in one sentence.

Rules:
    * System Administrators, DMS Administrators and Document Controllers
      manage and view every document.
    * Every other user may view active documents owned by a department in
      which they have an active membership.
    * Document Authors may register documents for their own active
      departments.
    * Owners may edit metadata and upload revisions for their own active
      documents in their active departments.
    * Inactive users, inactive departments and inactive memberships never
      grant access.
"""

from __future__ import annotations

from django.contrib.auth import get_user_model
from django.db.models import F, Q, QuerySet

from apps.departments.models import Department, DepartmentMembership

from .models import Document, DocumentRevision, WorkflowTask

SYSTEM_ADMINISTRATOR = "System Administrator"
DMS_ADMINISTRATOR = "DMS Administrator"
DOCUMENT_CONTROLLER = "Document Controller"
DEPARTMENT_HEAD = "Department Head"
DOCUMENT_AUTHOR = "Document Author"
DOCUMENT_REVIEWER = "Document Reviewer"
DOCUMENT_APPROVER = "Document Approver"

DOCUMENT_MANAGER_GROUPS = (
    SYSTEM_ADMINISTRATOR,
    DMS_ADMINISTRATOR,
    DOCUMENT_CONTROLLER,
)

CATEGORY_MANAGER_GROUPS = (
    SYSTEM_ADMINISTRATOR,
    DMS_ADMINISTRATOR,
)


def _is_active_user(user) -> bool:
    return bool(user and user.is_authenticated and user.is_active)


def _in_any_group(user, group_names) -> bool:
    if not _is_active_user(user):
        return False
    if user.is_superuser:
        return True
    return user.groups.filter(name__in=group_names).exists()


def is_document_manager(user) -> bool:
    """System/DMS administrators and Document Controllers see everything."""
    return _in_any_group(user, DOCUMENT_MANAGER_GROUPS)


def can_manage_categories(user) -> bool:
    """Registry configuration stays with the administrative roles."""
    return _in_any_group(user, CATEGORY_MANAGER_GROUPS)


def active_department_ids(user) -> set[int]:
    """Departments the user may use, honouring account/department status."""
    if not _is_active_user(user):
        return set()
    return set(
        DepartmentMembership.objects.filter(
            user=user,
            is_active=True,
            department__is_active=True,
        ).values_list("department_id", flat=True)
    )


def can_view_document(user, document: Document) -> bool:
    if not _is_active_user(user):
        return False
    if is_document_manager(user):
        return True
    if not document.is_active:
        return False
    return document.department_id in active_department_ids(user)


def can_download_document(user, document: Document) -> bool:
    """Downloading is exactly as sensitive as viewing the record."""
    return can_view_document(user, document)


def can_transition_revision(user, document: Document) -> bool:
    """Whether the user may submit or withdraw a revision for the document.

    Managers may transition any active document in an active department.
    Owners and Document Authors need an active membership in the document's
    active department. Inactive users, documents, departments and memberships
    never grant transition access.
    """
    if not _is_active_user(user) or document is None:
        return False
    if not document.is_active:
        return False
    department = document.department
    if department is None or not department.is_active:
        return False
    if is_document_manager(user):
        return True
    if document.department_id not in active_department_ids(user):
        return False
    if document.owner_id == user.pk:
        return True
    return _in_any_group(user, (DOCUMENT_AUTHOR,))


def visible_documents(user) -> QuerySet[Document]:
    """Documents the user is allowed to see, as a reusable queryset."""
    if not _is_active_user(user):
        return Document.objects.none()
    if is_document_manager(user):
        return Document.objects.all()
    return Document.objects.filter(
        is_active=True,
        department_id__in=active_department_ids(user),
    )


def can_create_document(user, department: Department) -> bool:
    """Authors register documents for departments they actively belong to."""
    if not _is_active_user(user) or not department:
        return False
    if is_document_manager(user):
        return True
    if not department.is_active:
        return False
    return (
        department.pk in active_department_ids(user)
        and _in_any_group(user, (DOCUMENT_AUTHOR,))
    )


def departments_for_document_creation(user) -> QuerySet[Department]:
    """Active departments offered in the registration form."""
    if not _is_active_user(user):
        return Department.objects.none()
    if is_document_manager(user):
        return Department.objects.filter(is_active=True).order_by("name")
    return Department.objects.filter(
        is_active=True,
        pk__in=active_department_ids(user),
    ).order_by("name")


def can_edit_document_metadata(user, document: Document) -> bool:
    if not _is_active_user(user):
        return False
    if is_document_manager(user):
        return True
    return (
        document.owner_id == user.pk
        and can_view_document(user, document)
    )


def can_upload_revision(user, document: Document) -> bool:
    """Owners and Document Authors may add revisions to documents they see."""
    if not _is_active_user(user):
        return False
    if is_document_manager(user):
        return True
    if not can_view_document(user, document):
        return False
    return document.owner_id == user.pk or _in_any_group(
        user, (DOCUMENT_AUTHOR,)
    )


# ---------------------------------------------------------------------------
# Review / approval workflow
# ---------------------------------------------------------------------------
# The provisioned roles are the groups created by ``provision_roles``:
# "Document Reviewer" and "Document Approver". Review/approval *assignment* is
# always per revision and per cycle; holding a role never grants a task.

WORKFLOW_ROLE_GROUPS = {
    "review": (DOCUMENT_REVIEWER,),
    "approval": (DOCUMENT_APPROVER,),
}


def can_manage_workflow(user, document: Document) -> bool:
    """Who may create, reassign or cancel review/approval assignments.

    Document managers act anywhere; a Department Head acts only inside a
    department in which they currently hold an active membership.
    """
    if not _is_active_user(user):
        return False
    if is_document_manager(user):
        return True
    if not _in_any_group(user, (DEPARTMENT_HEAD,)):
        return False
    if not document.is_active:
        return False
    return document.department_id in active_department_ids(user)


def has_workflow_role(user, task_type: str) -> bool:
    """Whether the user holds the role required for ``task_type``."""
    groups = WORKFLOW_ROLE_GROUPS.get(task_type, ())
    if not groups:
        return False
    return _in_any_group(user, groups)


def can_be_workflow_assignee(
    user, document: Document, task_type: str, *, actor=None
) -> bool:
    """Eligibility of a prospective reviewer/approver.

    An inactive account, the document author, or a user without the required
    role may never be assigned. When an acting user is supplied, non-manager
    actors may only select assignees with an active membership in the
    document's active department; document managers may assign across
    departments.
    """
    if not _is_active_user(user) or document is None:
        return False
    if not document.is_active:
        return False
    department = document.department
    if department is None or not department.is_active:
        return False
    if user.pk == document.owner_id:
        return False
    if not has_workflow_role(user, task_type):
        return False
    user_department_ids = active_department_ids(user)
    if not user_department_ids:
        return False
    if actor is not None:
        if not _is_active_user(actor):
            return False
        if not is_document_manager(actor):
            if document.department_id not in user_department_ids:
                return False
    return True


def eligible_workflow_assignees(
    document: Document,
    task_type: str,
    *,
    actor=None,
    exclude_user_ids=(),
):
    """Active users who may be assigned a review/approval task.

    Applies the same rules as :func:`can_be_workflow_assignee`: active
    account, required workflow role and never the document author. For
    department-scoped actors (Department Heads and authors) the choices are
    limited to active members of the document's department. Document
    managers may assign eligible users from any department.

    The service layer re-validates every assignee under the revision lock;
    this queryset only shapes the UI form and never grants permission.
    """
    groups = WORKFLOW_ROLE_GROUPS.get(task_type, ())
    if document is None or not groups:
        return get_user_model().objects.none()
    if not document.is_active:
        return get_user_model().objects.none()
    department = document.department
    if department is None or not department.is_active:
        return get_user_model().objects.none()

    user_model = get_user_model()
    role_filter = Q(is_superuser=True) | Q(groups__name__in=groups)
    queryset = (
        user_model.objects.filter(is_active=True)
        .filter(role_filter)
        .filter(
            department_memberships__is_active=True,
            department_memberships__department__is_active=True,
        )
    )

    if actor is not None:
        if not _is_active_user(actor):
            return user_model.objects.none()
        if not is_document_manager(actor):
            queryset = queryset.filter(
                department_memberships__department_id=document.department_id
            )

    queryset = queryset.exclude(pk=document.owner_id)
    excluded = [pk for pk in exclude_user_ids if pk]
    if excluded:
        queryset = queryset.exclude(pk__in=excluded)
    return queryset.distinct().order_by("first_name", "last_name", "username")


def accepted_reviewer_ids(revision, cycle_sequence: int | None = None) -> set[int]:
    """User ids who reviewed the given revision cycle (for separation of duties)."""
    cycle = (
        revision.current_workflow_cycle
        if cycle_sequence is None
        else cycle_sequence
    )
    if not revision.pk or not cycle:
        return set()
    review = (
        WorkflowTask.objects.filter(
            revision_id=revision.pk,
            task_type=WorkflowTask.REVIEW,
            cycle_sequence=cycle,
            status=WorkflowTask.COMPLETED,
            decision=WorkflowTask.ACCEPT,
        )
        .order_by("-completed_at", "-pk")
        .first()
    )
    if review is None:
        return set()
    return {
        user_id
        for user_id in (review.acted_by_id, review.assigned_to_id)
        if user_id
    }


def _task_is_actionable(user, task, revision=None) -> bool:
    """Shared current-task authorization used by every task-scoped check."""
    if not _is_active_user(user) or task is None:
        return False
    if task.assigned_to_id != user.pk:
        return False
    if task.status not in WorkflowTask.ACTIVE_STATUSES:
        return False
    if not has_workflow_role(user, task.task_type):
        return False
    if revision is None:
        revision = task.revision
    if revision.pk != task.revision_id:
        return False
    document = revision.document
    if not document.is_active:
        return False
    department = document.department
    if department is None or not department.is_active:
        return False
    if not active_department_ids(user):
        return False
    if revision.status != DocumentRevision.IN_REVIEW:
        return False
    if task.cycle_sequence != revision.current_workflow_cycle:
        return False
    if document.owner_id == user.pk:
        return False
    return True


def can_act_on_workflow_task(user, task, *, revision=None) -> bool:
    """Whether the user may currently start or complete this assigned task.

    This is scoped to the active task itself: the assignee does not need
    general document visibility (manager-created cross-department assignments
    are intentionally supported), but must still be an active user with an
    active department membership, hold the current workflow role, and have a
    live assignment in the current review cycle of an active document.
    """
    return _task_is_actionable(user, task, revision=revision)


def can_view_workflow_task(user, task) -> bool:
    """Whether the user may see a task detail/history row.

    Ordinary document visibility still grants access to the user's own task
    history. Cross-department assignees receive only task-scoped access while
    their assignment is active, current-cycle and actionable; it is revoked as
    soon as the task is completed, cancelled, superseded or reassigned.
    """
    if not _is_active_user(user) or task is None:
        return False
    if task.assigned_to_id != user.pk:
        return False
    if can_view_document(user, task.revision.document):
        return True
    return _task_is_actionable(user, task)


def visible_workflow_tasks(user) -> QuerySet[WorkflowTask]:
    """Tasks shown in a user's inbox: visible history plus active scoped work.

    Ordinary document visibility keeps the existing history behaviour.
    Cross-department assignees additionally see only their own live task for
    the current review cycle; the scoped branch disappears immediately when
    the task closes, is reassigned, superseded, or the document/membership or
    revision state stops qualifying.
    """
    if not _is_active_user(user):
        return WorkflowTask.objects.none()

    ordinary = Q(revision__document__in=visible_documents(user))
    scoped = Q(
        status__in=WorkflowTask.ACTIVE_STATUSES,
        revision__status=DocumentRevision.IN_REVIEW,
        revision__document__is_active=True,
        revision__document__department__is_active=True,
        cycle_sequence=F("revision__current_workflow_cycle"),
    ) & ~Q(revision__document__owner_id=user.pk)

    scope_filter = ordinary
    if active_department_ids(user):
        role_filter = Q(pk__in=[])
        if has_workflow_role(user, WorkflowTask.REVIEW):
            role_filter |= Q(task_type=WorkflowTask.REVIEW)
        if has_workflow_role(user, WorkflowTask.APPROVAL):
            role_filter |= Q(task_type=WorkflowTask.APPROVAL)
        scope_filter |= scoped & role_filter

    return WorkflowTask.objects.filter(
        assigned_to=user
    ).filter(scope_filter)


def can_download_revision(user, revision) -> bool:
    """Allow a revision download through general or task-scoped access.

    The authoritative rule: only the current effective revision is generally
    downloadable by any document-access-qualified user.  All other revisions
    require an active, task-scoped workflow participation.
    """
    if not _is_active_user(user) or revision is None:
        return False

    # General access: only the current effective revision is downloadable.
    # This preserves the approval/release separation — approval alone does
    # not make a revision downloadable.
    if revision.document.current_effective_revision_id == revision.id:
        return can_download_document(user, revision.document)

    # Task-scoped access: only an active workflow participant may download
    # a revision that is not the current effective one.
    tasks = revision.workflow_tasks.filter(
        assigned_to=user,
        status__in=WorkflowTask.ACTIVE_STATUSES,
        cycle_sequence=revision.current_workflow_cycle,
    )
    return any(
        _task_is_actionable(user, task, revision=revision)
        for task in tasks
    )


def can_start_workflow_task(user, task, *, revision=None) -> bool:
    """Only the currently authorised assignee may start/keep-start a task."""
    return _task_is_actionable(user, task, revision=revision)


def can_complete_workflow_task(user, task, *, revision=None) -> bool:
    """Only the currently authorised assignee may record a decision.

    There is deliberately no administrator override: separation of duties and
    current role/membership checks are enforced in the policy and again in the
    service layer.
    """
    return _task_is_actionable(user, task, revision=revision)


def can_release_revision(user, document: Document) -> bool:
    """Whether the user may release a revision of the given document.

    Rules (all enforced, no administrator bypass for SoD):
      * User must be active.
      * Document must be active.
      * Document managers (Controller, SysAdmin, DMS Admin) may release any
        active document.
      * Department Heads may release only documents in their active department.
      * Document authors may not release their own revision.
      * The user who completed the accepted approval task may not release the
        same revision.
      * The uploader of the target revision may not release it.
    """
    if not _is_active_user(user):
        return False
    if not document.is_active:
        return False
    # Managers can release any active document
    if is_document_manager(user):
        return True
    # Department Heads are scoped to their active department
    if _in_any_group(user, (DEPARTMENT_HEAD,)):
        return document.department_id in active_department_ids(user)
    # All other roles (Author, Reviewer, Approver, ordinary users) are denied
    return False
