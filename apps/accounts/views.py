"""Authentication and account-administration views.

Public self-registration is deliberately not implemented: accounts are created
by an authorised administrator. Management views are permission protected in
the view layer, not just hidden in templates.
"""

from __future__ import annotations

from django.contrib import messages
from django.contrib.auth import views as auth_views
from django.contrib.auth.decorators import login_required, permission_required
from django.contrib.auth.mixins import LoginRequiredMixin, PermissionRequiredMixin
from django.contrib.auth.models import Group
from django.core.exceptions import PermissionDenied
from django.db import transaction
from django.db.models import Count, OuterRef, Q, Subquery
from django.shortcuts import get_object_or_404, redirect
from django.urls import reverse, reverse_lazy
from django.views.decorators.http import require_POST
from django.views.generic import CreateView, DetailView, ListView, UpdateView

from apps.departments.models import DepartmentMembership

from . import policies
from .forms import DMSAuthenticationForm, UserCreateForm, UserUpdateForm
from .models import User


class LoginView(auth_views.LoginView):
    template_name = "registration/login.html"
    form_class = DMSAuthenticationForm
    redirect_authenticated_user = True


class LogoutView(auth_views.LogoutView):
    next_page = reverse_lazy("accounts:login")


class AccountPermissionMixin(LoginRequiredMixin, PermissionRequiredMixin):
    """Login required, then a model permission; otherwise HTTP 403."""

    def handle_no_permission(self):
        # Anonymous visitors are sent to the sign-in page; authenticated users
        # without the permission get a 403 rather than a misleading redirect.
        if self.request.user.is_authenticated:
            raise PermissionDenied(self.get_permission_denied_message())
        return super().handle_no_permission()


class UserListView(AccountPermissionMixin, ListView):
    permission_required = "accounts.view_user"
    model = User
    template_name = "accounts/user_list.html"
    context_object_name = "users"
    paginate_by = 20

    def get_queryset(self):
        self.search_term = self.request.GET.get("q", "").strip()
        self.status = self.request.GET.get("status", "all")

        primary_department = Subquery(
            DepartmentMembership.objects.filter(
                user=OuterRef("pk"),
                is_active=True,
                is_primary=True,
            ).values("department__name")[:1]
        )

        queryset = (
            User.objects.annotate(primary_department=primary_department)
            .prefetch_related("groups")
            .order_by("username")
        )

        if self.search_term:
            queryset = queryset.filter(
                Q(username__icontains=self.search_term)
                | Q(employee_id__icontains=self.search_term)
                | Q(first_name__icontains=self.search_term)
                | Q(last_name__icontains=self.search_term)
                | Q(email__icontains=self.search_term)
            )

        if self.status == "active":
            queryset = queryset.filter(is_active=True)
        elif self.status == "inactive":
            queryset = queryset.filter(is_active=False)

        return queryset

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        context.update(
            {
                "search_term": self.search_term,
                "status": self.status,
                "status_choices": [
                    ("all", "All accounts"),
                    ("active", "Active"),
                    ("inactive", "Inactive"),
                ],
                "total_count": User.objects.count(),
                "active_count": User.objects.filter(is_active=True).count(),
                "inactive_count": User.objects.filter(is_active=False).count(),
                "can_add": self.request.user.has_perm("accounts.add_user"),
            }
        )
        return context


class UserCreateView(AccountPermissionMixin, CreateView):
    permission_required = "accounts.add_user"
    model = User
    form_class = UserCreateForm
    template_name = "accounts/user_form.html"
    extra_context = {"form_mode": "create"}

    def get_form_kwargs(self):
        kwargs = super().get_form_kwargs()
        kwargs["request_user"] = self.request.user
        return kwargs

    def form_valid(self, form):
        response = super().form_valid(form)
        messages.success(
            self.request,
            f"Account “{self.object.username}” was created.",
        )
        return response

    def get_success_url(self):
        return reverse("accounts:user_detail", args=[self.object.pk])


class UserUpdateView(AccountPermissionMixin, UpdateView):
    permission_required = "accounts.change_user"
    model = User
    form_class = UserUpdateForm
    template_name = "accounts/user_form.html"
    extra_context = {"form_mode": "edit"}

    def get_object(self, queryset=None):
        obj = super().get_object(queryset)
        self.was_active = obj.is_active
        return obj

    def get_form_kwargs(self):
        kwargs = super().get_form_kwargs()
        kwargs["request_user"] = self.request.user
        return kwargs

    def form_valid(self, form):
        response = super().form_valid(form)
        if self.was_active and not self.object.is_active:
            policies.deactivate_memberships_for_user(self.object)
            messages.warning(
                self.request,
                "The account was deactivated and its active department "
                "memberships were deactivated. Membership history is kept.",
            )
        messages.success(
            self.request,
            f"Account “{self.object.username}” was updated.",
        )
        return response

    def get_success_url(self):
        return reverse("accounts:user_detail", args=[self.object.pk])


class UserDetailView(AccountPermissionMixin, DetailView):
    permission_required = "accounts.view_user"
    model = User
    template_name = "accounts/user_detail.html"
    context_object_name = "account"

    def get_queryset(self):
        return User.objects.prefetch_related("groups")

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        account = self.object
        memberships = list(
            account.department_memberships.select_related("department").order_by(
                "-is_active", "-is_primary", "department__name"
            )
        )

        context.update(
            {
                "active_memberships": [
                    membership
                    for membership in memberships
                    if membership.is_active
                ],
                "membership_history": [
                    membership
                    for membership in memberships
                    if not membership.is_active
                ],
                "can_change": self.request.user.has_perm(
                    "accounts.change_user"
                ),
                "is_self": account.pk == self.request.user.pk,
                "is_last_superuser": policies.is_last_active_superuser(account),
            }
        )
        return context


class RoleListView(AccountPermissionMixin, ListView):
    """Read-only overview of Django groups and the permissions they grant.

    Roles are ordinary Django groups; permission editing remains in the Django
    admin so there is no parallel role framework.
    """

    permission_required = "auth.view_group"
    template_name = "accounts/role_list.html"
    context_object_name = "roles"

    def get_queryset(self):
        return (
            Group.objects.annotate(member_count=Count("user", distinct=True))
            .prefetch_related("permissions__content_type")
            .order_by("name")
        )

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)

        rows = []
        for group in self.object_list:
            grouped: dict[str, list[str]] = {}
            for permission in group.permissions.all():
                grouped.setdefault(permission.content_type.app_label, []).append(
                    permission.codename
                )
            rows.append(
                {
                    "group": group,
                    "member_count": group.member_count,
                    "is_protected": (
                        group.name == policies.SYSTEM_ADMINISTRATOR_GROUP
                    ),
                    "permissions": [
                        {"app_label": app_label, "codenames": sorted(codenames)}
                        for app_label, codenames in sorted(grouped.items())
                    ],
                }
            )

        context["role_rows"] = rows
        context["can_open_admin"] = (
            self.request.user.is_staff
            and self.request.user.has_perm("auth.change_group")
        )
        context["protected_role_name"] = policies.SYSTEM_ADMINISTRATOR_GROUP
        return context


@login_required
@permission_required("accounts.change_user", raise_exception=True)
@require_POST
def user_toggle_active(request, pk):
    """Activate or deactivate an account (POST only)."""
    account = get_object_or_404(User, pk=pk)

    if account.pk == request.user.pk:
        messages.error(request, "You cannot deactivate your own account.")
        return redirect(reverse("accounts:user_detail", args=[account.pk]))

    if account.is_active:
        if policies.is_last_active_superuser(account):
            messages.error(
                request,
                "The last active superuser cannot be deactivated.",
            )
            return redirect(reverse("accounts:user_detail", args=[account.pk]))

        with transaction.atomic():
            account.is_active = False
            account.save(update_fields=["is_active"])
            policies.deactivate_memberships_for_user(account)
        messages.success(
            request,
            f"Account “{account.username}” was deactivated. Its active "
            "department memberships were deactivated and kept in the history.",
        )
    else:
        account.is_active = True
        account.save(update_fields=["is_active"])
        messages.success(
            request,
            f"Account “{account.username}” was activated.",
        )

    return redirect(reverse("accounts:user_detail", args=[account.pk]))
