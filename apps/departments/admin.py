from django.contrib import admin

from .models import Department, DepartmentMembership


@admin.register(Department)
class DepartmentAdmin(admin.ModelAdmin):
    list_display = ("name", "code", "is_active", "created_at", "updated_at")
    list_filter = ("is_active",)
    search_fields = ("name", "code", "description")
    ordering = ("name",)
    readonly_fields = ("created_at", "updated_at")


@admin.register(DepartmentMembership)
class DepartmentMembershipAdmin(admin.ModelAdmin):
    list_display = ("user", "department", "is_primary", "is_active", "joined_at")
    list_filter = ("is_active", "is_primary", "department")
    search_fields = ("user__username", "user__employee_id", "department__name")
    autocomplete_fields = ("user", "department")
    readonly_fields = ("joined_at",)
