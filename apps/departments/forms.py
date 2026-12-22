"""Forms for department and membership management."""

from __future__ import annotations

from django import forms
from django.contrib.auth import get_user_model

from .models import Department, DepartmentMembership, set_primary_department


class DepartmentForm(forms.ModelForm):
    """Create or edit a department."""

    class Meta:
        model = Department
        fields = ["name", "code", "description", "is_active"]
        widgets = {
            "name": forms.TextInput(
                attrs={"class": "form-control", "placeholder": "Quality Assurance"}
            ),
            "code": forms.TextInput(
                attrs={
                    "class": "form-control text-uppercase",
                    "placeholder": "QA",
                    "maxlength": 20,
                }
            ),
            "description": forms.Textarea(
                attrs={
                    "class": "form-control",
                    "rows": 3,
                    "placeholder": "What this department is responsible for",
                }
            ),
            "is_active": forms.CheckboxInput(attrs={"class": "form-check-input"}),
        }

    def clean_name(self):
        name = (self.cleaned_data.get("name") or "").strip()
        if not name:
            raise forms.ValidationError("Enter a department name.")
        return name

    def clean_code(self):
        code = (self.cleaned_data.get("code") or "").strip().upper()
        if not code:
            raise forms.ValidationError("Enter a department code.")

        duplicate = Department.objects.filter(code__iexact=code)
        if self.instance.pk:
            duplicate = duplicate.exclude(pk=self.instance.pk)
        if duplicate.exists():
            raise forms.ValidationError(
                "A department with this code already exists."
            )
        return code


class MembershipCreateForm(forms.ModelForm):
    """Add an employee to a department.

    Only active users and active departments are offered. The membership is
    always created active; leaving a department is a separate deactivation
    action so history is preserved.
    """

    class Meta:
        model = DepartmentMembership
        fields = ["user", "is_primary"]
        widgets = {
            "user": forms.Select(attrs={"class": "form-select"}),
            "is_primary": forms.CheckboxInput(attrs={"class": "form-check-input"}),
        }
        labels = {"is_primary": "Set as primary department"}

    def __init__(self, *args, department: Department, **kwargs):
        self.department = department
        super().__init__(*args, **kwargs)

        existing_user_ids = DepartmentMembership.objects.filter(
            department=department
        ).values_list("user_id", flat=True)
        self.fields["user"].queryset = (
            get_user_model()
            .objects.filter(is_active=True)
            .exclude(pk__in=existing_user_ids)
            .order_by("first_name", "last_name", "username")
        )
        self.fields["user"].empty_label = "Select an employee"

    def clean(self):
        cleaned = super().clean()
        user = cleaned.get("user")

        if not self.department.is_active:
            raise forms.ValidationError(
                "Employees cannot be added to an inactive department."
            )

        if user is not None:
            if not user.is_active:
                raise forms.ValidationError(
                    "Inactive users cannot be added to a department."
                )
            if DepartmentMembership.objects.filter(
                department=self.department, user=user
            ).exists():
                raise forms.ValidationError(
                    "This employee already has a membership record for this "
                    "department. Reactivate the existing record instead."
                )

        return cleaned

    def save(self, commit: bool = True):
        membership = super().save(commit=False)
        membership.department = self.department
        membership.is_active = True
        # Save as non-primary first: promoting afterwards demotes any existing
        # primary membership inside a transaction without tripping the
        # partial unique constraint.
        wants_primary = bool(self.cleaned_data.get("is_primary"))
        membership.is_primary = False

        if commit:
            membership.save()
            if wants_primary:
                set_primary_department(membership)
        return membership
