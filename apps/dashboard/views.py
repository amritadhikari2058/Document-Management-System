"""Dashboard views.

The dashboard deliberately reports only data that actually exists. Document
related figures are zero with empty-state copy until the document module is
implemented, so the page never displays invented statistics.
"""

from django.contrib.auth import get_user_model
from django.contrib.auth.decorators import login_required
from django.db.models import Count, F, Q
from django.shortcuts import render

from apps.documents import policies
from apps.documents.models import Document, DocumentRevision, WorkflowTask


@login_required
def index(request):
    user_model = get_user_model()
    user = request.user

    # One aggregate query for the signed-in user's actionable workflow tasks.
    # Only active, current-cycle tasks on revisions in review and documents
    # they may view are counted.
    task_counts = (
        WorkflowTask.objects.filter(
            assigned_to=user,
            status__in=WorkflowTask.ACTIVE_STATUSES,
            revision__status=DocumentRevision.IN_REVIEW,
            cycle_sequence=F("revision__current_workflow_cycle"),
            revision__document__in=policies.visible_documents(user),
        ).aggregate(
            review=Count(
                "id", filter=Q(task_type=WorkflowTask.REVIEW)
            ),
            approval=Count(
                "id", filter=Q(task_type=WorkflowTask.APPROVAL)
            ),
        )
    )
    review_count = task_counts["review"] or 0
    approval_count = task_counts["approval"] or 0

    stats = [
        {
            "key": "documents",
            "label": "Registered documents",
            "value": policies.visible_documents(user).count(),
            "icon": "bi-file-earmark-text",
            "caption": "Controlled documents in the registry",
        },
        {
            "key": "approvals",
            "label": "Awaiting approval",
            "value": approval_count,
            "icon": "bi-hourglass-split",
            "caption": (
                "Approval tasks assigned to you"
                if approval_count
                else "Approval queue is empty"
            ),
        },
        {
            "key": "reviews",
            "label": "Awaiting review",
            "value": review_count,
            "icon": "bi-clipboard-check",
            "caption": (
                "Review tasks assigned to you"
                if review_count
                else "No review tasks assigned"
            ),
        },
        {
            "key": "drafts",
            "label": "My drafts",
            "value": 0,
            "icon": "bi-pencil-square",
            "caption": "You have no drafts in progress",
        },
        {
            "key": "users",
            "label": "Active users",
            "value": user_model.objects.filter(is_active=True).count(),
            "icon": "bi-people",
            "caption": "Accounts with system access",
        },
    ]

    return render(
        request,
        "dashboard/index.html",
        {
            "stats": stats,
            "review_task_count": review_count,
            "approval_task_count": approval_count,
        },
    )
