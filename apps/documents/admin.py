from django.contrib import admin

from .models import (
    Document,
    DocumentCategory,
    DocumentRevision,
    DocumentRelease,
)


@admin.register(DocumentCategory)
class DocumentCategoryAdmin(admin.ModelAdmin):
    list_display = ("name", "created_at")
    search_fields = ("name", "description")
    ordering = ("name",)


class DocumentRevisionInline(admin.TabularInline):
    model = DocumentRevision
    extra = 0
    can_delete = False
    fields = (
        "sequence",
        "revision_label",
        "file",
        "original_filename",
        "file_size",
        "checksum",
        "change_summary",
        "uploaded_by",
        "uploaded_at",
    )
    readonly_fields = (
        "sequence",
        "revision_label",
        "file",
        "original_filename",
        "file_size",
        "checksum",
        "change_summary",
        "uploaded_by",
        "uploaded_at",
    )

    def has_add_permission(self, request, obj=None):
        return False


@admin.register(Document)
class DocumentAdmin(admin.ModelAdmin):
    list_display = (
        "document_number",
        "title",
        "category",
        "department",
        "owner",
        "is_active",
        "updated_at",
    )
    list_filter = ("is_active", "category", "department")
    search_fields = ("document_number", "title", "description")
    autocomplete_fields = ("department", "owner", "created_by")
    # The effective-revision pointer is deliberately read-only: it may only be
    # changed through services.release_revision, which enforces authorization,
    # separation of duties, workflow completion and sequence checks and writes
    # the immutable DocumentRelease history row in the same transaction.
    # (Crafted POSTs are ignored as well: fields absent from the admin form
    # never reach save_model.)
    readonly_fields = (
        "created_by",
        "created_at",
        "updated_at",
        "current_effective_revision",
    )
    inlines = (DocumentRevisionInline,)
    ordering = ("document_number",)

    def save_model(self, request, obj, form, change):
        if not obj.pk:
            obj.created_by = request.user
        super().save_model(request, obj, form, change)


@admin.register(DocumentRevision)
class DocumentRevisionAdmin(admin.ModelAdmin):
    list_display = (
        "document",
        "sequence",
        "revision_label",
        "uploaded_by",
        "uploaded_at",
    )
    list_filter = ("uploaded_at",)
    search_fields = ("document__document_number", "revision_label")
    readonly_fields = (
        "document",
        "sequence",
        "revision_label",
        "file",
        "original_filename",
        "file_size",
        "checksum",
        "change_summary",
        "uploaded_by",
        "uploaded_at",
    )

    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False

    def has_delete_permission(self, request, obj=None):
        return False


@admin.register(DocumentRelease)
class DocumentReleaseAdmin(admin.ModelAdmin):
    """Read-only admin for release history; ordinary users may not add,
    edit, or delete release records."""
    list_display = (
        "id",
        "document",
        "revision",
        "released_by",
        "released_at",
        "reason",
    )
    search_fields = ("document__document_number", "revision__revision_label")
    readonly_fields = (
        "id",
        "released_at",
        "revision",
        "released_by",
        "reason",
        "previous_effective_revision",
    )

    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False

    def has_delete_permission(self, request, obj=None):
        return False
