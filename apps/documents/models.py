"""Document registry: controlled documents, categories and revisions."""

from __future__ import annotations

import uuid
from pathlib import Path

from django.conf import settings
from django.core.exceptions import ValidationError
from django.core.files.storage import FileSystemStorage
from django.db import models
from django.db.models.functions import Lower
from django.urls import reverse

from .utils import (
    calculate_sha256,
    normalize_document_number,
    safe_original_filename,
)


def document_storage():
    """Return the private storage backend used for controlled files.

    Resolved through a callable so tests and deployments can change
    ``DOCUMENT_STORAGE_ROOT`` without reloading the model module. The storage
    deliberately has no public base URL.
    """
    return FileSystemStorage(
        location=settings.DOCUMENT_STORAGE_ROOT,
        base_url=None,
    )


def revision_upload_path(instance: "DocumentRevision", filename: str) -> str:
    """Generate a collision-proof, non-guessable storage path."""
    suffix = Path(filename).suffix.lower()
    if len(suffix) > 16 or any(character in suffix for character in "/\\"):
        suffix = ""
    document_id = instance.document_id or "unassigned"
    return f"documents/{document_id}/{uuid.uuid4().hex}{suffix}"


class DocumentCategory(models.Model):
    """Configurable document type, e.g. SOP or Work Instruction."""

    name = models.CharField(max_length=100)
    description = models.TextField(
        blank=True,
        help_text="Optional description of when this category is used.",
    )
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["name"]
        verbose_name = "document category"
        verbose_name_plural = "document categories"
        constraints = [
            models.UniqueConstraint(
                Lower("name"),
                name="unique_document_category_name_ci",
            ),
        ]

    def __str__(self) -> str:
        return self.name

    def save(self, *args, **kwargs):
        if self.name:
            self.name = " ".join(self.name.split())
        super().save(*args, **kwargs)

    def clean(self):
        super().clean()
        self.name = " ".join((self.name or "").split())
        if not self.name:
            raise ValidationError({"name": "Enter a category name."})
        duplicate = DocumentCategory.objects.filter(name__iexact=self.name)
        if self.pk:
            duplicate = duplicate.exclude(pk=self.pk)
        if duplicate.exists():
            raise ValidationError(
                {"name": "A category with this name already exists."}
            )


class Document(models.Model):
    """A controlled document record, independent of its file revisions."""

    document_number = models.CharField(
        max_length=64,
        help_text=(
            "Manually assigned identifier, e.g. SOP-001. Format is not "
            "enforced so future numbering rules can be introduced."
        ),
    )
    title = models.CharField(max_length=200)
    description = models.TextField(blank=True)
    category = models.ForeignKey(
        DocumentCategory,
        on_delete=models.PROTECT,
        related_name="documents",
    )
    department = models.ForeignKey(
        "departments.Department",
        on_delete=models.PROTECT,
        related_name="documents",
    )
    owner = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        related_name="owned_documents",
        help_text="Employee responsible for keeping the document current.",
    )
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        related_name="created_documents",
    )
    is_active = models.BooleanField(
        default=True,
        help_text="Inactive documents are hidden from ordinary department users.",
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["-created_at", "document_number"]
        verbose_name = "document"
        verbose_name_plural = "documents"
        constraints = [
            models.UniqueConstraint(
                Lower("document_number"),
                name="unique_document_number_ci",
            ),
        ]

    def __str__(self) -> str:
        return f"{self.document_number} — {self.title}"

    current_effective_revision = models.ForeignKey(
        "DocumentRevision",
        null=True,
        blank=True,
        on_delete=models.PROTECT,
        related_name="effective_for",
        help_text="The currently effective revision for this document (set on release).",
    )

    def save(self, *args, **kwargs):
        if self.document_number:
            self.document_number = normalize_document_number(
                self.document_number
            )
        if self.title:
            self.title = self.title.strip()
        super().save(*args, **kwargs)

    def clean(self):
        super().clean()
        self.document_number = normalize_document_number(
            self.document_number or ""
        )
        if not self.document_number:
            raise ValidationError(
                {"document_number": "Enter a document number."}
            )
        if not (self.title or "").strip():
            raise ValidationError({"title": "Enter a document title."})

        duplicate = Document.objects.filter(
            document_number__iexact=self.document_number
        )
        if self.pk:
            duplicate = duplicate.exclude(pk=self.pk)
        if duplicate.exists():
            raise ValidationError(
                {
                    "document_number": (
                        "A document with this number already exists."
                    )
                }
            )

    def get_absolute_url(self) -> str:
        return reverse("documents:detail", args=[self.pk])

    @property
    def latest_revision(self):
        return self.revisions.order_by("-sequence").first()


class DocumentRevision(models.Model):
    """An immutable uploaded revision of a document."""

    DRAFT = "DRAFT"
    IN_REVIEW = "IN_REVIEW"

    STATUS_CHOICES = [
        (DRAFT, "Draft"),
        (IN_REVIEW, "In Review"),
    ]

    document = models.ForeignKey(
        Document,
        on_delete=models.PROTECT,
        related_name="revisions",
    )
    sequence = models.PositiveIntegerField(
        help_text="System-managed sequential order within the document.",
    )
    revision_label = models.CharField(max_length=50)
    file = models.FileField(
        upload_to=revision_upload_path,
        storage=document_storage,
        validators=[],
    )
    original_filename = models.CharField(
        max_length=255,
        blank=True,
        editable=False,
    )
    file_size = models.PositiveBigIntegerField(default=0, editable=False)
    checksum = models.CharField(
        max_length=64,
        blank=True,
        editable=False,
        help_text="SHA-256 checksum of the uploaded file.",
    )
    change_summary = models.TextField(
        blank=True,
        help_text="What changed in this revision.",
    )
    uploaded_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        related_name="uploaded_revisions",
    )
    uploaded_at = models.DateTimeField(auto_now_add=True)
    status = models.CharField(
        max_length=20,
        choices=STATUS_CHOICES,
        default=DRAFT,
        help_text="Revision lifecycle state.",
    )
    current_workflow_cycle = models.PositiveIntegerField(
        default=0,
        help_text="Workflow cycle counter; incremented on each DRAFT→IN_REVIEW submission.",
    )

    class Meta:
        ordering = ["-sequence"]
        verbose_name = "document revision"
        verbose_name_plural = "document revisions"
        constraints = [
            models.UniqueConstraint(
                fields=["document", "sequence"],
                name="unique_revision_sequence_per_document",
            ),
            models.UniqueConstraint(
                "document",
                Lower("revision_label"),
                name="unique_revision_label_per_document",
            ),
        ]

    def __str__(self) -> str:
        return f"{self.document.document_number} rev {self.revision_label}"

    def clean(self):
        super().clean()
        self.revision_label = (self.revision_label or "").strip()
        if not self.file:
            raise ValidationError({"file": "Upload the revision file."})
        if not self.revision_label:
            raise ValidationError(
                {"revision_label": "Enter a revision label."}
            )
        if self.document_id:
            duplicate = DocumentRevision.objects.filter(
                document_id=self.document_id,
                revision_label__iexact=self.revision_label,
            )
            if self.pk:
                duplicate = duplicate.exclude(pk=self.pk)
            if duplicate.exists():
                raise ValidationError(
                    {
                        "revision_label": (
                            "This document already has a revision with this "
                            "label."
                        )
                    }
                )

    def save(self, *args, **kwargs):
        # File metadata is captured exactly once, when the revision is first
        # stored. Later saves must never overwrite the file or its checksum:
        # revisions are immutable records.
        if self._state.adding and self.file:
            if not self.original_filename:
                self.original_filename = safe_original_filename(
                    self.file.name
                )
            if not self.file_size:
                self.file_size = self.file.size
            if not self.checksum:
                self.checksum = calculate_sha256(self.file)
        super().save(*args, **kwargs)

    @property
    def safe_filename(self) -> str:
        return safe_original_filename(self.original_filename or "document")


class WorkflowTask(models.Model):
    """A review or approval assignment for one revision workflow cycle.

    Task rows are append-only evidence. A reassignment marks the old row
    ``superseded`` and inserts a new row; completed, cancelled and superseded
    rows are never reopened or edited.
    """

    REVIEW = "review"
    APPROVAL = "approval"
    TASK_TYPE_CHOICES = [
        (REVIEW, "Review"),
        (APPROVAL, "Approval"),
    ]

    PENDING = "pending"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"
    SUPERSEDED = "superseded"

    STATUS_CHOICES = [
        (PENDING, "Pending"),
        (IN_PROGRESS, "In progress"),
        (COMPLETED, "Completed"),
        (CANCELLED, "Cancelled"),
        (SUPERSEDED, "Superseded"),
    ]

    #: Statuses that make a task "active" for the conditional unique
    #: constraint and for every workflow service.
    ACTIVE_STATUSES = (PENDING, IN_PROGRESS)

    ACCEPT = "accept"
    REQUEST_CHANGES = "request_changes"
    REJECT = "reject"

    DECISION_CHOICES = [
        ("", "No decision"),
        (ACCEPT, "Accept"),
        (REQUEST_CHANGES, "Request changes"),
        (REJECT, "Reject"),
    ]

    revision = models.ForeignKey(
        DocumentRevision,
        on_delete=models.PROTECT,
        related_name="workflow_tasks",
        help_text="Revision this assignment applies to.",
    )
    task_type = models.CharField(max_length=10, choices=TASK_TYPE_CHOICES)
    assigned_to = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        related_name="workflow_tasks_assigned",
        help_text="User who must complete the task.",
    )
    assigning_user = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        related_name="workflow_tasks_assigned_by",
        help_text=(
            "User who created the assignment. Never overwritten by the user "
            "who later completes the task."
        ),
    )
    acted_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        related_name="workflow_tasks_acted",
        null=True,
        blank=True,
        help_text="User who recorded the decision, if the task is completed.",
    )
    cycle_sequence = models.PositiveIntegerField(
        help_text=(
            "Workflow cycle this task belongs to. Copied from "
            "DocumentRevision.current_workflow_cycle when the task is created."
        ),
    )
    status = models.CharField(
        max_length=20,
        choices=STATUS_CHOICES,
        default=PENDING,
        help_text="Assignment lifecycle state.",
    )
    decision = models.CharField(
        max_length=20,
        choices=DECISION_CHOICES,
        blank=True,
        default="",
        help_text="Recorded when the task is completed; empty otherwise.",
    )
    comments = models.TextField(
        blank=True,
        help_text="Feedback recorded by the assignee when completing the task.",
    )
    assignment_reason = models.TextField(
        blank=True,
        help_text="Why this assignment was created.",
    )
    assigned_at = models.DateTimeField(
        auto_now_add=True,
        help_text="When the assignment was created.",
    )
    created_at = models.DateTimeField(
        auto_now_add=True,
        help_text="Row creation timestamp, kept for audit ordering.",
    )
    started_at = models.DateTimeField(
        null=True,
        blank=True,
        help_text="When the assignee started work.",
    )
    completed_at = models.DateTimeField(
        null=True,
        blank=True,
        help_text="When the decision was recorded.",
    )
    cancelled_at = models.DateTimeField(
        null=True,
        blank=True,
        help_text="When the assignment was cancelled.",
    )
    superseded_at = models.DateTimeField(
        null=True,
        blank=True,
        help_text="When a replacement assignment was created.",
    )

    class Meta:
        ordering = ["-assigned_at", "-pk"]
        verbose_name = "workflow task"
        verbose_name_plural = "workflow tasks"
        indexes = [
            models.Index(
                fields=["revision", "status"],
                name="wt_revision_status_idx",
            ),
            models.Index(
                fields=["assigned_to", "status"],
                name="wt_assignee_status_idx",
            ),
        ]
        constraints = [
            # Only one *active* task per revision/cycle/task type, regardless
            # of assignee. Completed, cancelled and superseded rows are
            # historical and are excluded from the constraint.
            models.UniqueConstraint(
                fields=["revision", "cycle_sequence", "task_type"],
                condition=models.Q(
                    status__in=["pending", "in_progress"]
                ),
                name="uq_active_task_revision_cycle_type",
            ),
            # Only one *completed* task per revision/cycle/task type, so a
            # completed review or approval can never be duplicated in one
            # workflow cycle even by a direct database write.
            models.UniqueConstraint(
                fields=["revision", "cycle_sequence", "task_type"],
                condition=models.Q(status="completed"),
                name="uq_completed_task_revision_cycle_type",
            ),
            models.CheckConstraint(
                condition=models.Q(cycle_sequence__gte=1),
                name="workflow_task_cycle_sequence_gte_1",
            ),
            models.CheckConstraint(
                condition=(
                    (
                        models.Q(status="completed")
                        & (
                            (
                                models.Q(task_type="review")
                                & models.Q(
                                    decision__in=["accept", "request_changes"]
                                )
                            )
                            | (
                                models.Q(task_type="approval")
                                & models.Q(decision__in=["accept", "reject"])
                            )
                        )
                    )
                    | (
                        ~models.Q(status="completed")
                        & models.Q(decision="")
                    )
                ),
                name="workflow_task_decision_matches_status",
            ),
            models.CheckConstraint(
                condition=(
                    models.Q(status="completed")
                    & models.Q(completed_at__isnull=False)
                )
                | (
                    ~models.Q(status="completed")
                    & models.Q(completed_at__isnull=True)
                ),
                name="workflow_task_completed_at_matches_status",
            ),
        ]

    def __str__(self) -> str:
        return (
            f"{self.get_task_type_display()} for "
            f"{self.revision.document.document_number} rev "
            f"{self.revision.revision_label} cycle {self.cycle_sequence} "
            f"→ {self.assigned_to} ({self.get_status_display()})"
        )


class LifecycleHistory(models.Model):
    """Append-only history of lifecycle transitions for a document revision."""

    REVIEW_SUBMITTED = "review_submitted"
    REVIEW_WITHDRAWN = "review_withdrawn"
    REVIEW_CHANGES_REQUESTED = "review_changes_requested"
    APPROVAL_REJECTED = "approval_rejected"

    TRANSITION_CHOICES = [
        (REVIEW_SUBMITTED, "Submitted for review"),
        (REVIEW_WITHDRAWN, "Withdrawn from review"),
        (REVIEW_CHANGES_REQUESTED, "Review changes requested"),
        (APPROVAL_REJECTED, "Approval rejected"),
    ]

    revision = models.ForeignKey(
        DocumentRevision,
        on_delete=models.PROTECT,
        related_name="lifecycle_history",
    )
    previous_status = models.CharField(max_length=20)
    new_status = models.CharField(max_length=20)
    action = models.CharField(max_length=30, choices=TRANSITION_CHOICES)
    acted_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        related_name="lifecycle_actions",
    )
    timestamp = models.DateTimeField(auto_now_add=True)
    reason = models.TextField(
        blank=True,
        help_text="Required for withdrawal transitions.",
    )

    class Meta:
        ordering = ["-timestamp"]
        verbose_name = "lifecycle history"
        verbose_name_plural = "lifecycle history"

    def __str__(self) -> str:
        return (
            f"{self.revision.document.document_number} rev "
            f"{self.revision.revision_label}: {self.get_action_display()} "
            f"by {self.acted_by.username} at {self.timestamp}"
        )


class DocumentRelease(models.Model):
    """Immutable audit trail of release events making a revision the effective
    controlled document.

    Records are never mutated after creation. The ``previous_effective_revision``
    FK creates a read-only chain of preceding effective revisions. The
    ``Document.current_effective_revision`` FK is the mutable current state,
    maintained by the release service.
    """

    document = models.ForeignKey(
        Document,
        on_delete=models.PROTECT,
        related_name="releases",
    )
    revision = models.ForeignKey(
        DocumentRevision,
        on_delete=models.PROTECT,
        related_name="releases",
    )
    released_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
    )
    released_at = models.DateTimeField(auto_now_add=True)
    previous_effective_revision = models.ForeignKey(
        DocumentRevision,
        null=True,
        blank=True,
        on_delete=models.PROTECT,
        related_name="superseded_by",
    )
    reason = models.TextField(blank=True)

    class Meta:
        ordering = ["-released_at"]
        constraints = [
            models.UniqueConstraint(
                fields=["revision"],
                name="one_revision_released_per_document",
            ),
        ]

    def __str__(self) -> str:
        return (
            f"Release of {self.revision.revision_label} of "
            f"{self.document.document_number} by {self.released_by.username} "
            f"at {self.released_at}"
        )
