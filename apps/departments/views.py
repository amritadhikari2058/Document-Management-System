"""Department management views.

All state-changing endpoints are POST-only and permission protected. Anonymous
users are redirected to the sign-in page; authenticated users without the
required model permission receive HTTP 403.
"""

from __future__ import annotations

from django.contrib import messages
from django.contrib.auth.decorators import login_required, permission_required
from django.contrib.auth.mixins import LoginRequiredMixin, PermissionRequiredMixin
from django.core.exceptions import PermissionDenied, ValidationError
from django.db import transaction
from django.db.models import Count, Q
from django.shortcuts import get_object_or_404, redirect
from django.views.decorators.http import require_POST
from django.views.generic import CreateView, DetailView, ListView, UpdateView

from .forms import DepartmentForm, MembershipCreateForm
from .models import Department, DepartmentMembership, set_primary_department


class DepartmentPermissionMixin(LoginRequiredMixin, PermissionRequiredMixin):
    """Login required, then a model permission; otherwise HTTP 403."""

    def handle_no_permission(self):
        # Anonymous visitors are sent to the sign-in page; authenticated users
        # without the permission get a 403 rather than a misleading redirect.
        if self.request.user.is_authenticated:
            raise PermissionDenied(self.get_permission_denied_message())
        return super().handle_no_permission()


def _active_member_count_filter() -> Q:
    """Count only memberships of active employees in active departments."""
    return Q(memberships__is_active=True, memberships__user__is_active=True)


class DepartmentListView(DepartmentPermissionMixin, ListView):
    permission_required = "departments.view_department"
    model = Department
    template_name = "departments/department_list.html"
    context_object_name = "departments"
    paginate_by = 15

    def get_queryset(self):
        self.search_term = self.request.GET.get("q", "").strip()
        self.status = self.request.GET.get("status", "all")

        queryset = Department.objects.annotate(
            employee_count=Count(
                "memberships",
                filter=_active_member_count_filter(),
                distinct=True,
            )
        )

        if self.search_term:
            queryset = queryset.filter(
                Q(name__icontains=self.search_term)
                | Q(code__icontains=self.search_term)
                | Q(description__icontains=self.search_term)
            )

        if self.status == "active":
            queryset = queryset.filter(is_active=True)
        elif self.status == "inactive":
            queryset = queryset.filter(is_active=False)

        return queryset.order_by("name")

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        context.update(
            {
                "search_term": self.search_term,
                "status": self.status,
                "status_choices": [
                    ("all", "All departments"),
                    ("active", "Active"),
                    ("inactive", "Inactive"),
                ],
                "total_count": Department.objects.count(),
                "active_count": Department.objects.filter(is_active=True).count(),
                "inactive_count": Department.objects.filter(
                    is_active=False
                ).count(),
                "can_add": self.request.user.has_perm(
                    "departments.add_department"
                ),
            }
        )
        return context


class DepartmentCreateView(DepartmentPermissionMixin, CreateView):
    permission_required = "departments.add_department"
    model = Department
    form_class = DepartmentForm
    template_name = "departments/department_form.html"
    extra_context = {"form_mode": "create"}

    def form_valid(self, form):
        response = super().form_valid(form)
        messages.success(
            self.request,
            f"Department “{self.object.name}” was created.",
        )
        return response


class DepartmentUpdateView(DepartmentPermissionMixin, UpdateView):
    permission_required = "departments.change_department"
    model = Department
    form_class = DepartmentForm
    template_name = "departments/department_form.html"
    extra_context = {"form_mode": "edit"}

    def form_valid(self, form):
        response = super().form_valid(form)
        messages.success(
            self.request,
            f"Department “{self.object.name}” was updated.",
        )
        return response


class DepartmentDetailView(DepartmentPermissionMixin, DetailView):
    permission_required = "departments.view_department"
    model = Department
    template_name = "departments/department_detail.html"
    context_object_name = "department"

    def get_queryset(self):
        return Department.objects.annotate(
            employee_count=Count(
                "memberships",
                filter=_active_member_count_filter(),
                distinct=True,
            )
        )

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        department = self.object
        user = self.request.user

        active_memberships = (
            department.memberships.filter(is_active=True)
            .select_related("user")
            .order_by(
                "-is_primary",
                "user__first_name",
                "user__last_name",
                "user__username",
            )
        )
        membership_history = (
            department.memberships.filter(is_active=False)
            .select_related("user")
            .order_by("-joined_at")
        )

        can_add_membership = user.has_perm(
            "departments.add_departmentmembership"
        )

        context.update(
            {
                "active_memberships": active_memberships,
                "membership_history": membership_history,
                "can_change": user.has_perm("departments.change_department"),
                "can_add_membership": can_add_membership,
                "can_change_membership": user.has_perm(
                    "departments.change_departmentmembership"
                ),
                "membership_form": (
                    MembershipCreateForm(department=department)
                    if can_add_membership and department.is_active
                    else None
                ),
            }
        )
        return context


@login_required
@permission_required("departments.change_department", raise_exception=True)
@require_POST
def department_toggle_active(request, pk):
    """Activate or deactivate a department (POST only)."""
    department = get_object_or_404(Department, pk=pk)

    with transaction.atomic():
        if department.is_active:
            department.is_active = False
            department.save(update_fields=["is_active", "updated_at"])
            # Deactivate active memberships instead of deleting history.
            DepartmentMembership.objects.filter(
                department=department, is_active=True
            ).update(is_active=False, is_primary=False)
            messages.warning(
                request,
                f"Department “{department.name}” was deactivated. Its active "
                "memberships were deactivated and kept in the history.",
            )
        else:
            department.is_active = True
            department.save(update_fields=["is_active", "updated_at"])
            messages.success(
                request,
                f"Department “{department.name}” was activated.",
            )

    return redirect(department.get_absolute_url())


@login_required
@permission_required("departments.add_departmentmembership", raise_exception=True)
@require_POST
def membership_create(request, pk):
    """Add an employee to a department (POST only)."""
    department = get_object_or_404(Department, pk=pk)
    form = MembershipCreateForm(request.POST, department=department)

    if form.is_valid():
        membership = form.save()
        display_name = membership.user.get_full_name() or membership.user.username
        messages.success(
            request,
            f"{display_name} was added to {department.name}.",
        )
    else:
        for errors in form.errors.values():
            for error in errors:
                messages.error(request, error)

    return redirect(department.get_absolute_url())


@login_required
@permission_required(
    "departments.change_departmentmembership", raise_exception=True
)
@require_POST
def membership_set_primary(request, pk):
    """Promote a membership to the employee's primary department (POST only)."""
    membership = get_object_or_404(
        DepartmentMembership.objects.select_related("user", "department"),
        pk=pk,
    )

    try:
        set_primary_department(membership)
    except ValidationError as exc:
        for message in exc.messages:
            messages.error(request, message)
    else:
        messages.success(
            request,
            f"{membership.user} now has {membership.department.name} as "
            "primary department.",
        )

    return redirect(membership.department.get_absolute_url())


@login_required
@permission_required(
    "departments.change_departmentmembership", raise_exception=True
)
@require_POST
def membership_deactivate(request, pk):
    """Record that an employee left a department, keeping the history."""
    membership = get_object_or_404(
        DepartmentMembership.objects.select_related("user", "department"),
        pk=pk,
    )

    if membership.is_active:
        membership.is_active = False
        membership.is_primary = False
        membership.save(update_fields=["is_active", "is_primary"])
        messages.success(
            request,
            f"{membership.user} was removed from {membership.department.name}. "
            "The membership was deactivated, not deleted.",
        )
    else:
        messages.info(request, "This membership is already inactive.")

    return redirect(membership.department.get_absolute_url())


@login_required
@permission_required(
    "departments.change_departmentmembership", raise_exception=True
)
@require_POST
def membership_reactivate(request, pk):
    """Reactivate a previously deactivated membership (POST only)."""
    membership = get_object_or_404(
        DepartmentMembership.objects.select_related("user", "department"),
        pk=pk,
    )

    if membership.is_active:
        messages.info(request, "This membership is already active.")
    elif not membership.user.is_active:
        messages.error(
            request,
            "The employee's account is inactive. Activate the account before "
            "reactivating the membership.",
        )
    elif not membership.department.is_active:
        messages.error(
            request,
            "The department is inactive. Activate the department first.",
        )
    else:
        membership.is_active = True
        membership.save(update_fields=["is_active"])
        messages.success(
            request,
            f"{membership.user} was reactivated in {membership.department.name}.",
        )

    return redirect(membership.department.get_absolute_url())
