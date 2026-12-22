"""Authentication and account-administration forms."""

from __future__ import annotations

from django import forms
from django.contrib.auth.forms import AuthenticationForm, UserCreationForm
from django.contrib.auth.models import Group
from django.core.exceptions import ValidationError

from . import policies
from .models import User


class DMSAuthenticationForm(AuthenticationForm):
    """Login form styled for the PharmaDMS sign-in page.

    Validation and error messages are inherited unchanged from Django so the
    behaviour stays predictable and does not leak whether a username exists.
    """

    def __init__(self, request=None, *args, **kwargs):
        super().__init__(request=request, *args, **kwargs)

        self.fields["username"].widget.attrs.update(
            {
                "class": "form-control form-control-lg",
                "placeholder": "Username",
                "autocomplete": "username",
                "autocapitalize": "none",
                "spellcheck": "false",
                "autofocus": True,
            }
        )
        self.fields["password"].widget.attrs.update(
            {
                "class": "form-control form-control-lg",
                "placeholder": "Password",
                "autocomplete": "current-password",
            }
        )


class BootstrapFormMixin:
    """Apply the project's Bootstrap classes to every widget."""

    def apply_bootstrap_classes(self):
        for field in self.fields.values():
            widget = field.widget
            if isinstance(widget, forms.CheckboxInput):
                widget.attrs.setdefault("class", "form-check-input")
            elif isinstance(widget, (forms.Select, forms.SelectMultiple)):
                widget.attrs.setdefault("class", "form-select")
            elif isinstance(widget, forms.Textarea):
                widget.attrs.setdefault("class", "form-control")
                widget.attrs.setdefault("rows", 3)
            else:
                widget.attrs.setdefault("class", "form-control")


class RoleAssignmentMixin:
    """Apply the protected-role rules to role assignment forms.

    The check is deliberately server-side: a crafted POST that submits the
    protected group ID is rejected even though the option is visible in the
    shared role selector.
    """

    request_user = None

    def clean_groups(self):
        groups = self.cleaned_data.get("groups")
        if groups is None:
            return groups

        protected = Group.objects.filter(
            name=policies.SYSTEM_ADMINISTRATOR_GROUP
        ).first()
        if protected is None:
            return groups

        submitted = groups.filter(pk=protected.pk).exists()
        previously_assigned = bool(
            self.instance.pk
            and User.objects.filter(
                pk=self.instance.pk, groups=protected
            ).exists()
        )

        if policies.can_manage_system_administrator(self.request_user):
            return groups

        if submitted and not previously_assigned:
            raise ValidationError(
                policies.system_administrator_denial("assign")
            )
        if previously_assigned and not submitted:
            raise ValidationError(
                policies.system_administrator_denial("remove")
            )
        return groups


class UserCreateForm(
    BootstrapFormMixin, RoleAssignmentMixin, UserCreationForm
):
    """Create an employee account.

    The password is set through Django's ``UserCreationForm``, which hashes it
    with the configured password hashers and runs the password validators.
    """

    class Meta(UserCreationForm.Meta):
        model = User
        fields = (
            "username",
            "first_name",
            "last_name",
            "email",
            "employee_id",
            "job_title",
            "is_active",
            "groups",
        )
        widgets = {
            "groups": forms.SelectMultiple(attrs={"size": 8}),
        }

    def __init__(self, *args, request_user=None, **kwargs):
        self.request_user = request_user
        super().__init__(*args, **kwargs)
        self.fields["groups"].queryset = Group.objects.order_by("name")
        self.fields["groups"].required = False
        self.fields["groups"].help_text = (
            "Roles grant permissions. Only a Django superuser can assign or "
            "remove the System Administrator role. Workflow assignments are "
            "managed separately per document."
        )
        self.fields["is_active"].initial = True
        self.apply_bootstrap_classes()


class UserUpdateForm(BootstrapFormMixin, RoleAssignmentMixin, forms.ModelForm):
    """Edit employee details, account status and role groups.

    Password fields are intentionally absent: administrators must never view
    or set password hashes directly.
    """

    class Meta:
        model = User
        fields = (
            "first_name",
            "last_name",
            "email",
            "employee_id",
            "job_title",
            "is_active",
            "groups",
        )
        widgets = {
            "groups": forms.SelectMultiple(attrs={"size": 8}),
        }

    def __init__(self, *args, request_user=None, **kwargs):
        self.request_user = request_user
        super().__init__(*args, **kwargs)
        self.fields["groups"].queryset = Group.objects.order_by("name")
        self.fields["groups"].required = False
        self.fields["groups"].help_text = (
            "Roles grant permissions. Only a Django superuser can assign or "
            "remove the System Administrator role. Workflow assignments are "
            "managed separately per document."
        )
        self.apply_bootstrap_classes()

    def clean(self):
        cleaned = super().clean()
        groups = cleaned.get("groups", Group.objects.none())
        is_active = cleaned.get("is_active", True)

        if self.instance.pk and self.instance == self.request_user:
            if not is_active:
                raise ValidationError(
                    "You cannot deactivate your own account."
                )
            if policies.user_has_account_admin_permission(
                self.instance
            ) and not policies.would_retain_account_admin_permission(
                self.instance, groups
            ):
                raise ValidationError(
                    "You cannot remove your own administrative access. Ask "
                    "another administrator to change your roles."
                )

        if (
            self.instance.pk
            and self.instance.is_superuser
            and not is_active
            and policies.is_last_active_superuser(self.instance)
        ):
            raise ValidationError(
                "The last active superuser cannot be deactivated."
            )

        return cleaned
