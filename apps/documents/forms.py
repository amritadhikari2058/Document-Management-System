"""Forms for registering documents, categories and revisions."""

from __future__ import annotations

from pathlib import Path

from django import forms
from django.conf import settings
from django.contrib.auth import get_user_model
from django.core.exceptions import ValidationError

from apps.departments.models import Department, DepartmentMembership

from . import policies
from .models import (
    Document,
    DocumentCategory,
    DocumentRevision,
    WorkflowTask,
)
from .utils import normalize_document_number

User = get_user_model()


def validate_upload_file(uploaded_file):
    """Server-side file validation that never trusts browser metadata."""
    if uploaded_file is None:
        return

    if uploaded_file.size <= 0:
        raise ValidationError("The uploaded file is empty.")

    max_size = settings.DOCUMENT_MAX_UPLOAD_SIZE
    if uploaded_file.size > max_size:
        raise ValidationError(
            "The file is too large. The maximum upload size is "
            f"{max_size // (1024 * 1024)} MB."
        )

    suffix = Path(uploaded_file.name or "").suffix.lower()
    allowed = {
        extension.lower()
        for extension in settings.DOCUMENT_ALLOWED_EXTENSIONS
    }
    if not suffix or suffix not in allowed:
        formatted = ", ".join(sorted(allowed))
        raise ValidationError(
            "This file type is not allowed. Allowed extensions: "
            f"{formatted}."
        )


class StyledModelForm(forms.ModelForm):
    """Small local styling helper mirroring the other project forms."""

    def apply_bootstrap_classes(self):
        for field in self.fields.values():
            widget = field.widget
            if isinstance(widget, forms.CheckboxInput):
                widget.attrs.setdefault("class", "form-check-input")
            elif isinstance(widget, (forms.Select, forms.SelectMultiple)):
                widget.attrs.setdefault("class", "form-select")
            else:
                widget.attrs.setdefault("class", "form-control")
            if isinstance(widget, forms.Textarea):
                widget.attrs.setdefault("rows", 3)


def _active_owner_queryset(*, department_ids=None, include_user=None):
    queryset = User.objects.filter(
        is_active=True,
        department_memberships__is_active=True,
        department_memberships__department__is_active=True,
    )
    if department_ids is not None:
        queryset = queryset.filter(
            department_memberships__department_id__in=department_ids
        )
    if include_user is not None:
        queryset = queryset | User.objects.filter(pk=include_user)
    return queryset.distinct().order_by(
        "first_name", "last_name", "username"
    )


class DocumentCreateForm(StyledModelForm):
    """Register a document and its mandatory initial revision."""

    revision_label = forms.CharField(
        max_length=50,
        label="Initial revision label",
        help_text="Label chosen by the document owner, e.g. 1.0 or A.",
        widget=forms.TextInput(attrs={"placeholder": "1.0"}),
    )
    file = forms.FileField(
        label="Controlled document file",
        help_text=(
            "The file is stored in private storage and only served through "
            "an authorised download."
        ),
    )
    change_summary = forms.CharField(
        required=False,
        label="Change summary",
        widget=forms.Textarea(
            attrs={"rows": 3, "placeholder": "Initial issue"}
        ),
    )

    field_order = [
        "document_number",
        "title",
        "description",
        "category",
        "department",
        "owner",
        "is_active",
        "revision_label",
        "file",
        "change_summary",
    ]

    class Meta:
        model = Document
        fields = [
            "document_number",
            "title",
            "description",
            "category",
            "department",
            "owner",
            "is_active",
        ]
        widgets = {
            "description": forms.Textarea(attrs={"rows": 3}),
            "document_number": forms.TextInput(
                attrs={"placeholder": "SOP-001", "autocomplete": "off"}
            ),
            "title": forms.TextInput(
                attrs={"placeholder": "Document title"}
            ),
        }

    def __init__(self, *args, user, **kwargs):
        self.user = user
        super().__init__(*args, **kwargs)

        allowed_departments = policies.departments_for_document_creation(
            user
        )
        self.fields["department"].queryset = allowed_departments
        department_ids = list(
            allowed_departments.values_list("pk", flat=True)
        )
        owner_queryset = _active_owner_queryset(
            department_ids=department_ids
        )
        self.fields["owner"].queryset = owner_queryset

        if not self.is_bound and owner_queryset.filter(pk=user.pk).exists():
            self.fields["owner"].initial = user.pk

        self.fields["category"].queryset = (
            DocumentCategory.objects.order_by("name")
        )
        self.apply_bootstrap_classes()

    def clean_document_number(self):
        number = normalize_document_number(
            self.cleaned_data.get("document_number")
        )
        if not number:
            raise ValidationError("Enter a document number.")

        duplicate = Document.objects.filter(
            document_number__iexact=number
        )
        if self.instance.pk:
            duplicate = duplicate.exclude(pk=self.instance.pk)
        if duplicate.exists():
            raise ValidationError(
                "A document with this number already exists."
            )
        return number

    def clean_title(self):
        title = (self.cleaned_data.get("title") or "").strip()
        if not title:
            raise ValidationError("Enter a document title.")
        return title

    def clean_department(self):
        department = self.cleaned_data.get("department")
        if department is None:
            raise ValidationError("Select an owning department.")
        if not department.is_active:
            raise ValidationError(
                "Documents cannot be registered for an inactive department."
            )
        return department

    def clean_owner(self):
        owner = self.cleaned_data.get("owner")
        if owner is None:
            raise ValidationError("Select a document owner.")
        if not owner.is_active:
            raise ValidationError(
                "The document owner must have an active account."
            )
        return owner

    def clean_file(self):
        uploaded_file = self.cleaned_data.get("file")
        validate_upload_file(uploaded_file)
        return uploaded_file

    def clean(self):
        cleaned_data = super().clean()
        department = cleaned_data.get("department")
        owner = cleaned_data.get("owner")

        if department and owner:
            is_member = DepartmentMembership.objects.filter(
                user=owner,
                department=department,
                is_active=True,
                department__is_active=True,
            ).exists()
            if not is_member:
                self.add_error(
                    "owner",
                    "The document owner must have an active membership in "
                    "the selected department.",
                )
        return cleaned_data


class DocumentUpdateForm(StyledModelForm):
    """Edit metadata. The document number is permanent and never editable.

    Owners may change the descriptive fields of their own documents only.
    Department, owner and administrative status stay with document managers.
    """

    class Meta:
        model = Document
        fields = [
            "title",
            "description",
            "category",
            "department",
            "owner",
            "is_active",
        ]
        widgets = {
            "description": forms.Textarea(attrs={"rows": 4}),
            "title": forms.TextInput(attrs={"placeholder": "Document title"}),
        }

    def __init__(self, *args, user, can_manage, **kwargs):
        self.user = user
        self.can_manage = can_manage
        super().__init__(*args, **kwargs)

        if not can_manage:
            # Removing the fields leaves the stored values untouched when the
            # ModelForm saves only the descriptive metadata.
            for field_name in ("department", "owner", "is_active"):
                self.fields.pop(field_name, None)
        else:
            self.fields["department"].queryset = Department.objects.filter(
                is_active=True
            ).order_by("name")
            self.fields["owner"].queryset = _active_owner_queryset(
                include_user=self.instance.owner_id
            )

        self.fields["category"].queryset = (
            DocumentCategory.objects.order_by("name")
        )
        self.apply_bootstrap_classes()

    def clean_title(self):
        title = (self.cleaned_data.get("title") or "").strip()
        if not title:
            raise ValidationError("Enter a document title.")
        return title

    def clean_owner(self):
        owner = self.cleaned_data.get("owner")
        if owner is None:
            raise ValidationError("Select a document owner.")
        if not owner.is_active:
            raise ValidationError(
                "The document owner must have an active account."
            )

        # Keep an existing owner on historical records even if they have left
        # the department. A newly selected owner must be an active member.
        if self.instance.pk and owner.pk == self.instance.owner_id:
            return owner

        department = self.cleaned_data.get("department")
        if department and not DepartmentMembership.objects.filter(
            user=owner,
            department=department,
            is_active=True,
            department__is_active=True,
        ).exists():
            raise ValidationError(
                "The document owner must have an active membership in the "
                "selected department."
            )
        return owner

    def clean_department(self):
        department = self.cleaned_data.get("department")
        if department is not None and not department.is_active:
            raise ValidationError(
                "An active document cannot move to an inactive department."
            )
        return department


class RevisionUploadForm(StyledModelForm):
    """Upload a new revision; a new row and a new file are always created."""

    class Meta:
        model = DocumentRevision
        fields = ["revision_label", "file", "change_summary"]
        labels = {
            "revision_label": "Revision label",
            "file": "Revision file",
        }
        widgets = {
            "revision_label": forms.TextInput(
                attrs={"placeholder": "1.1", "autocomplete": "off"}
            ),
            "change_summary": forms.Textarea(
                attrs={"rows": 3, "placeholder": "What changed?"}
            ),
        }

    def __init__(self, *args, document: Document, **kwargs):
        self.document = document
        super().__init__(*args, **kwargs)
        self.instance.document = document
        self.apply_bootstrap_classes()

    def clean_file(self):
        uploaded_file = self.cleaned_data.get("file")
        validate_upload_file(uploaded_file)
        return uploaded_file


def _apply_bootstrap_classes(form):
    """Apply the project's Bootstrap classes to a plain Form's widgets."""
    for field in form.fields.values():
        widget = field.widget
        if isinstance(widget, forms.CheckboxInput):
            widget.attrs.setdefault("class", "form-check-input")
        elif isinstance(widget, (forms.Select, forms.SelectMultiple)):
            widget.attrs.setdefault("class", "form-select")
        else:
            widget.attrs.setdefault("class", "form-control")
        if isinstance(widget, forms.Textarea):
            widget.attrs.setdefault("rows", 3)


class RevisionSubmitForReviewForm(forms.Form):
    """Submit a DRAFT revision and assign its reviewer in one step.

    Only the reviewer and an optional note are accepted from the browser.
    The revision and acting user are resolved server-side from the URL and
    authenticated request; no hidden identity fields are trusted.
    """

    reviewer = forms.ModelChoiceField(
        queryset=User.objects.none(),
        required=True,
        label="Reviewer",
        empty_label="Select an eligible reviewer",
        help_text=(
            "Only active Document Reviewers who are not the document author "
            "are listed."
        ),
    )
    assignment_reason = forms.CharField(
        required=False,
        label="Assignment note (optional)",
        widget=forms.Textarea(
            attrs={"rows": 3, "placeholder": "Optional note for the reviewer"}
        ),
    )

    def __init__(self, *args, document, user, **kwargs):
        self.document = document
        self.user = user
        super().__init__(*args, **kwargs)
        self.fields[
            "reviewer"
        ].queryset = policies.eligible_workflow_assignees(
            document,
            WorkflowTask.REVIEW,
            actor=user,
        )
        _apply_bootstrap_classes(self)

    def clean_reviewer(self):
        reviewer = self.cleaned_data.get("reviewer")
        if reviewer is not None and not policies.can_be_workflow_assignee(
            reviewer,
            self.document,
            WorkflowTask.REVIEW,
            actor=self.user,
        ):
            raise ValidationError(
                "Select an active, eligible reviewer who is not the document "
                "author."
            )
        return reviewer

    def clean_assignment_reason(self):
        return (self.cleaned_data.get("assignment_reason") or "").strip()


class RevisionWithdrawForm(forms.Form):
    """Withdraw an IN_REVIEW revision with a mandatory reason."""

    reason = forms.CharField(
        required=True,
        label="Withdrawal reason",
        widget=forms.Textarea(
            attrs={"rows": 3, "placeholder": "Why are you withdrawing?"}
        ),
    )

    def __init__(self, *args, revision=None, user=None, **kwargs):
        self.revision = revision
        self.user = user
        super().__init__(*args, **kwargs)
        _apply_bootstrap_classes(self)

    def clean_reason(self):
        reason = (self.cleaned_data.get("reason") or "").strip()
        if not reason:
            raise ValidationError("A withdrawal reason is required.")
        return reason


class RevisionLifecycleForm(RevisionWithdrawForm):
    """Backward-compatible name for the withdrawal form."""


class WorkflowAssignmentForm(forms.Form):
    """Assign a reviewer or approver to a revision's current cycle."""

    assignee = forms.ModelChoiceField(
        queryset=User.objects.none(),
        required=True,
        label="Assignee",
        empty_label="Select an eligible assignee",
    )
    assignment_reason = forms.CharField(
        required=False,
        label="Assignment note (optional)",
        widget=forms.Textarea(
            attrs={"rows": 3, "placeholder": "Optional context for the assignee"}
        ),
    )

    def __init__(
        self,
        *args,
        document,
        task_type,
        actor,
        exclude_user_ids=(),
        **kwargs,
    ):
        self.document = document
        self.task_type = task_type
        self.actor = actor
        super().__init__(*args, **kwargs)
        label = "Reviewer" if task_type == WorkflowTask.REVIEW else "Approver"
        self.fields["assignee"].label = label
        self.fields["assignee"].empty_label = f"Select an eligible {label.lower()}"
        self.fields["assignee"].queryset = policies.eligible_workflow_assignees(
            document,
            task_type,
            actor=actor,
            exclude_user_ids=exclude_user_ids,
        )
        _apply_bootstrap_classes(self)

    def clean_assignee(self):
        assignee = self.cleaned_data.get("assignee")
        if assignee is not None and not policies.can_be_workflow_assignee(
            assignee,
            self.document,
            self.task_type,
            actor=self.actor,
        ):
            raise ValidationError(
                "Select an active, eligible assignee who is not the document "
                "author."
            )
        return assignee

    def clean_assignment_reason(self):
        return (self.cleaned_data.get("assignment_reason") or "").strip()


class WorkflowReassignmentForm(WorkflowAssignmentForm):
    """Supersede an active task and assign an eligible replacement."""

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["assignment_reason"].label = "Reassignment reason (optional)"
        self.fields["assignment_reason"].widget.attrs[
            "placeholder"
        ] = "Optional reason for changing the assignee"


class ReviewDecisionForm(forms.Form):
    """Reviewer decision: accept or request changes."""

    decision = forms.ChoiceField(
        required=True,
        label="Decision",
        choices=[
            ("", "Select a decision"),
            (WorkflowTask.ACCEPT, "Accept"),
            (WorkflowTask.REQUEST_CHANGES, "Request changes"),
        ],
        widget=forms.Select(),
    )
    comments = forms.CharField(
        required=False,
        label="Comments",
        widget=forms.Textarea(
            attrs={"rows": 3, "placeholder": "Feedback for the author"}
        ),
    )

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        _apply_bootstrap_classes(self)

    def clean(self):
        cleaned_data = super().clean()
        decision = cleaned_data.get("decision")
        comments = (cleaned_data.get("comments") or "").strip()
        if decision == WorkflowTask.REQUEST_CHANGES and not comments:
            self.add_error(
                "comments", "A comment is required when requesting changes."
            )
        cleaned_data["comments"] = comments
        return cleaned_data


class ApprovalDecisionForm(forms.Form):
    """Approver decision: accept or reject."""

    decision = forms.ChoiceField(
        required=True,
        label="Decision",
        choices=[
            ("", "Select a decision"),
            (WorkflowTask.ACCEPT, "Accept"),
            (WorkflowTask.REJECT, "Reject"),
        ],
        widget=forms.Select(),
    )
    comments = forms.CharField(
        required=False,
        label="Comments",
        widget=forms.Textarea(
            attrs={"rows": 3, "placeholder": "Approval feedback"}
        ),
    )

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        _apply_bootstrap_classes(self)

    def clean(self):
        cleaned_data = super().clean()
        decision = cleaned_data.get("decision")
        comments = (cleaned_data.get("comments") or "").strip()
        if decision == WorkflowTask.REJECT and not comments:
            self.add_error("comments", "A comment is required when rejecting.")
        cleaned_data["comments"] = comments
        return cleaned_data


class ReleaseRevisionForm(forms.Form):
    """Form for releasing an approved revision."""

    reason = forms.CharField(
        required=False,
        label="Release reason (optional)",
        widget=forms.Textarea(
            attrs={"rows": 3, "placeholder": "Optional reason for the release"}
        ),
    )


class DocumentCategoryForm(StyledModelForm):
    class Meta:
        model = DocumentCategory
        fields = ["name", "description"]
        widgets = {
            "name": forms.TextInput(attrs={"placeholder": "Standard Operating Procedure"}),
            "description": forms.Textarea(attrs={"rows": 3}),
        }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.apply_bootstrap_classes()

    def clean_name(self):
        name = " ".join((self.cleaned_data.get("name") or "").split())
        if not name:
            raise ValidationError("Enter a category name.")
        duplicate = DocumentCategory.objects.filter(name__iexact=name)
        if self.instance.pk:
            duplicate = duplicate.exclude(pk=self.instance.pk)
        if duplicate.exists():
            raise ValidationError(
                "A category with this name already exists."
            )
        return name
