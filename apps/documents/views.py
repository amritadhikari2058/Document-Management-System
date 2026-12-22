"""Document Registry views.

Every endpoint enforces the access policy server-side. Documents that a user
may not view are reported as 404 rather than 403 so the registry does not leak
which identifiers exist.
"""

from __future__ import annotations

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.contrib.auth.mixins import LoginRequiredMixin
from django.core.exceptions import PermissionDenied, ValidationError
from django.db.models import Count, Prefetch, Q
from django.http import (
    FileResponse,
    Http404,
    HttpResponseBadRequest,
    HttpResponseForbidden,
)
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse_lazy
from django.views.generic import (
    CreateView,
    DetailView,
    FormView,
    ListView,
    UpdateView,
    View,
)

from apps.departments.models import Department

from . import policies, services
from .forms import (
    ApprovalDecisionForm,
    DocumentCategoryForm,
    DocumentCreateForm,
    DocumentUpdateForm,
    ReleaseRevisionForm,
    ReviewDecisionForm,
    RevisionSubmitForReviewForm,
    RevisionUploadForm,
    RevisionWithdrawForm,
    WorkflowAssignmentForm,
    WorkflowReassignmentForm,
)
from .models import (
    Document,
    DocumentCategory,
    DocumentRevision,
    LifecycleHistory,
    WorkflowTask,
)


class DocumentAccessMixin(LoginRequiredMixin):
    """Require an authenticated, active account before any document access."""

    def dispatch(self, request, *args, **kwargs):
        if request.user.is_authenticated and not request.user.is_active:
            raise PermissionDenied("Inactive accounts cannot access documents.")
        return super().dispatch(request, *args, **kwargs)


class CategoryManagerMixin(DocumentAccessMixin):
    def dispatch(self, request, *args, **kwargs):
        if (
            request.user.is_authenticated
            and request.user.is_active
            and not policies.can_manage_categories(request.user)
        ):
            raise PermissionDenied(
                "Only system administrators can manage document categories."
            )
        return super().dispatch(request, *args, **kwargs)


class DocumentListView(DocumentAccessMixin, ListView):
    template_name = "documents/document_list.html"
    context_object_name = "documents"
    paginate_by = 15

    def get_queryset(self):
        user = self.request.user
        self.search_term = self.request.GET.get("q", "").strip()
        self.category_id = self.request.GET.get("category", "").strip()
        self.department_id = self.request.GET.get("department", "").strip()
        self.status = self.request.GET.get("status", "all")
        self.can_manage = policies.is_document_manager(user)

        queryset = (
            policies.visible_documents(user)
            .select_related("category", "department", "owner")
            .annotate(revision_count=Count("revisions"))
        )

        if self.search_term:
            queryset = queryset.filter(
                Q(document_number__icontains=self.search_term)
                | Q(title__icontains=self.search_term)
            )

        if self.category_id.isdigit():
            queryset = queryset.filter(category_id=int(self.category_id))

        if self.department_id.isdigit():
            queryset = queryset.filter(
                department_id=int(self.department_id)
            )

        if self.can_manage:
            if self.status == "active":
                queryset = queryset.filter(is_active=True)
            elif self.status == "inactive":
                queryset = queryset.filter(is_active=False)
        else:
            # Non-managers never see inactive documents, even by manipulating
            # the query string.
            self.status = "all"
            queryset = queryset.filter(is_active=True)

        return queryset.order_by("-updated_at", "document_number")

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        user = self.request.user
        visible = policies.visible_documents(user)

        if policies.is_document_manager(user):
            filter_departments = Department.objects.filter(
                is_active=True
            ).order_by("name")
        else:
            filter_departments = Department.objects.filter(
                is_active=True,
                pk__in=policies.active_department_ids(user),
            ).order_by("name")

        can_create = any(
            policies.can_create_document(user, department)
            for department in policies.departments_for_document_creation(user)
        )

        context.update(
            {
                "search_term": self.search_term,
                "category_id": self.category_id,
                "department_id": self.department_id,
                "status": self.status,
                "can_manage": self.can_manage,
                "can_create": can_create,
                "can_manage_categories": policies.can_manage_categories(
                    user
                ),
                "categories": DocumentCategory.objects.order_by("name"),
                "filter_departments": filter_departments,
                "status_choices": (
                    [
                        ("all", "All documents"),
                        ("active", "Active"),
                        ("inactive", "Inactive"),
                    ]
                    if self.can_manage
                    else [
                        ("all", "All documents"),
                        ("active", "Active"),
                    ]
                ),
                "total_count": visible.count(),
                "active_count": visible.filter(is_active=True).count(),
                "inactive_count": (
                    visible.filter(is_active=False).count()
                    if self.can_manage
                    else 0
                ),
            }
        )
        return context


class DocumentCreateView(DocumentAccessMixin, CreateView):
    model = Document
    form_class = DocumentCreateForm
    template_name = "documents/document_form.html"
    extra_context = {"form_mode": "create"}

    def dispatch(self, request, *args, **kwargs):
        if (
            request.user.is_authenticated
            and request.user.is_active
            and not policies.departments_for_document_creation(
                request.user
            ).exists()
        ):
            raise PermissionDenied(
                "You need an active department membership and permission to "
                "register documents."
            )
        return super().dispatch(request, *args, **kwargs)

    def get_form_kwargs(self):
        kwargs = super().get_form_kwargs()
        kwargs["user"] = self.request.user
        return kwargs

    def form_valid(self, form):
        department = form.cleaned_data.get("department")
        if not policies.can_create_document(self.request.user, department):
            raise PermissionDenied(
                "Document Authors can only register documents for departments "
                "in which they have an active membership."
            )
        document = form.save(commit=False)
        document.created_by = self.request.user

        try:
            document, revision = services.create_document_with_initial_revision(
                document=document,
                uploaded_file=form.cleaned_data["file"],
                revision_label=form.cleaned_data["revision_label"],
                change_summary=form.cleaned_data["change_summary"],
                uploaded_by=self.request.user,
            )
        except ValidationError as exc:
            form.add_error(None, " ".join(exc.messages))
            return self.form_invalid(form)

        self.object = document
        messages.success(
            self.request,
            f"Document “{document.document_number}” was registered with "
            f"revision {revision.revision_label}.",
        )
        return redirect(document.get_absolute_url())


def _release_eligible_revision(document):
    """Return the newest revision currently satisfying the release preconditions.

    Presentation helper only: it mirrors the state checks that
    ``services.release_revision`` re-validates under row locks (status,
    accepted review and approval with a recorded decision actor in the
    current workflow cycle, not already effective, strictly higher sequence
    than the current effective revision).  The release view and the release
    service remain authoritative; this value only decides whether a release
    form is rendered.
    """
    effective = document.current_effective_revision
    effective_id = document.current_effective_revision_id
    effective_sequence = effective.sequence if effective is not None else None

    candidates = document.revisions.filter(
        status=DocumentRevision.IN_REVIEW
    ).order_by("-sequence")
    for revision in candidates:
        if revision.pk == effective_id:
            continue
        cycle = revision.current_workflow_cycle
        if cycle < 1:
            continue
        if (
            effective_sequence is not None
            and revision.sequence <= effective_sequence
        ):
            continue
        cycle_tasks = revision.workflow_tasks.filter(
            cycle_sequence=cycle,
            status=WorkflowTask.COMPLETED,
            decision=WorkflowTask.ACCEPT,
        )
        if not cycle_tasks.filter(task_type=WorkflowTask.REVIEW).exists():
            continue
        if not (
            cycle_tasks.filter(
                task_type=WorkflowTask.APPROVAL,
                acted_by__isnull=False,
            ).exists()
        ):
            continue
        return revision
    return None


class DocumentDetailView(DocumentAccessMixin, DetailView):
    model = Document
    template_name = "documents/document_detail.html"
    context_object_name = "document"

    def get_queryset(self):
        return policies.visible_documents(self.request.user).select_related(
            "category", "department", "owner", "created_by"
        )

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        document = self.object
        user = self.request.user
        revisions = list(
            document.revisions.select_related("uploaded_by")
            .prefetch_related(
                Prefetch(
                    "workflow_tasks",
                    queryset=WorkflowTask.objects.select_related(
                        "assigned_to", "assigning_user", "acted_by"
                    ).order_by("-assigned_at", "-pk"),
                ),
                Prefetch(
                    "lifecycle_history",
                    queryset=LifecycleHistory.objects.select_related(
                        "acted_by"
                    ).order_by("-timestamp", "-pk"),
                ),
            )
            .order_by("-sequence")
        )
        latest = revisions[0] if revisions else None

        can_transition = policies.can_transition_revision(user, document)
        can_manage_workflow = policies.can_manage_workflow(user, document)
        can_manage = policies.is_document_manager(user)

        # Release presentation data (F-3/F-5): release permission, the newest
        # revision eligible for release, and the release event that made the
        # current effective revision effective.  Computed server-side; the
        # release view + service stay authoritative on every POST.
        can_release = policies.can_release_revision(user, document)
        release_target = (
            _release_eligible_revision(document) if can_release else None
        )
        current_release = None
        if document.current_effective_revision_id is not None:
            current_release = (
                document.releases.filter(
                    revision_id=document.current_effective_revision_id
                )
                .select_related(
                    "revision", "released_by", "previous_effective_revision"
                )
                .first()
            )

        revision_sections = []
        for revision in revisions:
            tasks = list(revision.workflow_tasks.all())
            current_tasks = [
                task
                for task in tasks
                if task.cycle_sequence == revision.current_workflow_cycle
            ]
            historical_tasks = [
                task
                for task in tasks
                if task.cycle_sequence != revision.current_workflow_cycle
            ]
            grouped_history = {}
            for task in historical_tasks:
                grouped_history.setdefault(task.cycle_sequence, []).append(task)
            historical_groups = [
                {"cycle": cycle, "tasks": grouped_history[cycle]}
                for cycle in sorted(grouped_history, reverse=True)
            ]

            has_active_review = any(
                task.task_type == WorkflowTask.REVIEW
                and task.status in WorkflowTask.ACTIVE_STATUSES
                for task in current_tasks
            )
            has_accepted_review = any(
                task.task_type == WorkflowTask.REVIEW
                and task.status == WorkflowTask.COMPLETED
                and task.decision == WorkflowTask.ACCEPT
                for task in current_tasks
            )
            has_active_approval = any(
                task.task_type == WorkflowTask.APPROVAL
                and task.status in WorkflowTask.ACTIVE_STATUSES
                for task in current_tasks
            )
            has_completed_approval = any(
                task.task_type == WorkflowTask.APPROVAL
                and task.status == WorkflowTask.COMPLETED
                for task in current_tasks
            )

            revision_sections.append(
                {
                    "revision": revision,
                    "current_cycle_tasks": current_tasks,
                    "historical_task_groups": historical_groups,
                    "lifecycle_history": list(revision.lifecycle_history.all()),
                    "can_submit": (
                        can_transition
                        and revision.status == DocumentRevision.DRAFT
                    ),
                    "can_withdraw": (
                        can_transition
                        and revision.status == DocumentRevision.IN_REVIEW
                        # The current effective revision is controlled by the
                        # release service only and can never be withdrawn.
                        and revision.pk
                        != document.current_effective_revision_id
                    ),
                    "can_manage_workflow": (
                        can_manage_workflow
                        and revision.status == DocumentRevision.IN_REVIEW
                    ),
                    "can_assign_reviewer": (
                        can_manage_workflow
                        and revision.status == DocumentRevision.IN_REVIEW
                        and not has_active_review
                        and not has_accepted_review
                    ),
                    "can_assign_approver": (
                        can_manage_workflow
                        and revision.status == DocumentRevision.IN_REVIEW
                        and has_accepted_review
                        and not has_active_approval
                        and not has_completed_approval
                    ),
                }
            )

        context.update(
            {
                "revisions": revisions,
                "latest_revision": latest,
                "revision_sections": revision_sections,
                "can_edit": policies.can_edit_document_metadata(
                    user, document
                ),
                "can_upload": policies.can_upload_revision(user, document),
                "can_download": policies.can_download_document(
                    user, document
                ),
                "can_manage_workflow": can_manage_workflow,
                "can_manage": can_manage,
                "can_release": can_release,
                "release_target": release_target,
                "current_release": current_release,
            }
        )
        return context


class DocumentUpdateView(DocumentAccessMixin, UpdateView):
    model = Document
    form_class = DocumentUpdateForm
    template_name = "documents/document_form.html"
    context_object_name = "document"
    extra_context = {"form_mode": "edit"}

    def get_object(self, queryset=None):
        document = super().get_object(queryset)
        if not policies.can_edit_document_metadata(
            self.request.user, document
        ):
            raise Http404
        return document

    def get_form_kwargs(self):
        kwargs = super().get_form_kwargs()
        kwargs["user"] = self.request.user
        kwargs["can_manage"] = policies.is_document_manager(
            self.request.user
        )
        return kwargs

    def form_valid(self, form):
        response = super().form_valid(form)
        messages.success(
            self.request,
            f"Document “{self.object.document_number}” was updated.",
        )
        return response


class RevisionCreateView(DocumentAccessMixin, FormView):
    template_name = "documents/revision_form.html"
    form_class = RevisionUploadForm

    def dispatch(self, request, *args, **kwargs):
        self.document = None
        if request.user.is_authenticated and request.user.is_active:
            self.document = get_object_or_404(
                Document.objects.select_related(
                    "category", "department", "owner"
                ),
                pk=kwargs["pk"],
            )
            if not policies.can_view_document(request.user, self.document):
                raise Http404("Document not found.")
            if not policies.can_upload_revision(
                request.user, self.document
            ):
                raise PermissionDenied(
                    "You are not allowed to upload revisions for this "
                    "document."
                )
        return super().dispatch(request, *args, **kwargs)

    def get_form_kwargs(self):
        kwargs = super().get_form_kwargs()
        kwargs["document"] = self.document
        return kwargs

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        context["document"] = self.document
        context["next_sequence"] = (
            self.document.revisions.count() + 1
            if self.document
            else None
        )
        return context

    def form_valid(self, form):
        try:
            revision = services.add_revision(
                document=self.document,
                uploaded_file=form.cleaned_data["file"],
                revision_label=form.cleaned_data["revision_label"],
                change_summary=form.cleaned_data["change_summary"],
                uploaded_by=self.request.user,
            )
        except ValidationError as exc:
            form.add_error(None, " ".join(exc.messages))
            return self.form_invalid(form)

        messages.success(
            self.request,
            f"Revision {revision.revision_label} was added to "
            f"“{self.document.document_number}”.",
        )
        return redirect(self.document.get_absolute_url())


def _exception_text(exc):
    """Readable text for service exceptions in form/error displays."""
    if isinstance(exc, ValidationError) and hasattr(exc, "messages"):
        return " ".join(exc.messages)
    return str(exc)


class RevisionDocumentMixin(DocumentAccessMixin):
    """Resolve a visible document for revision-scoped views.

    Inaccessible documents return 404 so identifiers are not disclosed.
    """

    def dispatch(self, request, *args, **kwargs):
        self.document = None
        if request.user.is_authenticated and request.user.is_active:
            self.document = get_object_or_404(
                policies.visible_documents(request.user).select_related(
                    "category", "department", "owner"
                ),
                pk=kwargs["pk"],
            )
        return super().dispatch(request, *args, **kwargs)

    def get_revision(self, revision_pk):
        return get_object_or_404(
            DocumentRevision,
            pk=revision_pk,
            document=self.document,
        )


class RevisionSubmitForReviewView(RevisionDocumentMixin, View):
    """Submit a draft revision for review (DRAFT → IN_REVIEW).

    A reviewer is mandatory and is selected on the same form. The view is
    thin: every state change is performed by
    :func:`services.submit_revision_for_review`.
    """

    template_name = "documents/revision_lifecycle_action.html"

    def _check_authorised(self, request):
        if not policies.can_transition_revision(
            request.user, self.document
        ):
            raise PermissionDenied(
                "You are not authorised to submit this revision for review."
            )

    def _context(self, revision, form):
        return {
            "form": form,
            "action_type": "submit",
            "document": self.document,
            "revision": revision,
        }

    def get(self, request, *args, **kwargs):
        revision = self.get_revision(kwargs["revision_pk"])
        self._check_authorised(request)
        if revision.status != DocumentRevision.DRAFT:
            return HttpResponseBadRequest(
                "Revision is not in DRAFT state."
            )
        form = RevisionSubmitForReviewForm(
            document=self.document,
            user=request.user,
        )
        return render(
            request, self.template_name, self._context(revision, form)
        )

    def post(self, request, *args, **kwargs):
        revision = self.get_revision(kwargs["revision_pk"])
        self._check_authorised(request)
        if revision.status != DocumentRevision.DRAFT:
            return HttpResponseBadRequest(
                "Revision is not in DRAFT state."
            )
        form = RevisionSubmitForReviewForm(
            request.POST,
            document=self.document,
            user=request.user,
        )
        if not form.is_valid():
            # Re-display the bound form so the reviewer selection and note
            # survive validation errors.
            return render(
                request, self.template_name, self._context(revision, form)
            )

        try:
            task = services.submit_revision_for_review(
                revision=revision,
                user=request.user,
                reviewer=form.cleaned_data["reviewer"],
                assignment_reason=form.cleaned_data.get(
                    "assignment_reason", ""
                ),
            )
        except services.WorkflowPermissionDenied:
            return HttpResponseForbidden(
                "You are not authorised to perform this action."
            )
        except PermissionDenied:
            return HttpResponseForbidden(
                "You are not authorised to perform this action."
            )
        except services.WorkflowValidationError as exc:
            form.add_error(None, _exception_text(exc))
            return render(
                request, self.template_name, self._context(revision, form)
            )
        except services.WorkflowStateError as exc:
            form.add_error(None, _exception_text(exc))
            return render(
                request,
                self.template_name,
                self._context(revision, form),
                status=400,
            )

        revision.refresh_from_db()
        reviewer = task.assigned_to
        reviewer_name = (
            reviewer.get_full_name() or reviewer.username
        ).strip()
        messages.success(
            request,
            f"Revision {revision.revision_label} submitted for review "
            f"(cycle {revision.current_workflow_cycle}); "
            f"{reviewer_name} assigned as reviewer.",
        )
        return redirect("documents:detail", pk=self.document.pk)


class RevisionWithdrawFromReviewView(RevisionDocumentMixin, View):
    """Withdraw a revision from review (IN_REVIEW → DRAFT)."""

    template_name = "documents/revision_lifecycle_action.html"

    def _check_authorised(self, request):
        if not policies.can_transition_revision(
            request.user, self.document
        ):
            raise PermissionDenied(
                "You are not authorised to withdraw this revision from review."
            )

    def _context(self, revision, form):
        return {
            "form": form,
            "action_type": "withdraw",
            "document": self.document,
            "revision": revision,
        }

    def get(self, request, *args, **kwargs):
        revision = self.get_revision(kwargs["revision_pk"])
        self._check_authorised(request)
        if revision.status != DocumentRevision.IN_REVIEW:
            raise Http404("Revision is not in IN_REVIEW state.")
        form = RevisionWithdrawForm(revision=revision, user=request.user)
        return render(
            request, self.template_name, self._context(revision, form)
        )

    def post(self, request, *args, **kwargs):
        revision = self.get_revision(kwargs["revision_pk"])
        self._check_authorised(request)
        if revision.status != DocumentRevision.IN_REVIEW:
            return HttpResponseBadRequest(
                "Revision is not in IN_REVIEW state."
            )
        form = RevisionWithdrawForm(
            request.POST,
            revision=revision,
            user=request.user,
        )
        if not form.is_valid():
            return render(
                request,
                self.template_name,
                self._context(revision, form),
                status=400,
            )

        try:
            services.withdraw_from_review(
                revision=revision,
                user=request.user,
                reason=form.cleaned_data["reason"],
            )
        except services.WorkflowPermissionDenied:
            return HttpResponseForbidden(
                "You are not authorised to perform this action."
            )
        except PermissionDenied:
            return HttpResponseForbidden(
                "You are not authorised to perform this action."
            )
        except services.WorkflowValidationError as exc:
            form.add_error("reason", _exception_text(exc))
            return render(
                request,
                self.template_name,
                self._context(revision, form),
                status=400,
            )
        except services.WorkflowStateError as exc:
            form.add_error(None, _exception_text(exc))
            return render(
                request,
                self.template_name,
                self._context(revision, form),
                status=400,
            )

        revision.refresh_from_db()
        messages.success(
            request,
            f"Revision {revision.revision_label} withdrawn from review; "
            "the revision is back in Draft.",
        )
        return redirect("documents:detail", pk=self.document.pk)


class ReleaseRevisionView(DocumentAccessMixin, View):
    """Handle the release of an approved revision.

    POST-only. The release action makes the revision the current effective
    controlled document. Only eligible users (managers, department heads in
    scope, and other authorized roles) may access this endpoint.

    The form accepts an optional ``reason`` field. On success, the revision
    becomes the current effective revision and a historical release event is
    recorded.
    """

    def dispatch(self, request, *args, **kwargs):
        # Resolve the document using the same pattern as RevisionDocumentMixin
        self.document = None
        if request.user.is_authenticated and request.user.is_active:
            from .models import Document
            self.document = get_object_or_404(
                Document.objects.select_related(
                    "category", "department", "owner"
                ),
                pk=kwargs["pk"],
            )
            if not policies.can_view_document(request.user, self.document):
                raise Http404("Document not found.")
        return super().dispatch(request, *args, **kwargs)

    def post(self, request, *args, **kwargs):
        revision_id = kwargs["revision_pk"]
        user = request.user

        from .models import DocumentRevision
        from . import policies
        from . import services

        # Resolve the revision, ensuring it belongs to the document
        self.revision = get_object_or_404(
            DocumentRevision.objects.select_related("document"),
            pk=revision_id,
            document=self.document,
        )

        # Re-check authorization inside the request flow
        if not policies.can_release_revision(user, self.document):
            raise PermissionDenied(
                "You are not authorised to release this revision."
            )

        form = ReleaseRevisionForm(request.POST)
        if not form.is_valid():
            # Re-display the document detail with form errors
            return redirect("documents:detail", pk=self.document.pk)

        try:
            release_event = services.release_revision(
                revision=self.revision,
                released_by=user,
                reason=form.cleaned_data.get("reason", ""),
            )
        except services.WorkflowPermissionDenied as exc:
            return HttpResponseForbidden(str(exc))
        except services.WorkflowStateError as exc:
            # Add error to the document detail page
            messages.error(request, str(exc))
            return redirect("documents:detail", pk=self.document.pk)

        # The service committed successfully. The presentation message must
        # never raise: all values come from the returned DocumentRelease event
        # (previous effective revision is a field of that event, not of the
        # revision).
        previous = release_event.previous_effective_revision
        messages.success(
            request,
            f"Revision {release_event.revision.revision_label} released as "
            f"effective. Previous effective: "
            f"{previous.revision_label if previous else 'none'} "
            f"(released by {release_event.released_by.username}).",
        )
        return redirect("documents:detail", pk=self.document.pk)


@login_required
def revision_download(request, pk, revision_pk):
    """Serve one controlled file after a fresh authorization check."""
    if not request.user.is_active:
        raise PermissionDenied("Inactive accounts cannot download documents.")

    revision = get_object_or_404(
        DocumentRevision.objects.select_related("document"),
        pk=revision_pk,
        document_id=pk,
    )

    if not policies.can_download_revision(request.user, revision):
        raise Http404("Revision not found.")

    try:
        exists = revision.file.storage.exists(revision.file.name)
    except (ValueError, OSError):
        exists = False
    if not exists:
        raise Http404("The stored file is no longer available.")

    try:
        handle = revision.file.open("rb")
    except (FileNotFoundError, OSError) as exc:
        raise Http404("The stored file is no longer available.") from exc

    response = FileResponse(
        handle,
        as_attachment=True,
        filename=revision.safe_filename,
        content_type="application/octet-stream",
    )
    response["X-Content-Type-Options"] = "nosniff"
    return response


TASK_SELECT_RELATED = (
    "assigned_to",
    "assigning_user",
    "acted_by",
    "revision__uploaded_by",
    "revision__document",
    "revision__document__category",
    "revision__document__department",
    "revision__document__owner",
)


def _task_detail_context(user, task, action_form=None, task_error=None):
    """Shared context for the task detail/action page (no N+1 queries)."""
    revision = task.revision
    document = revision.document

    workflow_tasks = list(
        revision.workflow_tasks.select_related(
            "assigned_to", "assigning_user", "acted_by"
        ).order_by("-cycle_sequence", "-assigned_at", "-pk")
    )
    grouped = {}
    for item in workflow_tasks:
        grouped.setdefault(item.cycle_sequence, []).append(item)
    history_groups = [
        {"cycle": cycle, "tasks": grouped[cycle]}
        for cycle in sorted(grouped, reverse=True)
    ]

    accepted_review = next(
        (
            item
            for item in workflow_tasks
            if item.task_type == WorkflowTask.REVIEW
            and item.cycle_sequence == task.cycle_sequence
            and item.status == WorkflowTask.COMPLETED
            and item.decision == WorkflowTask.ACCEPT
        ),
        None,
    )
    lifecycle_history = list(
        revision.lifecycle_history.select_related("acted_by").order_by(
            "-timestamp", "-pk"
        )
    )
    if action_form is None:
        action_form = (
            ReviewDecisionForm()
            if task.task_type == WorkflowTask.REVIEW
            else ApprovalDecisionForm()
        )

    can_act = (
        policies.can_complete_workflow_task(user, task)
        and revision.status == DocumentRevision.IN_REVIEW
        and task.cycle_sequence == revision.current_workflow_cycle
    )
    can_start_task = (
        can_act
        and task.status == WorkflowTask.PENDING
        and policies.can_start_workflow_task(user, task)
    )

    return {
        "task": task,
        "document": document,
        "revision": revision,
        "action_form": action_form,
        "can_act": can_act,
        "can_start_task": can_start_task,
        "can_download": policies.can_download_revision(user, revision),
        "accepted_review": accepted_review,
        "task_is_closed": task.status not in WorkflowTask.ACTIVE_STATUSES,
        "workflow_history_groups": history_groups,
        "lifecycle_history": lifecycle_history,
        "task_error": task_error,
    }


class WorkflowTaskListView(DocumentAccessMixin, ListView):
    """Assigned review or approval tasks for the current user only."""

    template_name = "documents/workflow_task_list.html"
    context_object_name = "tasks"
    task_type = None
    page_title = "Workflow tasks"

    def get_queryset(self):
        user = self.request.user
        return (
            policies.visible_workflow_tasks(user)
            .filter(task_type=self.task_type)
            .select_related(*TASK_SELECT_RELATED)
            .order_by("-assigned_at", "-pk")
        )

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        tasks = list(context["tasks"])
        context.update(
            {
                "task_type": self.task_type,
                "task_type_label": (
                    "Review"
                    if self.task_type == WorkflowTask.REVIEW
                    else "Approval"
                ),
                "page_title": self.page_title,
                "active_tasks": [
                    task
                    for task in tasks
                    if task.status in WorkflowTask.ACTIVE_STATUSES
                ],
                "history_tasks": [
                    task
                    for task in tasks
                    if task.status not in WorkflowTask.ACTIVE_STATUSES
                ],
            }
        )
        return context


class ReviewTaskListView(WorkflowTaskListView):
    task_type = WorkflowTask.REVIEW
    page_title = "My review tasks"


class ApprovalTaskListView(WorkflowTaskListView):
    task_type = WorkflowTask.APPROVAL
    page_title = "My approval tasks"


class WorkflowTaskDetailView(DocumentAccessMixin, View):
    """Detail and decision form for one task assigned to the current user."""

    template_name = "documents/workflow_task_detail.html"

    def get_task(self, request, pk):
        task = get_object_or_404(
            WorkflowTask.objects.select_related(*TASK_SELECT_RELATED),
            pk=pk,
        )
        if not policies.can_view_workflow_task(request.user, task):
            raise Http404("Task not found.")
        return task

    def render_detail(
        self, request, task, action_form=None, task_error=None, status=200
    ):
        context = _task_detail_context(
            request.user,
            task,
            action_form=action_form,
            task_error=task_error,
        )
        return render(
            request, self.template_name, context, status=status
        )

    def get(self, request, *args, **kwargs):
        task = self.get_task(request, kwargs["pk"])
        return self.render_detail(request, task)

    def post(self, request, *args, **kwargs):
        task = self.get_task(request, kwargs["pk"])
        if task.task_type == WorkflowTask.REVIEW:
            form = ReviewDecisionForm(request.POST)
        else:
            form = ApprovalDecisionForm(request.POST)

        if not form.is_valid():
            return self.render_detail(request, task, action_form=form)

        decision = form.cleaned_data["decision"]
        comments = form.cleaned_data.get("comments", "")
        try:
            if task.task_type == WorkflowTask.REVIEW:
                services.complete_review_task(
                    task=task,
                    user=request.user,
                    decision=decision,
                    comments=comments,
                )
            else:
                services.complete_approval_task(
                    task=task,
                    user=request.user,
                    decision=decision,
                    comments=comments,
                )
        except services.WorkflowPermissionDenied:
            return HttpResponseForbidden(
                "You are not authorised to complete this task."
            )
        except PermissionDenied:
            return HttpResponseForbidden(
                "You are not authorised to complete this task."
            )
        except services.WorkflowValidationError as exc:
            form.add_error(None, _exception_text(exc))
            return self.render_detail(request, task, action_form=form)
        except services.WorkflowStateError as exc:
            form.add_error(None, _exception_text(exc))
            return self.render_detail(
                request, task, action_form=form, status=400
            )

        task.refresh_from_db()
        if task.task_type == WorkflowTask.REVIEW:
            if decision == WorkflowTask.ACCEPT:
                message = (
                    f"Review task for {task.revision.document.document_number} "
                    f"rev {task.revision.revision_label} accepted. The revision "
                    "remains In Review pending approval."
                )
            else:
                message = (
                    f"Changes requested for "
                    f"{task.revision.document.document_number} rev "
                    f"{task.revision.revision_label}; the revision is back in "
                    "Draft."
                )
        else:
            if decision == WorkflowTask.ACCEPT:
                message = (
                    f"Approval task for "
                    f"{task.revision.document.document_number} rev "
                    f"{task.revision.revision_label} accepted. The revision "
                    "remains In Review; it has not been released or made "
                    "effective."
                )
            else:
                message = (
                    f"Approval rejected for "
                    f"{task.revision.document.document_number} rev "
                    f"{task.revision.revision_label}; the revision is back in "
                    "Draft."
                )
        messages.success(request, message)
        return redirect("documents:task_detail", pk=task.pk)


class WorkflowTaskStartView(DocumentAccessMixin, View):
    """POST-only action to move an assigned pending task to in-progress."""

    http_method_names = ["post"]

    def post(self, request, *args, **kwargs):
        task = get_object_or_404(
            WorkflowTask.objects.select_related(*TASK_SELECT_RELATED),
            pk=kwargs["pk"],
        )
        if not policies.can_view_workflow_task(request.user, task):
            raise Http404("Task not found.")
        try:
            services.start_workflow_task(task=task, user=request.user)
        except services.WorkflowPermissionDenied:
            return HttpResponseForbidden(
                "Only the assigned user can start this task."
            )
        except PermissionDenied:
            return HttpResponseForbidden(
                "Only the assigned user can start this task."
            )
        except services.WorkflowStateError as exc:
            context = _task_detail_context(
                request.user, task, task_error=_exception_text(exc)
            )
            return render(
                request,
                "documents/workflow_task_detail.html",
                context,
                status=400,
            )
        task.refresh_from_db()
        messages.success(
            request, f"{task.get_task_type_display()} task started."
        )
        return redirect("documents:task_detail", pk=task.pk)


class RevisionAssignTaskView(RevisionDocumentMixin, View):
    """Assign a reviewer or approver to the revision's current cycle."""

    template_name = "documents/workflow_assignment.html"
    task_type = WorkflowTask.REVIEW

    def _check_manage(self, request):
        if not policies.can_manage_workflow(
            request.user, self.document
        ):
            raise PermissionDenied(
                "You are not authorised to assign workflow tasks for this "
                "document."
            )

    def _exclude_ids(self, revision):
        if self.task_type == WorkflowTask.APPROVAL:
            return policies.accepted_reviewer_ids(revision)
        return set()

    def _state_error(self, revision):
        if revision.status != DocumentRevision.IN_REVIEW:
            return (
                "Workflow tasks can only be assigned while the revision is "
                "in review."
            )
        if revision.current_workflow_cycle < 1:
            return "The revision has no active workflow cycle."
        cycle = revision.current_workflow_cycle
        tasks = WorkflowTask.objects.filter(
            revision=revision, cycle_sequence=cycle
        )
        if self.task_type == WorkflowTask.REVIEW:
            if tasks.filter(
                task_type=WorkflowTask.REVIEW,
                status__in=WorkflowTask.ACTIVE_STATUSES,
            ).exists():
                return "An active review task already exists for this cycle."
            if tasks.filter(
                task_type=WorkflowTask.REVIEW,
                status=WorkflowTask.COMPLETED,
                decision=WorkflowTask.ACCEPT,
            ).exists():
                return (
                    "The review for this cycle is already accepted; an "
                    "approval task can now be assigned."
                )
            if tasks.filter(
                task_type=WorkflowTask.REVIEW,
                status=WorkflowTask.COMPLETED,
            ).exists():
                return (
                    "The review for this cycle is already complete; a new "
                    "cycle requires another submission."
                )
        else:
            if not tasks.filter(
                task_type=WorkflowTask.REVIEW,
                status=WorkflowTask.COMPLETED,
                decision=WorkflowTask.ACCEPT,
            ).exists():
                return (
                    "Approval can only be assigned after the review is "
                    "accepted."
                )
            if tasks.filter(
                task_type=WorkflowTask.APPROVAL,
                status__in=WorkflowTask.ACTIVE_STATUSES,
            ).exists():
                return "An active approval task already exists for this cycle."
            if tasks.filter(
                task_type=WorkflowTask.APPROVAL,
                status=WorkflowTask.COMPLETED,
            ).exists():
                return (
                    "The approval for this cycle is already complete; a new "
                    "cycle requires another submission."
                )
        return None

    def _context(self, revision, form, error=None):
        label = "Reviewer" if self.task_type == WorkflowTask.REVIEW else "Approver"
        return {
            "document": self.document,
            "revision": revision,
            "task": None,
            "form": form,
            "error": error,
            "task_type": self.task_type,
            "task_type_label": label,
            "page_title": f"Assign {label.lower()}",
            "submit_label": f"Assign {label.lower()}",
            "is_reassignment": False,
        }

    def get(self, request, *args, **kwargs):
        revision = self.get_revision(kwargs["revision_pk"])
        self._check_manage(request)
        error = self._state_error(revision)
        form = WorkflowAssignmentForm(
            document=self.document,
            task_type=self.task_type,
            actor=request.user,
            exclude_user_ids=self._exclude_ids(revision),
        )
        return render(
            request,
            self.template_name,
            self._context(revision, form, error=error),
            status=400 if error else 200,
        )

    def post(self, request, *args, **kwargs):
        revision = self.get_revision(kwargs["revision_pk"])
        self._check_manage(request)
        error = self._state_error(revision)
        if error:
            return render(
                request,
                self.template_name,
                self._context(revision, None, error=error),
                status=400,
            )
        form = WorkflowAssignmentForm(
            request.POST,
            document=self.document,
            task_type=self.task_type,
            actor=request.user,
            exclude_user_ids=self._exclude_ids(revision),
        )
        if not form.is_valid():
            return render(
                request, self.template_name, self._context(revision, form)
            )

        assignee = form.cleaned_data["assignee"]
        reason = form.cleaned_data.get("assignment_reason", "")
        try:
            if self.task_type == WorkflowTask.REVIEW:
                task = services.assign_reviewer(
                    revision=revision,
                    reviewer=assignee,
                    actor=request.user,
                    reason=reason,
                )
            else:
                task = services.assign_approver(
                    revision=revision,
                    approver=assignee,
                    actor=request.user,
                    reason=reason,
                )
        except services.WorkflowPermissionDenied:
            return HttpResponseForbidden(
                "You are not authorised to assign workflow tasks for this "
                "document."
            )
        except PermissionDenied:
            return HttpResponseForbidden(
                "You are not authorised to assign workflow tasks for this "
                "document."
            )
        except services.WorkflowValidationError as exc:
            form.add_error(None, _exception_text(exc))
            return render(
                request, self.template_name, self._context(revision, form)
            )
        except services.WorkflowStateError as exc:
            form.add_error(None, _exception_text(exc))
            return render(
                request,
                self.template_name,
                self._context(revision, form),
                status=400,
            )

        label = (
            "Reviewer" if self.task_type == WorkflowTask.REVIEW else "Approver"
        )
        assignee_name = (
            assignee.get_full_name() or assignee.username
        ).strip()
        messages.success(
            request,
            f"{label} {assignee_name} assigned to revision "
            f"{revision.revision_label} (cycle {task.cycle_sequence}).",
        )
        return redirect("documents:detail", pk=self.document.pk)


class WorkflowTaskReassignView(RevisionDocumentMixin, View):
    """Reassign an active task via the reassignment service only."""

    template_name = "documents/workflow_assignment.html"

    def _check_manage(self, request):
        if not policies.can_manage_workflow(
            request.user, self.document
        ):
            raise PermissionDenied(
                "You are not authorised to reassign workflow tasks for this "
                "document."
            )

    def _get_task(self, task_pk):
        return get_object_or_404(
            WorkflowTask.objects.select_related(*TASK_SELECT_RELATED),
            pk=task_pk,
            revision__document=self.document,
        )

    def _state_error(self, task):
        revision = task.revision
        if task.status not in WorkflowTask.ACTIVE_STATUSES:
            return (
                "Only an active task can be reassigned; closed tasks are "
                "historical records."
            )
        if revision.status != DocumentRevision.IN_REVIEW:
            return (
                "Workflow tasks can only be reassigned while the revision is "
                "in review."
            )
        if task.cycle_sequence != revision.current_workflow_cycle:
            return "This task belongs to a previous workflow cycle."
        if WorkflowTask.objects.filter(
            revision=revision,
            task_type=task.task_type,
            cycle_sequence=task.cycle_sequence,
            status=WorkflowTask.COMPLETED,
        ).exists():
            return (
                "A completed task of this type already exists for this "
                "workflow cycle."
            )
        return None

    def _exclude_ids(self, task):
        if task.task_type == WorkflowTask.APPROVAL:
            return policies.accepted_reviewer_ids(
                task.revision, task.cycle_sequence
            )
        return set()

    def _context(self, task, form, error=None):
        label = (
            "Reviewer" if task.task_type == WorkflowTask.REVIEW else "Approver"
        )
        return {
            "document": self.document,
            "revision": task.revision,
            "task": task,
            "form": form,
            "error": error,
            "task_type": task.task_type,
            "task_type_label": label,
            "page_title": f"Reassign {label.lower()}",
            "submit_label": f"Reassign {label.lower()}",
            "is_reassignment": True,
        }

    def get(self, request, *args, **kwargs):
        self._check_manage(request)
        task = self._get_task(kwargs["task_pk"])
        error = self._state_error(task)
        form = WorkflowReassignmentForm(
            document=self.document,
            task_type=task.task_type,
            actor=request.user,
            exclude_user_ids=self._exclude_ids(task),
        )
        return render(
            request,
            self.template_name,
            self._context(task, form, error=error),
            status=400 if error else 200,
        )

    def post(self, request, *args, **kwargs):
        self._check_manage(request)
        task = self._get_task(kwargs["task_pk"])
        error = self._state_error(task)
        form = WorkflowReassignmentForm(
            request.POST,
            document=self.document,
            task_type=task.task_type,
            actor=request.user,
            exclude_user_ids=self._exclude_ids(task),
        )
        if error:
            return render(
                request,
                self.template_name,
                self._context(task, form, error=error),
                status=400,
            )
        if not form.is_valid():
            return render(
                request, self.template_name, self._context(task, form)
            )

        assignee = form.cleaned_data["assignee"]
        old_assignee = task.assigned_to
        try:
            new_task = services.reassign_workflow_task(
                task=task,
                assignee=assignee,
                actor=request.user,
                reason=form.cleaned_data.get("assignment_reason", ""),
            )
        except services.WorkflowPermissionDenied:
            return HttpResponseForbidden(
                "You are not authorised to reassign workflow tasks for this "
                "document."
            )
        except PermissionDenied:
            return HttpResponseForbidden(
                "You are not authorised to reassign workflow tasks for this "
                "document."
            )
        except services.WorkflowValidationError as exc:
            form.add_error(None, _exception_text(exc))
            return render(
                request, self.template_name, self._context(task, form)
            )
        except services.WorkflowStateError as exc:
            form.add_error(None, _exception_text(exc))
            return render(
                request,
                self.template_name,
                self._context(task, form),
                status=400,
            )

        old_name = (
            old_assignee.get_full_name() or old_assignee.username
        ).strip()
        new_name = (assignee.get_full_name() or assignee.username).strip()
        label = (
            "Reviewer" if task.task_type == WorkflowTask.REVIEW else "Approver"
        )
        messages.success(
            request,
            f"{label} reassigned from {old_name} to {new_name} for revision "
            f"{task.revision.revision_label} "
            f"(cycle {new_task.cycle_sequence}); the previous assignment is "
            "retained in history.",
        )
        return redirect("documents:detail", pk=self.document.pk)


class CategoryListView(CategoryManagerMixin, ListView):
    template_name = "documents/category_list.html"
    context_object_name = "categories"

    def get_queryset(self):
        return DocumentCategory.objects.annotate(
            document_count=Count("documents")
        ).order_by("name")


class CategoryCreateView(CategoryManagerMixin, CreateView):
    model = DocumentCategory
    form_class = DocumentCategoryForm
    template_name = "documents/category_form.html"
    success_url = reverse_lazy("documents:category_list")
    extra_context = {"form_mode": "create"}

    def form_valid(self, form):
        response = super().form_valid(form)
        messages.success(
            self.request,
            f"Category “{self.object.name}” was created.",
        )
        return response


class CategoryUpdateView(CategoryManagerMixin, UpdateView):
    model = DocumentCategory
    form_class = DocumentCategoryForm
    template_name = "documents/category_form.html"
    success_url = reverse_lazy("documents:category_list")
    context_object_name = "category"
    extra_context = {"form_mode": "edit"}

    def form_valid(self, form):
        response = super().form_valid(form)
        messages.success(
            self.request,
            f"Category “{self.object.name}” was updated.",
        )
        return response
