from django.contrib import admin
from django.contrib.auth.admin import UserAdmin as DjangoUserAdmin
from django.utils.translation import gettext_lazy as _

from .models import User


@admin.register(User)
class UserAdmin(DjangoUserAdmin):
    """Admin configuration for the custom user model."""

    list_display = (
        "username",
        "employee_id",
        "first_name",
        "last_name",
        "job_title",
        "email",
        "is_active",
        "is_staff",
    )
    list_filter = ("is_active", "is_staff", "is_superuser", "groups")
    search_fields = (
        "username",
        "employee_id",
        "first_name",
        "last_name",
        "email",
    )
    ordering = ("username",)

    fieldsets = DjangoUserAdmin.fieldsets + (
        (
            _("Employee details"),
            {"fields": ("employee_id", "job_title")},
        ),
    )
    add_fieldsets = DjangoUserAdmin.add_fieldsets + (
        (
            _("Employee details"),
            {"fields": ("employee_id", "job_title")},
        ),
    )
