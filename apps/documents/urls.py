from django.urls import path

from . import views
from .models import WorkflowTask

app_name = "documents"

urlpatterns = [
    path("", views.DocumentListView.as_view(), name="list"),
    path("new/", views.DocumentCreateView.as_view(), name="create"),
    path("<int:pk>/", views.DocumentDetailView.as_view(), name="detail"),
    path("<int:pk>/edit/", views.DocumentUpdateView.as_view(), name="update"),
    # Workflow task inboxes (current user's assigned tasks only)
    path(
        "tasks/reviews/",
        views.ReviewTaskListView.as_view(),
        name="review_task_list",
    ),
    path(
        "tasks/approvals/",
        views.ApprovalTaskListView.as_view(),
        name="approval_task_list",
    ),
    path(
        "tasks/<int:pk>/",
        views.WorkflowTaskDetailView.as_view(),
        name="task_detail",
    ),
    path(
        "tasks/<int:pk>/start/",
        views.WorkflowTaskStartView.as_view(),
        name="task_start",
    ),
    path(
        "<int:pk>/revisions/new/",
        views.RevisionCreateView.as_view(),
        name="revision_create",
    ),
    path(
        "<int:pk>/revisions/<int:revision_pk>/download/",
        views.revision_download,
        name="revision_download",
    ),
    # Lifecycle actions
    path(
        "<int:pk>/revisions/<int:revision_pk>/submit-for-review/",
        views.RevisionSubmitForReviewView.as_view(),
        name="revision_submit_for_review",
    ),
    path(
        "<int:pk>/revisions/<int:revision_pk>/withdraw-from-review/",
        views.RevisionWithdrawFromReviewView.as_view(),
        name="revision_withdraw_from_review",
    ),
    path(
        "<int:pk>/revisions/<int:revision_pk>/release/",
        views.ReleaseRevisionView.as_view(),
        name="release_revision",
    ),
    # Workflow assignment / reassignment (workflow managers only)
    path(
        "<int:pk>/revisions/<int:revision_pk>/assign-reviewer/",
        views.RevisionAssignTaskView.as_view(task_type=WorkflowTask.REVIEW),
        name="revision_assign_reviewer",
    ),
    path(
        "<int:pk>/revisions/<int:revision_pk>/assign-approver/",
        views.RevisionAssignTaskView.as_view(task_type=WorkflowTask.APPROVAL),
        name="revision_assign_approver",
    ),
    path(
        "<int:pk>/tasks/<int:task_pk>/reassign/",
        views.WorkflowTaskReassignView.as_view(),
        name="workflow_task_reassign",
    ),
    # Category configuration
    path(
        "categories/",
        views.CategoryListView.as_view(),
        name="category_list",
    ),
    path(
        "categories/new/",
        views.CategoryCreateView.as_view(),
        name="category_create",
    ),
    path(
        "categories/<int:pk>/edit/",
        views.CategoryUpdateView.as_view(),
        name="category_update",
    ),
]
