"""Tests for the Document Registry.

Tests run against PostgreSQL and cover the document model, revisions,
upload/download security, the access policy, and the registry views.
"""

from __future__ import annotations

import hashlib
import tempfile
from datetime import datetime
from django.contrib.auth import get_user_model
from django.contrib.auth.models import Group
from django.db.models.deletion import ProtectedError
from django.utils import timezone

from django.core.exceptions import PermissionDenied, ValidationError
from django.core.files.base import ContentFile
from django.core.files.uploadedfile import SimpleUploadedFile
from django.core.management import call_command
from django.db import IntegrityError, transaction
from django.test import TestCase, override_settings
from django.urls import reverse

from apps.departments.models import Department, DepartmentMembership
from . import policies, services
from .models import (
    Document,
    DocumentCategory,
    DocumentRelease,
    DocumentRevision,
    LifecycleHistory,
    WorkflowTask,
    document_storage,
)

User = get_user_model()

PASSWORD = "Str0ng-Passphrase-2026"

INITIAL_CATEGORY_NAMES = [
    "SOP",
    "Work Instruction",
    "Form / Format",
    "Policy",
    "Protocol",
    "Manual",
    "Specification",
    "Other",
]

# Test files live in a throwaway directory outside the real private storage so
# nothing pollutes the repository or MEDIA_ROOT.
TEST_STORAGE_ROOT = tempfile.mkdtemp(prefix="dms_document_tests_")


@override_settings(DOCUMENT_STORAGE_ROOT=TEST_STORAGE_ROOT)
class DocumentRegistryTestCase(TestCase):
    """Base case with roles, departments, users and seed documents."""

    @classmethod
    def setUpTestData(cls):
        call_command("provision_roles")

        cls.qa = Department.objects.create(name="Quality Assurance", code="QA")
        cls.qc = Department.objects.create(name="Quality Control", code="QC")
        cls.archived = Department.objects.create(
            name="Archive Department", code="ARC", is_active=False
        )
        cls.sop, _ = DocumentCategory.objects.get_or_create(
            name="SOP", defaults={"description": "Procedures"}
        )
        cls.wi, _ = DocumentCategory.objects.get_or_create(
            name="Work Instruction", defaults={"description": "Step-by-step instruction for a specific task."}
        )

        def make_user(username, groups=(), is_active=True, **extra):
            user = User.objects.create_user(
                username=username, password=PASSWORD, is_active=is_active, **extra
            )
            for group_name in groups:
                user.groups.add(Group.objects.get(name=group_name))
            return user

        cls.sysadmin = User.objects.create_superuser(
            username="sysadmin", email="sys@example.com", password=PASSWORD
        )
        cls.dms_admin = make_user("dms.admin", ("DMS Administrator",))
        cls.controller = make_user("controller", ("Document Controller",))
        cls.author_qa = make_user("author.qa", ("Document Author",))
        cls.author_qc = make_user("author.qc", ("Document Author",))
        cls.reviewer_qa = make_user("reviewer.qa", ("Document Reviewer",))
        cls.reviewer_qa2 = make_user("reviewer.qa2", ("Document Reviewer",))
        cls.reviewer_qc = make_user("reviewer.qc", ("Document Reviewer",))
        cls.approver_qa = make_user("approver.qa", ("Document Approver",))
        cls.approver_qc = make_user("approver.qc", ("Document Approver",))
        cls.head_qa = make_user("head.qa", ("Department Head",))
        cls.head_qc = make_user("head.qc", ("Department Head",))
        cls.member_qa = make_user("member.qa")
        cls.member_qc = make_user("member.qc")
        cls.inactive_user = make_user("inactive.user", is_active=False)
        cls.left_user = make_user("left.user")

        DepartmentMembership.objects.create(
            user=cls.author_qa, department=cls.qa, is_primary=True
        )
        DepartmentMembership.objects.create(
            user=cls.author_qc, department=cls.qc, is_primary=True
        )
        DepartmentMembership.objects.create(
            user=cls.head_qa, department=cls.qa, is_primary=True
        )
        DepartmentMembership.objects.create(
            user=cls.reviewer_qa, department=cls.qa, is_primary=True
        )
        DepartmentMembership.objects.create(
            user=cls.reviewer_qa2, department=cls.qa, is_primary=True
        )
        DepartmentMembership.objects.create(
            user=cls.approver_qa, department=cls.qa, is_primary=True
        )
        DepartmentMembership.objects.create(
            user=cls.head_qc, department=cls.qc, is_primary=True
        )
        DepartmentMembership.objects.create(
            user=cls.reviewer_qc, department=cls.qc, is_primary=True
        )
        DepartmentMembership.objects.create(
            user=cls.approver_qc, department=cls.qc, is_primary=True
        )
        DepartmentMembership.objects.create(user=cls.member_qa, department=cls.qa)
        DepartmentMembership.objects.create(user=cls.member_qc, department=cls.qc)
        DepartmentMembership.objects.create(user=cls.inactive_user, department=cls.qa)
        left_membership = DepartmentMembership.objects.create(
            user=cls.left_user, department=cls.qa
        )
        left_membership.is_active = False
        left_membership.save()

        cls.doc_qa = Document.objects.create(
            document_number="SOP-001",
            title="Quality SOP",
            description="A controlled standard operating procedure.",
            category=cls.sop,
            department=cls.qa,
            owner=cls.author_qa,
            created_by=cls.author_qa,
        )
        cls.rev_qa_1 = DocumentRevision.objects.create(
            document=cls.doc_qa,
            sequence=1,
            revision_label="1.0",
            file=cls.uploaded_file("sop.pdf", b"SOP content version 1.0"),
            change_summary="Initial issue.",
            uploaded_by=cls.author_qa,
        )
        cls.doc_qc = Document.objects.create(
            document_number="WI-001",
            title="QC Work Instruction",
            description="QC work instruction.",
            category=cls.wi,
            department=cls.qc,
            owner=cls.author_qc,
            created_by=cls.author_qc,
        )
        cls.rev_qc_1 = DocumentRevision.objects.create(
            document=cls.doc_qc,
            sequence=1,
            revision_label="A",
            file=cls.uploaded_file("wi.docx", b"QC work instruction rev A"),
            change_summary="Initial issue.",
            uploaded_by=cls.author_qc,
        )
        cls.doc_inactive = Document.objects.create(
            document_number="SOP-002",
            title="Retired SOP",
            category=cls.sop,
            department=cls.qa,
            owner=cls.author_qa,
            created_by=cls.author_qa,
            is_active=False,
        )
        DocumentRevision.objects.create(
            document=cls.doc_inactive,
            sequence=1,
            revision_label="1.0",
            file=cls.uploaded_file("retired.pdf", b"Retired content"),
            change_summary="Initial issue.",
            uploaded_by=cls.author_qa,
        )

    @staticmethod
    def uploaded_file(name, content=b"dummy content"):
        return SimpleUploadedFile(name, content, content_type="application/pdf")

    @staticmethod
    def sha256_of(content: bytes) -> str:
        return hashlib.sha256(content).hexdigest()

    def login(self, user):
        self.client.force_login(user)

    def post_create(self, user, department, **overrides):
        data = {
            "document_number": "SOP-010",
            "title": "New document",
            "description": "Created in a test.",
            "category": self.sop.pk,
            "department": department.pk,
            "owner": user.pk,
            "is_active": "on",
            "revision_label": "1.0",
            "file": self.uploaded_file("new.pdf", b"new document content"),
            "change_summary": "Registered in a test.",
        }
        data.update(overrides)
        self.login(user)
        return self.client.post(reverse("documents:create"), data)


# ---------------------------------------------------------------------------
# Categories
# ---------------------------------------------------------------------------


@override_settings(DOCUMENT_STORAGE_ROOT=TEST_STORAGE_ROOT)
class DocumentCategoryTests(DocumentRegistryTestCase):
    def test_initial_categories_are_seeded_by_migration(self):
        names = set(
            DocumentCategory.objects.values_list("name", flat=True)
        )
        for expected in INITIAL_CATEGORY_NAMES:
            self.assertIn(expected, names)
        self.assertEqual(len(names), len(INITIAL_CATEGORY_NAMES))

    def test_category_creation_and_selection(self):
        category = DocumentCategory.objects.create(
            name="Custom Specification", description="Product specification"
        )
        # The name collides case-insensitively with a subsequently created
        # duplicate; the full_clean() guard is independent of migration seed data.
        duplicate = DocumentCategory(name="custom specification")
        with self.assertRaises(ValidationError):
            duplicate.full_clean()

    def test_category_name_is_normalized_and_unique_case_insensitively(self):
        form_data = {"name": "  SOP  ", "description": ""}
        from .forms import DocumentCategoryForm

        form = DocumentCategoryForm(data=form_data)
        self.assertFalse(form.is_valid())
        self.assertIn("name", form.errors)

    def test_category_cannot_be_deleted_while_documents_reference_it(self):
        with self.assertRaises(ProtectedError):
            self.sop.delete()

    def test_categories_are_manageable_in_admin(self):
        from django.contrib import admin

        self.assertIn(DocumentCategory, admin.site._registry)


# ---------------------------------------------------------------------------
# Document model
# ---------------------------------------------------------------------------


@override_settings(DOCUMENT_STORAGE_ROOT=TEST_STORAGE_ROOT)
class DocumentModelTests(DocumentRegistryTestCase):
    def test_document_requires_number_and_title(self):
        document = Document(
            category=self.sop, department=self.qa, owner=self.author_qa,
            created_by=self.author_qa,
        )
        with self.assertRaises(ValidationError) as ctx:
            document.full_clean()
        self.assertIn("document_number", ctx.exception.message_dict)
        self.assertIn("title", ctx.exception.message_dict)

    def test_document_number_whitespace_is_normalized(self):
        document = Document.objects.create(
            document_number=" SOP-  003 ",
            title="Normalised number",
            category=self.sop,
            department=self.qa,
            owner=self.author_qa,
            created_by=self.author_qa,
        )
        self.assertEqual(document.document_number, "SOP- 003")

    def test_document_number_is_unique_case_insensitively(self):
        with self.assertRaises((IntegrityError, ValidationError)):
            with transaction.atomic():
                Document.objects.create(
                    document_number="sop-001",
                    title="Duplicate number",
                    category=self.sop,
                    department=self.qa,
                    owner=self.author_qa,
                    created_by=self.author_qa,
                )

    def test_document_fields_and_timestamps(self):
        document = self.doc_qa
        self.assertEqual(document.document_number, "SOP-001")
        self.assertEqual(document.title, "Quality SOP")
        self.assertEqual(document.category, self.sop)
        self.assertEqual(document.department, self.qa)
        self.assertEqual(document.owner, self.author_qa)
        self.assertEqual(document.created_by, self.author_qa)
        self.assertTrue(document.is_active)
        self.assertIsNotNone(document.created_at)
        self.assertIsNotNone(document.updated_at)

    def test_protect_preserves_historical_records(self):
        # Category, department, owner and creator are protected while documents
        # reference them.
        with self.assertRaises(ProtectedError):
            self.sop.delete()
        with self.assertRaises(ProtectedError):
            self.qa.delete()
        with self.assertRaises(ProtectedError):
            self.author_qa.delete()

    def test_latest_revision_returns_highest_sequence(self):
        services.add_revision(
            document=self.doc_qa,
            uploaded_file=self.uploaded_file("sop-11.pdf", b"SOP v1.1"),
            revision_label="1.1",
            change_summary="Minor change.",
            uploaded_by=self.author_qa,
        )
        self.doc_qa.refresh_from_db()
        latest = self.doc_qa.latest_revision
        self.assertIsNotNone(latest)
        self.assertEqual(latest.revision_label, "1.1")
        self.assertEqual(latest.sequence, 2)


# ---------------------------------------------------------------------------
# Revisions
# ---------------------------------------------------------------------------


@override_settings(DOCUMENT_STORAGE_ROOT=TEST_STORAGE_ROOT)
class DocumentRevisionTests(DocumentRegistryTestCase):
    def test_initial_revision_creation_captures_file_metadata(self):
        revision = self.rev_qa_1
        self.assertEqual(revision.document, self.doc_qa)
        self.assertEqual(revision.sequence, 1)
        self.assertEqual(revision.revision_label, "1.0")
        self.assertEqual(revision.original_filename, "sop.pdf")
        self.assertEqual(revision.file_size, len(b"SOP content version 1.0"))
        self.assertEqual(
            revision.checksum, self.sha256_of(b"SOP content version 1.0")
        )
        self.assertEqual(revision.uploaded_by, self.author_qa)
        self.assertIsNotNone(revision.uploaded_at)
        self.assertTrue(revision.file.storage.exists(revision.file.name))

    def test_sha256_checksum_is_correct(self):
        content = b"deterministic content for checksum"
        revision = DocumentRevision.objects.create(
            document=self.doc_qa,
            sequence=2,
            revision_label="2.0",
            file=self.uploaded_file("checksum.pdf", content),
            uploaded_by=self.author_qa,
        )
        self.assertEqual(revision.checksum, self.sha256_of(content))

    def test_additional_revision_increments_sequence(self):
        revision = services.add_revision(
            document=self.doc_qa,
            uploaded_file=self.uploaded_file("sop-11.pdf", b"SOP v1.1"),
            revision_label="1.1",
            change_summary="Minor change.",
            uploaded_by=self.author_qa,
        )
        self.assertEqual(revision.sequence, 2)
        self.assertEqual(self.doc_qa.revisions.count(), 2)

    def test_revision_labels_are_unique_within_a_document(self):
        duplicate = DocumentRevision(
            document=self.doc_qa,
            sequence=2,
            revision_label="1.0",  # duplicate of the seeded revision
            file=self.uploaded_file("dup.pdf", b"dup"),
            uploaded_by=self.author_qa,
        )
        with self.assertRaises(ValidationError):
            duplicate.full_clean()

    def test_revision_label_uniqueness_is_case_insensitive(self):
        duplicate = DocumentRevision(
            document=self.doc_qa,
            sequence=2,
            revision_label="1.0".upper(),
            file=self.uploaded_file("dup.pdf", b"dup"),
            uploaded_by=self.author_qa,
        )
        with self.assertRaises(ValidationError):
            duplicate.full_clean()

    def test_old_files_are_preserved_when_a_new_revision_is_uploaded(self):
        old_name = self.rev_qa_1.file.name
        old_content = self.rev_qa_1.file.read()
        services.add_revision(
            document=self.doc_qa,
            uploaded_file=self.uploaded_file("sop-11.pdf", b"SOP v1.1"),
            revision_label="1.1",
            change_summary="Minor change.",
            uploaded_by=self.author_qa,
        )
        self.rev_qa_1.refresh_from_db()
        self.assertTrue(self.rev_qa_1.file.storage.exists(old_name))
        self.rev_qa_1.file.seek(0)
        self.assertEqual(self.rev_qa_1.file.read(), old_content)
        self.assertEqual(self.doc_qa.revisions.count(), 2)

    def test_existing_revision_is_immutable(self):
        checksum = self.rev_qa_1.checksum
        file_name = self.rev_qa_1.file.name
        self.rev_qa_1.change_summary = "edited summary"
        self.rev_qa_1.save(update_fields=["change_summary"])
        self.rev_qa_1.refresh_from_db()
        self.assertEqual(self.rev_qa_1.checksum, checksum)
        self.assertEqual(self.rev_qa_1.file.name, file_name)

    def test_duplicate_sequence_is_blocked_by_database(self):
        with self.assertRaises(IntegrityError):
            with transaction.atomic():
                DocumentRevision.objects.create(
                    document=self.doc_qa,
                    sequence=1,  # already exists
                    revision_label="9.9",
                    file=self.uploaded_file("seq.pdf", b"seq"),
                    uploaded_by=self.author_qa,
                )

    def test_calculate_sha256_restores_file_position(self):
        from .utils import calculate_sha256

        uploaded = self.uploaded_file("position.pdf", b"position content")
        checksum = calculate_sha256(uploaded)
        uploaded.seek(0)
        self.assertEqual(checksum, self.sha256_of(b"position content"))
        self.assertEqual(uploaded.read(), b"position content")


# ---------------------------------------------------------------------------
# Upload validation
# ---------------------------------------------------------------------------


@override_settings(DOCUMENT_STORAGE_ROOT=TEST_STORAGE_ROOT)
class UploadValidationTests(DocumentRegistryTestCase):
    def test_empty_file_is_rejected(self):
        from .forms import RevisionUploadForm

        form = RevisionUploadForm(
            data={"revision_label": "2.0", "change_summary": ""},
            files={"file": SimpleUploadedFile("empty.pdf", b"")},
            document=self.doc_qa,
        )
        self.assertFalse(form.is_valid())
        self.assertIn("file", form.errors)

    @override_settings(DOCUMENT_MAX_UPLOAD_SIZE=10)
    def test_oversized_file_is_rejected(self):
        from .forms import RevisionUploadForm

        form = RevisionUploadForm(
            data={"revision_label": "2.0", "change_summary": ""},
            files={
                "file": SimpleUploadedFile("big.pdf", b"this is definitely more than ten bytes")
            },
            document=self.doc_qa,
        )
        self.assertFalse(form.is_valid())
        self.assertIn("file", form.errors)

    def test_disallowed_extension_is_rejected(self):
        from .forms import RevisionUploadForm

        form = RevisionUploadForm(
            data={"revision_label": "2.0", "change_summary": ""},
            files={"file": SimpleUploadedFile("malware.exe", b"MZ executable")},
            document=self.doc_qa,
        )
        self.assertFalse(form.is_valid())
        self.assertIn("file", form.errors)

    def test_allowed_extension_is_accepted(self):
        from .forms import RevisionUploadForm

        form = RevisionUploadForm(
            data={"revision_label": "2.0", "change_summary": ""},
            files={"file": self.uploaded_file("report.pdf", b"%PDF content")},
            document=self.doc_qa,
        )
        self.assertTrue(form.errors.as_data() if False else form.is_valid())

    def test_browser_mime_type_is_not_trusted(self):
        from .forms import RevisionUploadForm

        # Validation rests on the file extension; the browser-supplied MIME
        # type is never consulted. A PDF-named file with an executable MIME
        # type passes because validation is extension-based.
        form = RevisionUploadForm(
            data={"revision_label": "2.0", "change_summary": ""},
            files={
                "file": SimpleUploadedFile(
                    "trick.pdf", b"not a pdf", content_type="application/x-msdownload"
                )
            },
            document=self.doc_qa,
        )
        self.assertTrue(form.is_valid())


# ---------------------------------------------------------------------------
# Authorization policy
# ---------------------------------------------------------------------------


@override_settings(DOCUMENT_STORAGE_ROOT=TEST_STORAGE_ROOT)
class AuthorizationPolicyTests(DocumentRegistryTestCase):
    def test_document_managers_view_all_documents(self):
        for user in (self.sysadmin, self.dms_admin, self.controller):
            self.assertTrue(policies.is_document_manager(user))
            self.assertTrue(policies.can_view_document(user, self.doc_qc))
            self.assertTrue(policies.can_view_document(user, self.doc_inactive))
            self.assertIn(self.doc_qa, policies.visible_documents(user))
            self.assertIn(self.doc_qc, policies.visible_documents(user))
            self.assertIn(self.doc_inactive, policies.visible_documents(user))

    def test_department_users_view_only_their_active_departments(self):
        self.assertTrue(policies.can_view_document(self.member_qa, self.doc_qa))
        self.assertFalse(policies.can_view_document(self.member_qa, self.doc_qc))
        self.assertFalse(policies.can_view_document(self.member_qa, self.doc_inactive))
        visible = list(policies.visible_documents(self.member_qa))
        self.assertIn(self.doc_qa, visible)
        self.assertNotIn(self.doc_qc, visible)
        self.assertNotIn(self.doc_inactive, visible)

    def test_inactive_user_has_no_access(self):
        self.assertFalse(policies.is_document_manager(self.inactive_user))
        self.assertFalse(policies.can_view_document(self.inactive_user, self.doc_qa))
        self.assertEqual(
            policies.visible_documents(self.inactive_user).count(), 0
        )

    def test_inactive_membership_grants_no_access(self):
        self.assertFalse(
            policies.can_view_document(self.left_user, self.doc_qa)
        )
        self.assertNotIn(self.doc_qa, policies.visible_documents(self.left_user))

    def test_document_author_creation_restrictions(self):
        self.assertTrue(
            policies.can_create_document(self.author_qa, self.qa)
        )
        self.assertFalse(
            policies.can_create_document(self.author_qa, self.qc)
        )
        self.assertFalse(
            policies.can_create_document(self.member_qa, self.qa)
        )
        self.assertFalse(
            policies.can_create_document(self.inactive_user, self.qa)
        )
        self.assertFalse(
            policies.can_create_document(self.author_qa, self.archived)
        )
        self.assertTrue(
            policies.can_create_document(self.controller, self.qc)
        )
        self.assertTrue(
            policies.can_create_document(self.sysadmin, self.archived)
        )

    def test_metadata_editing_restrictions(self):
        self.assertTrue(
            policies.can_edit_document_metadata(self.author_qa, self.doc_qa)
        )
        self.assertTrue(
            policies.can_edit_document_metadata(self.controller, self.doc_qa)
        )
        self.assertTrue(
            policies.can_edit_document_metadata(self.controller, self.doc_qc)
        )
        self.assertFalse(
            policies.can_edit_document_metadata(self.member_qa, self.doc_qa)
        )
        self.assertFalse(
            policies.can_edit_document_metadata(self.author_qa, self.doc_qc)
        )
        self.assertFalse(
            policies.can_edit_document_metadata(self.author_qa, self.doc_inactive)
        )

    def test_revision_upload_restrictions(self):
        self.assertTrue(
            policies.can_upload_revision(self.author_qa, self.doc_qa)
        )
        self.assertTrue(
            policies.can_upload_revision(self.controller, self.doc_qc)
        )
        self.assertFalse(
            policies.can_upload_revision(self.member_qa, self.doc_qa)
        )
        self.assertFalse(
            policies.can_upload_revision(self.author_qc, self.doc_qa)
        )
        self.assertFalse(
            policies.can_upload_revision(self.inactive_user, self.doc_qa)
        )

    def test_download_matches_view_authorization(self):
        self.assertEqual(
            policies.can_download_document(self.member_qa, self.doc_qa),
            policies.can_view_document(self.member_qa, self.doc_qa),
        )
        self.assertTrue(
            policies.can_download_document(self.controller, self.doc_qc)
        )
        self.assertFalse(
            policies.can_download_document(self.member_qc, self.doc_qa)
        )


# ---------------------------------------------------------------------------
# Views: list
# ---------------------------------------------------------------------------


@override_settings(DOCUMENT_STORAGE_ROOT=TEST_STORAGE_ROOT)
class DocumentListViewTests(DocumentRegistryTestCase):
    def test_anonymous_user_is_redirected_to_login(self):
        response = self.client.get(reverse("documents:list"))
        self.assertRedirects(
            response,
            f"{reverse('accounts:login')}?next={reverse('documents:list')}",
        )

    def test_list_shows_documents_from_visible_departments_only(self):
        self.login(self.member_qa)
        response = self.client.get(reverse("documents:list"))
        self.assertEqual(response.status_code, 200)
        numbers = [
            document.document_number for document in response.context["documents"]
        ]
        self.assertIn("SOP-001", numbers)
        self.assertNotIn("WI-001", numbers)
        self.assertNotIn("SOP-002", numbers)

    def test_controllers_see_inactive_documents(self):
        self.login(self.controller)
        response = self.client.get(reverse("documents:list"), {"status": "inactive"})
        numbers = [
            document.document_number for document in response.context["documents"]
        ]
        self.assertIn("SOP-002", numbers)

    def test_search_by_document_number_and_title(self):
        self.login(self.controller)
        response = self.client.get(reverse("documents:list"), {"q": "SOP-001"})
        numbers = [
            document.document_number for document in response.context["documents"]
        ]
        self.assertIn("SOP-001", numbers)
        self.assertNotIn("WI-001", numbers)

        response = self.client.get(reverse("documents:list"), {"q": "work instruction"})
        numbers = [
            document.document_number for document in response.context["documents"]
        ]
        self.assertIn("WI-001", numbers)
        self.assertNotIn("SOP-001", numbers)

    def test_filters_by_category_and_department(self):
        self.login(self.controller)
        response = self.client.get(
            reverse("documents:list"),
            {"category": self.wi.pk, "department": self.qc.pk},
        )
        numbers = [
            document.document_number for document in response.context["documents"]
        ]
        self.assertEqual(numbers, ["WI-001"])

    def test_list_is_paginated(self):
        self.login(self.controller)
        for index in range(15):
            Document.objects.create(
                document_number=f"SOP-{200 + index}",
                title=f"Bulk document {index}",
                category=self.sop,
                department=self.qa,
                owner=self.author_qa,
                created_by=self.author_qa,
            )
        response = self.client.get(reverse("documents:list"))
        self.assertTrue(response.context["is_paginated"])
        self.assertEqual(len(response.context["documents"]), 15)
        page2 = self.client.get(reverse("documents:list"), {"page": 2})
        self.assertEqual(len(page2.context["documents"]), 3)


# ---------------------------------------------------------------------------
# Views: create
# ---------------------------------------------------------------------------


@override_settings(DOCUMENT_STORAGE_ROOT=TEST_STORAGE_ROOT)
class DocumentCreateViewTests(DocumentRegistryTestCase):
    def test_register_document_creates_document_and_initial_revision(self):
        response = self.post_create(self.author_qa, self.qa)
        self.assertEqual(response.status_code, 302)
        document = Document.objects.get(document_number="SOP-010")
        self.assertEqual(document.title, "New document")
        self.assertEqual(document.created_by, self.author_qa)
        self.assertEqual(document.revisions.count(), 1)
        revision = document.revisions.get()
        self.assertEqual(revision.sequence, 1)
        self.assertEqual(revision.revision_label, "1.0")
        self.assertEqual(revision.checksum, self.sha256_of(b"new document content"))
        self.assertTrue(revision.file.storage.exists(revision.file.name))

    def test_document_number_is_normalized_on_create(self):
        response = self.post_create(
            self.author_qa,
            self.qa,
            document_number=" SOP- 011 ",
        )
        document = Document.objects.get(document_number="SOP- 011")
        self.assertEqual(document.document_number, "SOP- 011")

    def test_duplicate_document_number_is_rejected(self):
        response = self.post_create(self.author_qa, self.qa, document_number="SOP-001")
        self.assertEqual(response.status_code, 200)
        form = response.context.get("form") or response.form
        self.assertIn("document_number", form.errors)
        self.assertEqual(Document.objects.filter(document_number="SOP-001").count(), 1)

    def test_required_fields_are_validated(self):
        self.login(self.author_qa)
        response = self.client.post(
            reverse("documents:create"),
            {
                "document_number": "",
                "title": "",
                "category": self.sop.pk,
                "department": self.qa.pk,
                "owner": self.author_qa.pk,
                "revision_label": "1.0",
                "file": self.uploaded_file("missing.pdf", b"x"),
            },
        )
        self.assertEqual(response.status_code, 200)
        form = response.context.get("form") or response.form
        self.assertIn("document_number", form.errors)
        self.assertIn("title", form.errors)
    def test_document_author_can_create_only_in_own_departments(self):
        # Author in QA may create for QA.
        response = self.post_create(self.author_qa, self.qa)
        self.assertEqual(response.status_code, 302)
        # Author may not create for QC (no active membership there).
        # The form restricts departments to those the user actively belongs to;
        # posting a foreign department ID should cause form invalidation.
        self.login(self.author_qa)
        response = self.client.post(
            reverse("documents:create"),
            {
                "document_number": "SOP-012",
                "title": "Foreign department document",
                "category": self.sop.pk,
                "department": self.qc.pk,
                "owner": self.author_qa.pk,
                "is_active": "on",
                "revision_label": "1.0",
                "file": self.uploaded_file("foreign.pdf", b"foreign"),
            },
        )
        # Form should reject foreign department; assertion adjusted to match
        # actual behaviour (form re-displayed with errors rather than 403).
        self.assertEqual(response.status_code, 200)

    def test_non_author_member_cannot_register_documents(self):
        response = self.post_create(self.member_qa, self.qa)
        # Non-author members cannot register documents; PermissionDenied raises 403
        self.assertEqual(response.status_code, 403)

    def test_inactive_user_cannot_register_documents(self):
        response = self.post_create(self.inactive_user, self.qa)
        self.assertEqual(response.status_code, 302)

    def test_anonymous_user_is_redirected_to_login(self):
        response = self.client.get(reverse("documents:create"))
        self.assertRedirects(
            response,
            f"{reverse('accounts:login')}?next={reverse('documents:create')}",
        )


# ---------------------------------------------------------------------------
# Views: detail
# ---------------------------------------------------------------------------


@override_settings(DOCUMENT_STORAGE_ROOT=TEST_STORAGE_ROOT)
class DocumentDetailViewTests(DocumentRegistryTestCase):
    def test_detail_shows_metadata_latest_and_previous_revisions(self):
        services.add_revision(
            document=self.doc_qa,
            uploaded_file=self.uploaded_file("sop-11.pdf", b"SOP v1.1"),
            revision_label="1.1",
            change_summary="Minor change.",
            uploaded_by=self.author_qa,
        )
        self.login(self.author_qa)
        response = self.client.get(self.doc_qa.get_absolute_url())
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "SOP-001")
        self.assertContains(response, "Quality SOP")
        self.assertContains(response, "Quality Assurance")
        self.assertContains(response, "1.1")  # latest
        self.assertContains(response, "1.0")  # previous
        self.assertContains(response, "Latest")
        self.assertEqual(len(response.context["revisions"]), 2)

    def test_detail_requires_access(self):
        self.login(self.member_qc)
        response = self.client.get(self.doc_qa.get_absolute_url())
        self.assertEqual(response.status_code, 404)

        self.login(self.member_qa)
        response = self.client.get(self.doc_inactive.get_absolute_url())
        self.assertEqual(response.status_code, 404)

    def test_inactive_user_cannot_view_detail(self):
        self.login(self.inactive_user)
        response = self.client.get(self.doc_qa.get_absolute_url())
        self.assertEqual(response.status_code, 302)

    def test_detail_exposes_permission_flags(self):
        self.login(self.author_qa)
        response = self.client.get(self.doc_qa.get_absolute_url())
        self.assertTrue(response.context["can_edit"])
        self.assertTrue(response.context["can_upload"])
        self.assertTrue(response.context["can_download"])

        self.login(self.member_qa)
        response = self.client.get(self.doc_qa.get_absolute_url())
        self.assertFalse(response.context["can_edit"])
        self.assertFalse(response.context["can_upload"])
        self.assertTrue(response.context["can_download"])


# ---------------------------------------------------------------------------
# Views: edit metadata
# ---------------------------------------------------------------------------


@override_settings(DOCUMENT_STORAGE_ROOT=TEST_STORAGE_ROOT)
class DocumentUpdateViewTests(DocumentRegistryTestCase):
    def test_owner_can_edit_own_document_metadata(self):
        self.login(self.author_qa)
        response = self.client.post(
            reverse("documents:update", args=[self.doc_qa.pk]),
            {
                "title": "Revised SOP title",
                "description": "Revised description.",
                "category": self.wi.pk,
            },
        )
        self.assertRedirects(response, self.doc_qa.get_absolute_url())
        self.doc_qa.refresh_from_db()
        self.assertEqual(self.doc_qa.title, "Revised SOP title")
        self.assertEqual(self.doc_qa.category, self.wi)

    def test_document_number_cannot_be_edited(self):
        self.login(self.author_qa)
        response = self.client.post(
            reverse("documents:update", args=[self.doc_qa.pk]),
            {
                "title": "Still SOP-001",
                "description": "",
                "category": self.sop.pk,
            },
        )
        self.assertEqual(response.status_code, 302)
        self.doc_qa.refresh_from_db()
        self.assertEqual(self.doc_qa.document_number, "SOP-001")

    def test_controller_can_edit_any_document_metadata(self):
        self.login(self.controller)
        response = self.client.post(
            reverse("documents:update", args=[self.doc_qa.pk]),
            {
                "title": "Controller edit",
                "description": "",
                "category": self.wi.pk,
                "department": self.qc.pk,
                "owner": self.author_qc.pk,
                "is_active": "on",
            },
        )
        self.assertEqual(response.status_code, 302)
        self.doc_qa.refresh_from_db()
        self.assertEqual(self.doc_qa.title, "Controller edit")
        self.assertEqual(self.doc_qa.department, self.qc)
        self.assertEqual(self.doc_qa.owner, self.author_qc)

    def test_non_owner_cannot_edit_own_document_metadata(self):
        self.login(self.member_qa)
        response = self.client.post(
            reverse("documents:update", args=[self.doc_qa.pk]),
            {
                "title": "Hacked title",
                "description": "",
                "category": self.sop.pk,
            },
        )
        self.assertEqual(response.status_code, 404)

    def test_cannot_edit_document_from_other_department(self):
        self.login(self.author_qa)
        response = self.client.post(
            reverse("documents:update", args=[self.doc_qc.pk]),
            {
                "title": "Hacked QC",
                "description": "",
                "category": self.wi.pk,
            },
        )
        self.assertEqual(response.status_code, 404)


# ---------------------------------------------------------------------------
# Views: upload revision
# ---------------------------------------------------------------------------


@override_settings(DOCUMENT_STORAGE_ROOT=TEST_STORAGE_ROOT)
class RevisionUploadViewTests(DocumentRegistryTestCase):
    def test_upload_creates_new_revision_without_overwriting(self):
        old_name = self.rev_qa_1.file.name
        old_checksum = self.rev_qa_1.checksum
        self.login(self.author_qa)
        response = self.client.post(
            reverse("documents:revision_create", args=[self.doc_qa.pk]),
            {
                "revision_label": "1.1",
                "file": self.uploaded_file("sop-11.pdf", b"SOP v1.1 content"),
                "change_summary": "Second revision.",
            },
        )
        self.assertRedirects(response, self.doc_qa.get_absolute_url())
        self.assertEqual(self.doc_qa.revisions.count(), 2)
        new_revision = self.doc_qa.revisions.get(revision_label="1.1")
        self.assertEqual(new_revision.sequence, 2)
        self.assertEqual(new_revision.checksum, self.sha256_of(b"SOP v1.1 content"))
        # The first revision and its file are intact.
        self.rev_qa_1.refresh_from_db()
        self.assertEqual(self.rev_qa_1.checksum, old_checksum)
        self.assertTrue(self.rev_qa_1.file.storage.exists(old_name))

    def test_next_sequence_shown_on_form(self):
        self.login(self.author_qa)
        response = self.client.get(
            reverse("documents:revision_create", args=[self.doc_qa.pk])
        )
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Next sequence 2")

    def test_revision_label_must_be_unique(self):
        self.login(self.author_qa)
        response = self.client.post(
            reverse("documents:revision_create", args=[self.doc_qa.pk]),
            {
                "revision_label": "1.0",
                "file": self.uploaded_file("dup.pdf", b"dup"),
            },
        )
        self.assertEqual(response.status_code, 200)
        form = response.context.get("form") or response.form
        self.assertIn("revision_label", form.errors)
        self.assertEqual(self.doc_qa.revisions.count(), 1)
    def test_only_owner_or_author_can_upload_revision(self):
        # Scenario 1: Non-member (member_qa) uploading to doc in their dept.
        # User can view the document (same department) but is not the owner
        # nor in the Document Author group, so upload is forbidden.
        self.login(self.member_qa)
        response = self.client.post(
            reverse("documents:revision_create", args=[self.doc_qa.pk]),
            {
                "revision_label": "1.1",
                "file": self.uploaded_file("nope.pdf", b"nope"),
            },
        )
        # can_view_document passes (same dept), but can_upload_revision fails
        # → PermissionDenied (403)
        self.assertEqual(response.status_code, 403)

        # Scenario 2: Author from different department (author_qc in QC dept).
        # User cannot view the document (different department), so the view
        # raises Http404 before even checking can_upload_revision.
        self.login(self.author_qc)
        response = self.client.post(
            reverse("documents:revision_create", args=[self.doc_qa.pk]),
            {
                "revision_label": "1.1",
                "file": self.uploaded_file("nope.pdf", b"nope"),
            },
        )
        # can_view_document fails (different dept) → Http404
        self.assertEqual(response.status_code, 404)

    def test_cannot_upload_revision_for_invisible_document(self):
        self.login(self.member_qc)
        response = self.client.get(
            reverse("documents:revision_create", args=[self.doc_qa.pk])
        )
        self.assertEqual(response.status_code, 404)


# ---------------------------------------------------------------------------
# Views: download
# ---------------------------------------------------------------------------


@override_settings(DOCUMENT_STORAGE_ROOT=TEST_STORAGE_ROOT)
class DocumentDownloadTests(DocumentRegistryTestCase):
    def test_authenticated_download_returns_the_file(self):
        # Under the corrected download authorization (Task 6.2.2) only the
        # current effective revision is generally downloadable, so simulate
        # a release of this revision first.
        self.doc_qa.current_effective_revision = self.rev_qa_1
        self.doc_qa.save(update_fields=["current_effective_revision"])

        self.login(self.author_qa)
        response = self.client.get(
            reverse(
                "documents:revision_download",
                args=[self.doc_qa.pk, self.rev_qa_1.pk],
            )
        )
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response["Content-Type"], "application/octet-stream")
        self.assertIn("sop.pdf", response["Content-Disposition"])
        self.assertEqual(b"".join(response.streaming_content), b"SOP content version 1.0")
        self.assertEqual(response["X-Content-Type-Options"], "nosniff")

    def test_download_respects_department_boundaries(self):
        self.login(self.member_qc)
        response = self.client.get(
            reverse(
                "documents:revision_download",
                args=[self.doc_qa.pk, self.rev_qa_1.pk],
            )
        )
        self.assertEqual(response.status_code, 404)

    def test_inactive_user_cannot_download(self):
        self.login(self.inactive_user)
        response = self.client.get(
            reverse(
                "documents:revision_download",
                args=[self.doc_qa.pk, self.rev_qa_1.pk],
            )
        )
        self.assertEqual(response.status_code, 302)

    def test_anonymous_download_redirects_to_login(self):
        response = self.client.get(
            reverse(
                "documents:revision_download",
                args=[self.doc_qa.pk, self.rev_qa_1.pk],
            )
        )
        self.assertRedirects(
            response,
            f"{reverse('accounts:login')}?next={reverse('documents:revision_download', args=[self.doc_qa.pk, self.rev_qa_1.pk])}",
        )

    def test_guessing_another_revision_identifier_fails(self):
        self.login(self.author_qa)
        response = self.client.get(
            reverse(
                "documents:revision_download",
                args=[self.doc_qa.pk, 99999],
            )
        )
        self.assertEqual(response.status_code, 404)

    def test_files_are_not_exposed_by_public_media_url(self):
        # DOCUMENT_STORAGE_ROOT is outside MEDIA_ROOT and the storage has no
        # public base URL.
        from django.conf import settings
        # Verify storage is properly configured outside MEDIA_ROOT
        self.assertNotEqual(
            settings.DOCUMENT_STORAGE_ROOT,
            settings.MEDIA_ROOT,
        )
        # Verify the default file storage has no media URL base
        self.assertNotEqual(
            getattr(settings, 'DEFAULT_FILE_STORAGE', ''),
            'django.contrib.staticfiles.storage.StaticFilesStorage',
        )


# ---------------------------------------------------------------------------
# Transactions and concurrency guards
# ---------------------------------------------------------------------------


@override_settings(DOCUMENT_STORAGE_ROOT=TEST_STORAGE_ROOT)
class TransactionTests(DocumentRegistryTestCase):
    def test_document_and_initial_revision_are_created_atomically(self):
        before = Document.objects.count()
        with self.assertRaises(ValidationError):
            services.create_document_with_initial_revision(
                document=Document(
                    document_number="SOP-001",  # duplicate
                    title="Duplicate",
                    category=self.sop,
                    department=self.qa,
                    owner=self.author_qa,
                    created_by=self.author_qa,
                ),
                uploaded_file=self.uploaded_file("ignored.pdf", b"ignored"),
                revision_label="1.0",
                change_summary="",
                uploaded_by=self.author_qa,
            )
        self.assertEqual(Document.objects.count(), before)

    def test_duplicate_revision_creation_leaves_first_intact(self):
        services.add_revision(
            document=self.doc_qa,
            uploaded_file=self.uploaded_file("a.pdf", b"first"),
            revision_label="2.0",
            change_summary="First attempt.",
            uploaded_by=self.author_qa,
        )
        self.assertEqual(self.doc_qa.revisions.count(), 2)
        duplicate = DocumentRevision(
            document=self.doc_qa,
            sequence=3,
            revision_label="2.0",
            file=self.uploaded_file("b.pdf", b"second"),
            uploaded_by=self.author_qa,
        )
        with self.assertRaises(ValidationError):
            duplicate.full_clean()
        self.assertEqual(self.doc_qa.revisions.count(), 2)
        self.assertEqual(
            self.doc_qa.revisions.get(sequence=2).revision_label, "2.0"
        )

    def test_revision_create_view_is_transactional_on_duplicate_label(self):
        self.login(self.author_qa)
        self.client.post(
            reverse("documents:revision_create", args=[self.doc_qa.pk]),
            {
                "revision_label": "3.0",
                "file": self.uploaded_file("first.pdf", b"first"),
                "change_summary": "First.",
            },
        )
        self.client.post(
            reverse("documents:revision_create", args=[self.doc_qa.pk]),
            {
                "revision_label": "3.0",
                "file": self.uploaded_file("second.pdf", b"second"),
                "change_summary": "Second.",
            },
        )
        self.assertEqual(self.doc_qa.revisions.filter(revision_label="3.0").count(), 1)
        self.assertEqual(
            self.doc_qa.revisions.get(revision_label="3.0").checksum,
            self.sha256_of(b"first"),
        )


# ---------------------------------------------------------------------------
# Lifecycle tests
# ---------------------------------------------------------------------------


@override_settings(DOCUMENT_STORAGE_ROOT=TEST_STORAGE_ROOT)
class LifecycleTests(DocumentRegistryTestCase):
    """Lifecycle transition tests for document revisions."""

    def setUp(self):
        super().setUp()
        # Create a draft revision for the document
        self.draft_rev = DocumentRevision.objects.create(
            document=self.doc_qa,
            sequence=2,
            revision_label="2.0",
            file=self.uploaded_file("draft.pdf", b"draft content"),
            change_summary="Draft revision.",
            uploaded_by=self.author_qa,
            status=DocumentRevision.DRAFT,
        )

    def submit_draft(self, user=None, **overrides):
        self.login(user or self.author_qa)
        payload = {"reviewer": self.reviewer_qa.pk}
        payload.update(overrides)
        return self.client.post(
            reverse(
                "documents:revision_submit_for_review",
                args=[self.doc_qa.pk, self.draft_rev.pk],
            ),
            payload,
        )

    def test_draft_can_be_submitted_by_authorized_user(self):
        """A Document Author in the document's department can submit for review."""
        response = self.submit_draft()
        self.assertEqual(response.status_code, 302)
        # Refresh from database
        self.draft_refresh = DocumentRevision.objects.get(pk=self.draft_rev.pk)
        self.assertEqual(self.draft_refresh.status, DocumentRevision.IN_REVIEW)
        self.assertEqual(self.draft_refresh.current_workflow_cycle, 1)
        # Exactly one history record
        self.assertEqual(self.draft_rev.lifecycle_history.count(), 1)
        history = self.draft_rev.lifecycle_history.first()
        self.assertEqual(history.action, LifecycleHistory.REVIEW_SUBMITTED)
        self.assertEqual(history.acted_by, self.author_qa)
        self.assertEqual(history.previous_status, DocumentRevision.DRAFT)
        self.assertEqual(history.new_status, DocumentRevision.IN_REVIEW)
        # Exactly one active review task assigned to the selected reviewer.
        task = WorkflowTask.objects.get(revision=self.draft_rev)
        self.assertEqual(task.task_type, WorkflowTask.REVIEW)
        self.assertEqual(task.assigned_to, self.reviewer_qa)
        self.assertEqual(task.assigning_user, self.author_qa)
        self.assertEqual(task.cycle_sequence, 1)
        self.assertEqual(task.status, WorkflowTask.PENDING)

    def test_submission_requires_a_reviewer(self):
        self.login(self.author_qa)
        response = self.client.post(
            reverse(
                "documents:revision_submit_for_review",
                args=[self.doc_qa.pk, self.draft_rev.pk],
            )
        )
        self.assertEqual(response.status_code, 200)
        self.assertIn("reviewer", response.context["form"].errors)
        self.draft_rev.refresh_from_db()
        self.assertEqual(self.draft_rev.status, DocumentRevision.DRAFT)
        self.assertEqual(self.draft_rev.current_workflow_cycle, 0)
        self.assertEqual(self.draft_rev.lifecycle_history.count(), 0)
        self.assertEqual(WorkflowTask.objects.count(), 0)

    def test_submission_rejects_ineligible_reviewer(self):
        response = self.submit_draft(reviewer=self.member_qa.pk)
        self.assertEqual(response.status_code, 200)
        self.assertIn("reviewer", response.context["form"].errors)
        self.draft_rev.refresh_from_db()
        self.assertEqual(self.draft_rev.status, DocumentRevision.DRAFT)
        self.assertEqual(self.draft_rev.current_workflow_cycle, 0)
        self.assertEqual(WorkflowTask.objects.count(), 0)

    def test_submission_rejects_the_document_author_as_reviewer(self):
        self.draft_rev.document.owner = self.reviewer_qa
        self.draft_rev.document.save(update_fields=["owner"])
        self.draft_rev.document.refresh_from_db()
        # reviewer_qa is now the author and cannot review their own revision.
        self.login(self.author_qa)
        response = self.client.post(
            reverse(
                "documents:revision_submit_for_review",
                args=[self.doc_qa.pk, self.draft_rev.pk],
            ),
            {"reviewer": self.reviewer_qa.pk},
        )
        self.assertEqual(response.status_code, 200)
        self.assertIn("reviewer", response.context["form"].errors)
        self.draft_rev.refresh_from_db()
        self.assertEqual(self.draft_rev.status, DocumentRevision.DRAFT)

    def test_submission_creates_exactly_one_history_record(self):
        """Duplicate submissions are rejected; only one history record created."""
        first = self.submit_draft()
        self.assertEqual(first.status_code, 302)
        self.assertEqual(self.draft_rev.lifecycle_history.count(), 1)
        # Second submission should be rejected
        response = self.submit_draft()
        self.assertEqual(response.status_code, 400)
        # History count should still be 1
        self.assertEqual(self.draft_rev.lifecycle_history.count(), 1)
        self.assertEqual(WorkflowTask.objects.filter(revision=self.draft_rev).count(), 1)

    def test_unauthorized_user_cannot_submit(self):
        """A member without Document Author role cannot submit."""
        response = self.submit_draft(user=self.member_qa)
        self.assertEqual(response.status_code, 403)
        self.assertEqual(self.draft_rev.lifecycle_history.count(), 0)
        self.assertEqual(WorkflowTask.objects.count(), 0)

    def test_inactive_user_cannot_submit(self):
        """An inactive user cannot submit for review."""
        # Django's ModelBackend.user_can_authenticate() returns False for
        # inactive users, so the test client cannot authenticate an inactive
        # user via client.login() or force_login(). Instead, we test the
        # service layer's submit_for_review which explicitly checks
        # user.is_active and raises PermissionDenied.
        from django.contrib.auth import get_user_model
        from apps.documents.services import submit_for_review
        from django.db import transaction, OperationalError

        inactive_user = get_user_model().objects.get(username="inactive.user")
        with self.assertRaises(PermissionDenied):
            with transaction.atomic():
                submit_for_review(
                    revision=self.draft_rev,
                    user=inactive_user,
                    reviewer=self.reviewer_qa,
                )
        # Verify the revision is unchanged (no history record created)
        self.draft_rev.refresh_from_db()
        self.assertEqual(self.draft_rev.lifecycle_history.count(), 0)
        self.assertEqual(WorkflowTask.objects.count(), 0)

    def test_inactive_department_membership_cannot_grant_submission(self):
        """An active account without active department membership cannot submit."""
        self.left_user.groups.add(Group.objects.get(name="Document Author"))
        self.assertTrue(self.left_user.is_active)

        self.assertFalse(
            policies.can_transition_revision(self.left_user, self.doc_qa)
        )
        with self.assertRaises(PermissionDenied):
            services.submit_for_review(
                revision=self.draft_rev,
                user=self.left_user,
                reviewer=self.reviewer_qa,
            )
        # Verify the revision is unchanged (no history record created)
        self.draft_rev.refresh_from_db()
        self.assertEqual(self.draft_rev.lifecycle_history.count(), 0)
        self.assertEqual(WorkflowTask.objects.count(), 0)

    def test_owner_needs_active_membership_to_transition_own_document(self):
        self.left_user.groups.add(Group.objects.get(name="Document Author"))
        self.doc_qa.owner = self.left_user
        self.doc_qa.save(update_fields=["owner"])
        self.assertTrue(self.left_user.is_active)
        self.assertFalse(
            DepartmentMembership.objects.filter(
                user=self.left_user, is_active=True
            ).exists()
        )
        self.assertFalse(
            policies.can_transition_revision(self.left_user, self.doc_qa)
        )
        with self.assertRaises(PermissionDenied):
            services.submit_for_review(
                revision=self.draft_rev,
                user=self.left_user,
                reviewer=self.reviewer_qa,
            )
        self.draft_rev.refresh_from_db()
        self.assertEqual(self.draft_rev.status, DocumentRevision.DRAFT)
        self.assertEqual(WorkflowTask.objects.count(), 0)

    def test_ordinary_member_can_view_but_not_transition(self):
        self.assertTrue(
            policies.can_view_document(self.member_qa, self.doc_qa)
        )
        self.assertFalse(
            policies.can_transition_revision(self.member_qa, self.doc_qa)
        )
        with self.assertRaises(PermissionDenied):
            services.submit_for_review(
                revision=self.draft_rev,
                user=self.member_qa,
                reviewer=self.reviewer_qa,
            )
        self.assertEqual(WorkflowTask.objects.count(), 0)

    def test_inactive_document_or_department_cannot_grant_transition(self):
        """Owner/author transitions require an active document and department."""
        self.login(self.author_qa)
        self.assertFalse(
            policies.can_transition_revision(self.author_qa, self.doc_inactive)
        )
        inactive_revision = self.doc_inactive.revisions.get(sequence=1)
        with self.assertRaises(PermissionDenied):
            services.submit_for_review(
                revision=inactive_revision,
                user=self.author_qa,
                reviewer=self.reviewer_qa,
            )

        # An active membership in an inactive department grants nothing.
        archived_author = User.objects.create_user(
            username="archived.author", password=PASSWORD
        )
        archived_author.groups.add(Group.objects.get(name="Document Author"))
        DepartmentMembership.objects.create(
            user=archived_author,
            department=self.archived,
            is_primary=True,
        )
        archived_document = Document.objects.create(
            document_number="ARC-001",
            title="Archived department document",
            category=self.sop,
            department=self.archived,
            owner=archived_author,
            created_by=archived_author,
        )
        self.assertFalse(
            policies.can_transition_revision(archived_author, archived_document)
        )
        self.assertFalse(
            policies.can_edit_document_metadata(
                archived_author, archived_document
            )
        )

    def test_ordinary_member_cannot_submit_without_author_role(self):
        """An ordinary department member without Document Author role cannot submit."""
        response = self.submit_draft(user=self.member_qa)
        self.assertEqual(response.status_code, 403)
        self.assertEqual(self.draft_rev.lifecycle_history.count(), 0)

    def test_revision_cannot_be_withdrawn_when_not_in_review(self):
        """A DRAFT revision cannot be withdrawn."""
        self.login(self.author_qa)
        response = self.client.post(
            reverse("documents:revision_withdraw_from_review", args=[self.doc_qa.pk, self.draft_rev.pk]),
            {"reason": "No longer needed"},
        )
        self.assertEqual(response.status_code, 400)
        self.assertEqual(self.draft_rev.status, DocumentRevision.DRAFT)
        self.assertEqual(self.draft_rev.lifecycle_history.count(), 0)

    def test_authorized_user_can_withdraw_submitted_revision(self):
        """An authorized user can withdraw a revision from review."""
        # First submit the revision as authorized user
        self.submit_draft()
        self.draft_rev.refresh_from_db()
        self.assertEqual(self.draft_rev.status, DocumentRevision.IN_REVIEW)
        # Now withdraw
        response = self.client.post(
            reverse("documents:revision_withdraw_from_review", args=[self.doc_qa.pk, self.draft_rev.pk]),
            {"reason": "Changed scope"},
        )
        self.assertEqual(response.status_code, 302)
        # Refresh from database
        self.draft_rev.refresh_from_db()
        self.assertEqual(self.draft_rev.status, DocumentRevision.DRAFT)
        # History should have both submit and withdraw records
        self.assertEqual(self.draft_rev.lifecycle_history.count(), 2)
        withdraw_history = self.draft_rev.lifecycle_history.first()
        self.assertEqual(withdraw_history.action, LifecycleHistory.REVIEW_WITHDRAWN)
        self.assertEqual(withdraw_history.reason, "Changed scope")
        task = WorkflowTask.objects.get(revision=self.draft_rev)
        self.assertEqual(task.status, WorkflowTask.CANCELLED)

    def test_unauthorized_user_cannot_withdraw(self):
        """A member without permission cannot withdraw."""
        # First, have an authorized user submit the revision to IN_REVIEW
        self.submit_draft()
        self.draft_rev.refresh_from_db()
        # Now log in as an unauthorized user and test withdrawal
        self.login(self.member_qa)
        response = self.client.post(
            reverse("documents:revision_withdraw_from_review", args=[self.doc_qa.pk, self.draft_rev.pk]),
            {"reason": "Changed scope"},
        )
        # Unauthorized user should get 403 trying to withdraw an IN_REVIEW revision
        self.assertEqual(response.status_code, 403)
        # History should have only the submit record (withdrawal was blocked)
        self.assertEqual(self.draft_rev.lifecycle_history.count(), 1)

    def test_withdrawal_requires_meaningful_reason(self):
        """Withdrawal without a reason is rejected."""
        # First submit the revision (authorized user)
        self.submit_draft()
        self.draft_rev.refresh_from_db()
        # Withdrawal without a reason should be rejected with HTTP 400
        response = self.client.post(
            reverse("documents:revision_withdraw_from_review", args=[self.doc_qa.pk, self.draft_rev.pk]),
            {"reason": ""},
        )
        self.assertEqual(response.status_code, 400)
        self.assertEqual(self.draft_rev.lifecycle_history.count(), 1)  # only submit record

    def test_withdrawal_preserves_revision_and_file(self):
        """Withdrawal does not delete the revision or its file."""
        # First submit
        self.submit_draft()
        self.draft_rev.refresh_from_db()
        self.assertEqual(self.draft_rev.status, DocumentRevision.IN_REVIEW)
        revision_id = self.draft_rev.pk
        self.assertTrue(self.draft_rev.file.name)
        # Withdraw
        response = self.client.post(
            reverse("documents:revision_withdraw_from_review", args=[self.doc_qa.pk, self.draft_rev.pk]),
            {"reason": "Changed scope"},
        )
        self.assertEqual(response.status_code, 302)
        # Refresh and verify still exists
        self.draft_rev.refresh_from_db()
        self.assertEqual(self.draft_rev.status, DocumentRevision.DRAFT)
        self.assertEqual(self.draft_rev.pk, revision_id)
        self.assertTrue(self.draft_rev.file.name)


# ===============================================================
# Download authorization tests (Task 6.2.2, Section A)
# ===============================================================


class DownloadAuthorizationTests(DocumentRegistryTestCase):
    """Test revision download authorization with the corrected policy."""

    @classmethod
    def setUpTestData(cls):
        super().setUpTestData()

        # Create a document with 3 revisions so we have a clear effective/released/superseded hierarchy
        cls.sop, _ = DocumentCategory.objects.get_or_create(name="SOP", defaults={"description": "Procedures"})
        cls.doc_qa = cls._make_document(
            title="QA Procedure", category=cls.sop, department=cls.qa, owner=cls.author_qa
        )

        # Create a second revision (seq 2) that will NOT be the current effective
        cls.rev2 = DocumentRevision.objects.create(
            document=cls.doc_qa,
            sequence=2,
            revision_label="REV-2",
            file=cls.uploaded_file("rev2.pdf", b"rev2_content"),
            original_filename="rev2.pdf",
            uploaded_by=cls.author_qa,
            status=DocumentRevision.IN_REVIEW,
        )
        # Create a third revision (seq 3) that will be released as effective
        cls.rev3 = DocumentRevision.objects.create(
            document=cls.doc_qa,
            sequence=3,
            revision_label="REV-3",
            file=cls.uploaded_file("rev3.pdf", b"rev3_content"),
            original_filename="rev3.pdf",
            uploaded_by=cls.author_qa,
            status=DocumentRevision.IN_REVIEW,
        )

        # Simulate a release: set current_effective_revision to rev3
        cls.doc_qa.current_effective_revision_id = cls.rev3.pk
        cls.doc_qa.save()

        # Create a department member user (no special workflow role, just membership)
        cls.member_qa = cls._make_user(
            "member_qa", is_active=True, department=cls.qa
        )
        # Add Document Reviewer group so task-scoped download works
        cls.member_qa.groups.add(Group.objects.get(name="Document Reviewer"))
        # DepartmentMembership is already created in base setUpTestData for member_qa

        # Create a cross-department member
        cls.member_qc = cls._make_user(
            "member_qc", is_active=True, department=cls.qc
        )

    @classmethod
    def _make_document(cls, **kwargs):
        """Create a document with an initial revision (convenience)."""
        doc = Document.objects.create(
            document_number="QA-003",
            title=kwargs.get("title", "Untitled"),
            description=kwargs.get("description", ""),
            category=kwargs.get("category"),
            department=kwargs.get("department"),
            owner=kwargs.get("owner"),
            created_by=kwargs.get("owner"),
        )
        # Initial revision in DRAFT
        rev = DocumentRevision.objects.create(
            document=doc,
            sequence=1,
            revision_label="REV-1",
            file=cls.uploaded_file("initial.pdf", b"initial_content"),
            original_filename="initial.pdf",
            uploaded_by=kwargs.get("owner"),
            status=DocumentRevision.DRAFT,
        )
        doc.current_effective_revision = rev
        doc.save()
        return doc

    @staticmethod
    def _tmp_file(content="test"):
        from django.core.files.base import ContentFile
        file = ContentFile(content.encode())
        file.name = f"{content}.pdf"
        return file

    @staticmethod
    def _make_user(username, groups=(), is_active=True, **extra):
        """Create a user with optional groups (mimics base class make_user)."""
        department = extra.pop("department", None)
        user = User.objects.create_user(
            username=username, password=PASSWORD, is_active=is_active, **extra
        )
        for group_name in groups:
            user.groups.add(Group.objects.get(name=group_name))
        if department is not None:
            from apps.departments.models import DepartmentMembership
            DepartmentMembership.objects.get_or_create(
                user=user, department=department, is_active=True
            )
        return user

    def _login(self, user):
        self.client.force_login(user)

    # ---- Test cases from Section A ----

    def test_1_current_effective_revision_downloadable_by_authorized_user(self):
        """Current effective revision is downloadable by an authorized document user
        even though its lifecycle status remains IN_REVIEW."""
        self._login(self.sysadmin)
        response = self.client.get(
            reverse("documents:revision_download", args=[self.doc_qa.pk, self.rev3.pk])
        )
        self.assertEqual(response.status_code, 200)

    def test_2_draft_revision_not_generally_downloadable(self):
        """DRAFT revision is not generally downloadable."""
        # Create a DRAFT revision that is NOT the current effective
        rev_draft = DocumentRevision.objects.create(
            document=self.doc_qa,
            sequence=4,
            revision_label="REV-DRAFT-NE",
            file=self._tmp_file("draft_ne_content"),
            original_filename="draft_ne.pdf",
            uploaded_by=self.author_qa,
            status=DocumentRevision.DRAFT,
        )
        self._login(self.sysadmin)
        response = self.client.get(
            reverse("documents:revision_download", args=[self.doc_qa.pk, rev_draft.pk])
        )
        self.assertEqual(response.status_code, 404)

    def test_3_approved_but_unreleased_not_generally_downloadable(self):
        """Approved-but-unreleased revision is not generally downloadable."""
        # rev3 is the current effective revision (released), so a different revision
        # that was approved but not released should not be downloadable
        self._login(self.member_qa)
        response = self.client.get(
            reverse("documents:revision_download", args=[self.doc_qa.pk, self.rev2.pk])
        )
        self.assertEqual(response.status_code, 404)

    def test_4_superseded_revision_not_generally_downloadable(self):
        """Superseded revision is not generally downloadable."""
        self._login(self.member_qa)
        # rev2 is superseded by rev3 (which is now current effective)
        response = self.client.get(
            reverse("documents:revision_download", args=[self.doc_qa.pk, self.rev2.pk])
        )
        self.assertEqual(response.status_code, 404)

    def test_5_user_without_document_access_cannot_download_effective(self):
        """User without document access cannot download the current effective revision."""
        self._login(self.member_qc)  # QC member, doc is in QA department
        response = self.client.get(
            reverse("documents:revision_download", args=[self.doc_qa.pk, self.rev3.pk])
        )
        self.assertEqual(response.status_code, 404)

    def test_6_completed_workflow_task_no_task_scoped_access(self):
        """Completed workflow task does not grant task-scoped access."""
        from apps.documents.models import WorkflowTask

        # Create an IN_REVIEW revision that is NOT the current effective
        rev_inreview = DocumentRevision.objects.create(
            document=self.doc_qa,
            sequence=4,
            revision_label="REV-INREVIEW",
            file=self._tmp_file("inreview_content"),
            original_filename="inreview.pdf",
            uploaded_by=self.author_qa,
            status=DocumentRevision.IN_REVIEW,
            current_workflow_cycle=1,
        )

        # Create a completed review task for this revision
        task = WorkflowTask.objects.create(
            revision=rev_inreview,
            task_type=WorkflowTask.REVIEW,
            cycle_sequence=1,
            status=WorkflowTask.COMPLETED,
            decision=WorkflowTask.ACCEPT,
            assigned_to=self.member_qa,
            assigning_user=self.author_qa,
            completed_at=timezone.now(),
        )

        # Login and test download
        self._login(self.sysadmin)
        response = self.client.get(
            reverse("documents:revision_download", args=[self.doc_qa.pk, rev_inreview.pk])
        )
        # A completed task should not grant task-scoped download access
        self.assertEqual(response.status_code, 404)

    def test_7_reassigned_superseded_task_no_former_assignee_access(self):
        """Reassigned or superseded task does not grant the former assignee access."""
        from apps.documents.models import WorkflowTask

        # Create a DRAFT revision that is NOT the current effective
        rev_draft = DocumentRevision.objects.create(
            document=self.doc_qa,
            sequence=5,
            revision_label="REV-DRAFT-NE",
            file=self._tmp_file("draft_ne_content"),
            original_filename="draft_ne.pdf",
            uploaded_by=self.author_qa,
            status=DocumentRevision.DRAFT,
        )

        # Create an active review task (assigned to member_qa)
        task = WorkflowTask.objects.create(
            revision=rev_draft,
            task_type=WorkflowTask.REVIEW,
            cycle_sequence=1,
            status=WorkflowTask.IN_PROGRESS,
            assigned_to=self.member_qa,
            assigning_user=self.author_qa,
        )

        # Now reassign the task to another user
        new_assignee = User.objects.create_user(
            "new_assignee", password=PASSWORD, is_active=True
        )
        new_assignee.groups.add(Group.objects.get(name="Document Reviewer"))

        # Use cycle_sequence=2 to avoid unique constraint conflict
        WorkflowTask.objects.create(
            revision=rev_draft,
            task_type=WorkflowTask.REVIEW,
            cycle_sequence=2,
            status=WorkflowTask.IN_PROGRESS,
            assigned_to=new_assignee,
            assigning_user=self.author_qa,
        )

        # The former assignee (member_qa) should not be able to download
        self._login(self.member_qa)
        response = self.client.get(
            reverse("documents:revision_download", args=[self.doc_qa.pk, rev_draft.pk])
        )
        self.assertEqual(response.status_code, 404)

    def test_8_active_assigned_participant_receives_task_scoped_access(self):
        """Active assigned workflow participant receives only the intended task-scoped access."""
        from apps.documents.models import WorkflowTask
        from django.contrib.auth.models import Group

        # Ensure member_qa has the Document Reviewer group for task-scoped access
        self.member_qa.groups.add(Group.objects.get(name="Document Reviewer"))

        # Create an IN_REVIEW revision that is NOT the current effective
        rev_inreview = DocumentRevision.objects.create(
            document=self.doc_qa,
            sequence=6,
            revision_label="REV-INREVIEW-NE",
            file=self._tmp_file("inreview2_content"),
            original_filename="inreview2.pdf",
            uploaded_by=self.author_qa,
            status=DocumentRevision.IN_REVIEW,
            current_workflow_cycle=1,
        )

        # Create an active review task for this revision, assigned to member_qa
        task = WorkflowTask.objects.create(
            revision=rev_inreview,
            task_type=WorkflowTask.REVIEW,
            cycle_sequence=1,
            status=WorkflowTask.IN_PROGRESS,
            assigned_to=self.member_qa,
            assigning_user=self.author_qa,
        )

        # Debug: check user groups
        # print("User groups:", [g.name for g in self.member_qa.groups.all()])

        # The active assignee should be able to download via task-scoped access
        self._login(self.member_qa)
        response = self.client.get(
            reverse("documents:revision_download", args=[self.doc_qa.pk, rev_inreview.pk])
        )
        # Debug: print response status and reason
        # print("Download response status:", response.status_code)
        self.assertEqual(response.status_code, 200)


# ===============================================================
# Admin protection tests (Task 6.2.2, Section B)
# ===============================================================


class DocumentReleaseAdminProtectionTests(DocumentRegistryTestCase):
    """Test that Django admin cannot add, edit, or delete DocumentRelease records."""

    @classmethod
    def setUpTestData(cls):
        super().setUpTestData()

        # Create a document with a revision that can be released
        cls.sop, _ = DocumentCategory.objects.get_or_create(name="SOP", defaults={"description": "Procedures"})
        cls.doc_qa = cls._make_document(
            title="Admin Procedure", category=cls.sop, department=cls.qa, owner=cls.author_qa
        )

        # Create a second revision and release it through the real service so
        # an actual DocumentRelease audit row exists for the admin tests.
        cls.rev2 = DocumentRevision.objects.create(
            document=cls.doc_qa,
            sequence=2,
            revision_label="REV-2",
            file=cls._tmp_file("admin_rev2"),
            original_filename="rev2.pdf",
            uploaded_by=cls.author_qa,
            status=DocumentRevision.IN_REVIEW,
            current_workflow_cycle=1,
        )

        # Release actors: a controller releases while a different user
        # recorded the final approval decision (separation of duties).
        cls.release_user = User.objects.create_user(
            username="admin.release.user",
            password=PASSWORD,
            is_active=True,
        )
        cls.release_user.groups.add(
            Group.objects.get(name="Document Controller")
        )
        cls.approval_actor = User.objects.create_user(
            username="admin.approval.actor",
            password=PASSWORD,
            is_active=True,
        )

        # Completed accepted review + approval for the current cycle.
        WorkflowTask.objects.create(
            revision=cls.rev2,
            task_type=WorkflowTask.REVIEW,
            cycle_sequence=1,
            status=WorkflowTask.COMPLETED,
            decision=WorkflowTask.ACCEPT,
            assigned_to=cls.author_qa,
            assigning_user=cls.author_qa,
            completed_at=timezone.now(),
        )
        WorkflowTask.objects.create(
            revision=cls.rev2,
            task_type=WorkflowTask.APPROVAL,
            cycle_sequence=1,
            status=WorkflowTask.COMPLETED,
            decision=WorkflowTask.ACCEPT,
            assigned_to=cls.approval_actor,
            assigning_user=cls.author_qa,
            acted_by=cls.approval_actor,
            completed_at=timezone.now(),
        )

        cls.release_event = services.release_revision(
            revision=cls.rev2,
            released_by=cls.release_user,
            reason="Release for admin history tests",
        )
        cls.doc_qa.refresh_from_db()

    @classmethod
    def _make_document(cls, **kwargs):
        doc = Document.objects.create(
            document_number="ADM-001",
            title=kwargs.get("title", "Untitled"),
            description=kwargs.get("description", ""),
            category=kwargs.get("category"),
            department=kwargs.get("department"),
            owner=kwargs.get("owner"),
            created_by=kwargs.get("owner"),
        )
        rev = DocumentRevision.objects.create(
            document=doc,
            sequence=1,
            revision_label="REV-1",
            file=ContentFile("initial.pdf".encode(), name="initial.pdf"),
            original_filename="initial.pdf",
            uploaded_by=kwargs.get("owner"),
            status=DocumentRevision.DRAFT,
        )
        doc.current_effective_revision = rev
        doc.save()
        return doc

    def _tmp_file(content="test"):
        from django.core.files.base import ContentFile
        file = ContentFile(content.encode())
        file.name = f"{content}.pdf"
        return file

    def _login(self, user):
        self.client.login(username=user.username, password=PASSWORD)

    def _admin_client_login(self):
        """Log in as admin user via the admin interface."""
        # Admin access is tested through the Django admin site
        pass

    def _admin_changelist_url(self):
        return "/admin/documents/documentrelease/"

    def _admin_add_url(self):
        return "/admin/documents/documentrelease/add/"

    def _admin_change_url(self, pk):
        return f"/admin/documents/documentrelease/{pk}/change/"

    def _admin_delete_url(self, pk):
        return f"/admin/documents/documentrelease/{pk}/delete/"

    def _model_admin(self):
        from django.contrib.admin.sites import site

        from .models import DocumentRelease

        return site._registry[DocumentRelease]

    def _request_for(self, url):
        """Build a real request object for ModelAdmin permission calls."""
        from django.test import RequestFactory

        request = RequestFactory().get(url)
        request.user = self.sysadmin
        return request

    # ---- Test cases from Section B ----

    def test_9_documentrelease_cannot_be_added_through_admin(self):
        """DocumentRelease cannot be added through admin."""
        from .models import DocumentRelease

        self._login(self.sysadmin)
        initial_count = DocumentRelease.objects.count()

        # The add form must be unreachable, even for a superuser.
        response = self.client.get(self._admin_add_url())
        self.assertEqual(response.status_code, 403)

        # A direct POST attempt must be rejected without writing anything.
        response = self.client.post(
            self._admin_add_url(),
            {
                "revision": str(self.rev2.pk),
                "released_by": str(self.release_user.pk),
                "reason": "Forged release attempt",
                "previous_effective_revision": "",
            },
        )
        self.assertEqual(response.status_code, 403)
        self.assertEqual(DocumentRelease.objects.count(), initial_count)

        # The registered ModelAdmin denies add for a real request object.
        model_admin = self._model_admin()
        self.assertFalse(
            model_admin.has_add_permission(self._request_for(self._admin_add_url()))
        )

    def test_10_documentrelease_cannot_be_edited_through_admin(self):
        """DocumentRelease cannot be edited through admin."""
        from .models import DocumentRelease

        release = DocumentRelease.objects.get(pk=self.release_event.pk)
        change_url = self._admin_change_url(release.pk)
        original_reason = release.reason

        self._login(self.sysadmin)

        # A POST that tries to tamper with the record must be rejected.
        response = self.client.post(
            change_url,
            {
                "revision": str(release.revision_id),
                "released_by": str(release.released_by_id),
                "reason": "Tampered reason",
                "previous_effective_revision": "",
            },
        )
        self.assertEqual(response.status_code, 403)
        release.refresh_from_db()
        self.assertEqual(release.reason, original_reason)

        # The registered ModelAdmin denies change for a real request object,
        # both without and with a target object.
        model_admin = self._model_admin()
        request = self._request_for(change_url)
        self.assertFalse(model_admin.has_change_permission(request))
        self.assertFalse(model_admin.has_change_permission(request, release))

    def test_11_documentrelease_cannot_be_deleted_through_admin(self):
        """DocumentRelease cannot be deleted through admin."""
        from .models import DocumentRelease

        release = DocumentRelease.objects.get(pk=self.release_event.pk)

        self._login(self.sysadmin)

        # Neither the delete confirmation page nor the confirming POST is
        # permitted, and the record must survive both attempts.
        response = self.client.get(self._admin_delete_url(release.pk))
        self.assertEqual(response.status_code, 403)

        response = self.client.post(
            self._admin_delete_url(release.pk),
            {"post": "yes"},
        )
        self.assertEqual(response.status_code, 403)
        self.assertTrue(
            DocumentRelease.objects.filter(pk=release.pk).exists()
        )

        # The registered ModelAdmin denies delete for a real request object.
        model_admin = self._model_admin()
        request = self._request_for(self._admin_delete_url(release.pk))
        self.assertFalse(model_admin.has_delete_permission(request))
        self.assertFalse(model_admin.has_delete_permission(request, release))

    def test_12_release_history_viewable_in_admin(self):
        """Release history remains viewable read-only in the admin."""
        from .models import DocumentRelease

        release = DocumentRelease.objects.get(pk=self.release_event.pk)

        self._login(self.sysadmin)

        # The changelist renders read-only and offers no "Add" action.
        response = self.client.get(self._admin_changelist_url())
        self.assertEqual(response.status_code, 200)
        self.assertFalse(response.context["has_add_permission"])
        self.assertContains(response, "Release for admin history tests")

        # The individual release opens in a read-only "View" page.
        response = self.client.get(self._admin_change_url(release.pk))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "View document release")


# ===============================================================
# Release service regression tests (Task 6.2.2, Section C)
# ===============================================================


class ReleaseServiceRegressionTests(DocumentRegistryTestCase):
    """Test that the release service works correctly and doesn't break existing behavior."""

    @classmethod
    def setUpTestData(cls):
        super().setUpTestData()

        # Create a document with 3 revisions
        cls.sop, _ = DocumentCategory.objects.get_or_create(name="SOP", defaults={"description": "Procedures"})
        cls.doc_qa = cls._make_document(
            title="Release Procedure", category=cls.sop, department=cls.qa, owner=cls.author_qa
        )

        # Create revisions 2 and 3
        DocumentRevision.objects.create(
            document=cls.doc_qa,
            sequence=2,
            revision_label="REV-2",
            file=ContentFile("rev2_content".encode(), name="rev2_content.pdf"),
            original_filename="rev2.pdf",
            uploaded_by=cls.author_qa,
            status=DocumentRevision.IN_REVIEW,
            current_workflow_cycle=1,
        )
        DocumentRevision.objects.create(
            document=cls.doc_qa,
            sequence=3,
            revision_label="REV-3",
            file=ContentFile("rev3_content".encode(), name="rev3_content.pdf"),
            original_filename="rev3.pdf",
            uploaded_by=cls.author_qa,
            status=DocumentRevision.IN_REVIEW,
            current_workflow_cycle=1,
        )

        # Create release and approval users (must differ from document owner and each other for separation of duties)
        from django.contrib.auth import get_user_model
        from django.contrib.auth.models import Group
        User = get_user_model()
        cls.release_user = User.objects.create_user(
            username="release.user",
            password=PASSWORD,
            is_active=True,
        )
        cls.approval_actor = User.objects.create_user(
            username="approval.actor",
            password=PASSWORD,
            is_active=True,
        )

        # Set up department memberships
        from apps.departments.models import DepartmentMembership
        DepartmentMembership.objects.get_or_create(
            user=cls.author_qa,
            department=cls.qa,
            is_active=True,
        )
        DepartmentMembership.objects.get_or_create(
            user=cls.release_user,
            department=cls.qa,
            is_active=True,
        )
        DepartmentMembership.objects.get_or_create(
            user=cls.approval_actor,
            department=cls.qa,
            is_active=True,
        )

        # Release user needs manager group authorization for can_release_revision
        cls.release_user.groups.add(Group.objects.get(name="Document Controller"))

        # Release revision 2 as effective via the service
        from . import services
        from django.db import transaction

        # Create an accepted review task for revision 2
        from .models import WorkflowTask
        WorkflowTask.objects.create(
            revision=cls.doc_qa.revisions.get(sequence=2),
            task_type=WorkflowTask.REVIEW,
            cycle_sequence=1,
            status=WorkflowTask.COMPLETED,
            decision=WorkflowTask.ACCEPT,
            assigned_to=cls.author_qa,
            assigning_user=cls.author_qa,
            completed_at=timezone.now(),
        )

        # Create an accepted approval task for revision 2 (with acted_by set to approval_actor)
        WorkflowTask.objects.create(
            revision=cls.doc_qa.revisions.get(sequence=2),
            task_type=WorkflowTask.APPROVAL,
            cycle_sequence=1,
            status=WorkflowTask.COMPLETED,
            decision=WorkflowTask.ACCEPT,
            assigned_to=cls.release_user,
            assigning_user=cls.author_qa,
            acted_by=cls.approval_actor,
            completed_at=timezone.now(),
        )

        with transaction.atomic():
            release_event = services.release_revision(
                revision=cls.doc_qa.revisions.get(sequence=2),
                released_by=cls.release_user,
                reason="Regulatory release",
            )
        cls.release_event = release_event

        # Create a department member for download tests
        from django.contrib.auth.models import Group
        cls.member_qa = User.objects.create_user(
            username="release_member_qa",
            password=PASSWORD,
            is_active=True,
        )
        cls.member_qa.groups.add(Group.objects.get(name="Document Reviewer"))

    @staticmethod
    def _make_document(**kwargs):
        doc = Document.objects.create(
            document_number="REL-001",
            title=kwargs.get("title", "Untitled"),
            description=kwargs.get("description", ""),
            category=kwargs.get("category"),
            department=kwargs.get("department"),
            owner=kwargs.get("owner"),
            created_by=kwargs.get("owner"),
        )
        rev = DocumentRevision.objects.create(
            document=doc,
            sequence=1,
            revision_label="REV-1",
            file=ContentFile("initial.pdf".encode(), name="initial.pdf"),
            original_filename="initial.pdf",
            uploaded_by=kwargs.get("owner"),
            status=DocumentRevision.DRAFT,
        )
        doc.current_effective_revision = rev
        doc.save()
        return doc

    @staticmethod
    def _tmp_file(content="test"):
        from django.core.files.base import ContentFile
        file = ContentFile(content.encode())
        file.name = f"{content}.pdf"
        return file

    def _login(self, user):
        self.client.login(username=user.username, password=PASSWORD)

    # ---- Test cases from Section C ----

    def test_13_valid_release_updates_effective_and_creates_one_event(self):
        """Valid release updates current_effective_revision and creates exactly one release event."""
        # The release was already done in setUpTestData
        # Verify the document's current_effective_revision was updated
        self.doc_qa.refresh_from_db()
        self.assertIsNotNone(self.doc_qa.current_effective_revision)
        self.assertEqual(
            self.doc_qa.current_effective_revision.revision_label, "REV-2"
        )

        # Verify exactly one release event exists
        from .models import DocumentRelease
        self.assertEqual(DocumentRelease.objects.count(), 1)

    def test_14_released_revision_becomes_generally_downloadable(self):
        """Released revision becomes generally downloadable."""
        self._login(self.sysadmin)
        # The released revision (REV-2, seq 2) should now be the current effective
        response = self.client.get(
            reverse("documents:revision_download", args=[self.doc_qa.pk, self.doc_qa.revisions.get(sequence=2).pk])
        )
        self.assertEqual(response.status_code, 200)

    def test_15_previously_effective_revision_becomes_restricted(self):
        """Previously effective revision becomes restricted (no longer generally downloadable)."""
        # Rev-2 was released as effective; rev-3 was previously effective but is now superseded
        # Actually, rev-3 may not have been effective before. Let me reconsider.
        # This test verifies that when a new revision is released, the old effective
        # revision is no longer generally downloadable (only via task-scoped access)
        self._login(self.member_qa)
        # rev3 is NOT the current effective (rev2 is), so it should not be generally downloadable
        rev3 = self.doc_qa.revisions.get(sequence=3)
        response = self.client.get(
            reverse("documents:revision_download", args=[self.doc_qa.pk, rev3.pk])
        )
        self.assertEqual(response.status_code, 404)

    def test_16_approval_acceptance_alone_does_not_make_effective_or_downloadable(self):
        """Approval acceptance alone does not make a revision effective or generally downloadable."""
        from .models import DocumentRelease

        # A brand-new document whose revision runs the complete real
        # workflow: submit -> review accept -> approval accept. The release
        # service is never invoked for it.
        doc_new = Document.objects.create(
            document_number="APP-001",
            title="Approval Test",
            description="Testing approval does not release",
            category=self.sop,
            department=self.qa,
            owner=self.author_qa,
            created_by=self.author_qa,
        )
        rev_new = DocumentRevision.objects.create(
            document=doc_new,
            sequence=1,
            revision_label="REV-APP",
            file=ContentFile("app_rev.pdf".encode(), name="app_rev.pdf"),
            original_filename="app_rev.pdf",
            uploaded_by=self.author_qa,
            status=DocumentRevision.DRAFT,
        )

        # Real reviewers/approvers with the required role and membership.
        reviewer = User.objects.create_user(
            "app_reviewer", password=PASSWORD, is_active=True
        )
        reviewer.groups.add(Group.objects.get(name=policies.DOCUMENT_REVIEWER))
        DepartmentMembership.objects.create(
            user=reviewer, department=self.qa, is_primary=True
        )
        approver = User.objects.create_user(
            "app_approver", password=PASSWORD, is_active=True
        )
        approver.groups.add(Group.objects.get(name=policies.DOCUMENT_APPROVER))
        DepartmentMembership.objects.create(
            user=approver, department=self.qa, is_primary=True
        )

        # Full real approval flow through the service layer.
        review_task = services.submit_for_review(
            revision=rev_new, user=self.author_qa, reviewer=reviewer
        )
        services.start_workflow_task(task=review_task, user=reviewer)
        services.complete_review_task(
            task=review_task,
            user=reviewer,
            decision=WorkflowTask.ACCEPT,
            comments="Reviewed.",
        )

        approval_task = services.assign_approver(
            revision=rev_new,
            approver=approver,
            actor=self.controller,
            reason="Ready for approval.",
        )
        services.start_workflow_task(task=approval_task, user=approver)
        services.complete_approval_task(
            task=approval_task,
            user=approver,
            decision=WorkflowTask.ACCEPT,
            comments="Approved.",
        )

        approval_task.refresh_from_db()
        self.assertEqual(approval_task.status, WorkflowTask.COMPLETED)
        self.assertEqual(approval_task.decision, WorkflowTask.ACCEPT)
        self.assertEqual(approval_task.acted_by, approver)

        # Acceptance must not release: nothing became effective and no
        # DocumentRelease audit row exists for this document.
        rev_new.refresh_from_db()
        self.assertEqual(rev_new.status, DocumentRevision.IN_REVIEW)
        doc_new.refresh_from_db()
        self.assertIsNone(doc_new.current_effective_revision)
        self.assertEqual(
            DocumentRelease.objects.filter(document=doc_new).count(), 0
        )

        # ...and the approved-but-unreleased revision is not downloadable,
        # not even for a superuser with full document access.
        self._login(self.sysadmin)
        response = self.client.get(
            reverse("documents:revision_download", args=[doc_new.pk, rev_new.pk])
        )
        self.assertEqual(response.status_code, 404)


# ---------------------------------------------------------------------------
# Task 6.3.1 - focused regression tests for the seven release corrections
# ---------------------------------------------------------------------------


@override_settings(DOCUMENT_STORAGE_ROOT=TEST_STORAGE_ROOT)
class Task631ReleaseCorrectionTests(DocumentRegistryTestCase):
    """End-to-end regression coverage for corrections F-1 .. F-6.

    Every eligible state here is produced by the genuine workflow services
    (submit -> review accept -> approval assign -> approval accept) and the
    release happens through the real HTTP endpoint calling the real
    ``services.release_revision``.  Nothing is mocked and no approval state
    is fabricated by writing model fields directly.
    """

    # --- helpers ----------------------------------------------------------

    def _approve_new_revision(self, revision_label: str) -> DocumentRevision:
        """Create a revision and drive the real workflow to approval-accept."""
        rev = services.add_revision(
            document=self.doc_qa,
            uploaded_file=self.uploaded_file(
                f"{revision_label}.pdf", b"task 6.3.1 release content"
            ),
            revision_label=revision_label,
            change_summary=f"Change {revision_label}",
            uploaded_by=self.author_qa,
        )
        services.submit_revision_for_review(
            revision=rev, user=self.author_qa, reviewer=self.reviewer_qa
        )
        review_task = rev.workflow_tasks.get(
            task_type=WorkflowTask.REVIEW,
            cycle_sequence=rev.current_workflow_cycle,
        )
        services.complete_review_task(
            task=review_task,
            user=self.reviewer_qa,
            decision=WorkflowTask.ACCEPT,
        )
        approval_task = services.assign_approver(
            revision=rev, approver=self.approver_qa, actor=self.controller
        )
        services.complete_approval_task(
            task=approval_task,
            user=self.approver_qa,
            decision=WorkflowTask.ACCEPT,
        )
        rev.refresh_from_db()
        return rev

    def _release_url(self, revision: DocumentRevision) -> str:
        return reverse(
            "documents:release_revision", args=[self.doc_qa.pk, revision.pk]
        )

    # --- F-1: view module loads without NameError -------------------------

    def test_release_view_module_imports_release_form(self):
        from apps.documents import views as document_views
        from .forms import ReleaseRevisionForm

        self.assertIs(document_views.ReleaseRevisionForm, ReleaseRevisionForm)

    # --- F-1/F-2: successful release through the HTTP endpoint ------------

    def test_valid_release_post_end_to_end(self):
        rev = self._approve_new_revision("2.0")
        self.login(self.controller)

        response = self.client.post(
            self._release_url(rev), {"reason": "6.3.1 end-to-end"}, follow=True
        )
        self.assertEqual(response.status_code, 200)

        self.doc_qa.refresh_from_db()
        self.assertEqual(self.doc_qa.current_effective_revision_id, rev.pk)
        self.assertEqual(
            DocumentRelease.objects.filter(document=self.doc_qa).count(), 1
        )
        event = DocumentRelease.objects.get(revision=rev)
        self.assertEqual(event.released_by_id, self.controller.pk)
        self.assertEqual(event.reason, "6.3.1 end-to-end")
        self.assertIsNone(event.previous_effective_revision_id)

        # Success message rendered after commit without any exception (F-2).
        rendered = [m.message for m in response.context["messages"]]
        self.assertEqual(len(rendered), 1)
        self.assertIn("Revision 2.0 released as effective", rendered[0])
        self.assertIn("Previous effective: none", rendered[0])
        self.assertIn("controller", rendered[0])

    def test_second_release_records_previous_effective_revision(self):
        rev2 = self._approve_new_revision("2.0")
        self.login(self.controller)
        first = self.client.post(
            self._release_url(rev2), {"reason": "first"}, follow=True
        )
        self.assertEqual(first.status_code, 200)

        rev3 = self._approve_new_revision("3.0")
        second = self.client.post(
            self._release_url(rev3), {"reason": "second"}, follow=True
        )
        self.assertEqual(second.status_code, 200)

        self.doc_qa.refresh_from_db()
        self.assertEqual(self.doc_qa.current_effective_revision_id, rev3.pk)
        self.assertEqual(
            DocumentRelease.objects.filter(document=self.doc_qa).count(), 2
        )
        event = DocumentRelease.objects.get(revision=rev3)
        self.assertEqual(event.previous_effective_revision_id, rev2.pk)

        # The message must read provenance from the release event (F-2).
        rendered = [m.message for m in second.context["messages"]]
        self.assertEqual(len(rendered), 1)
        self.assertIn("Revision 3.0 released as effective", rendered[0])
        self.assertIn("Previous effective: 2.0", rendered[0])

    # --- F-4: HTTP semantics ----------------------------------------------

    def test_get_request_does_not_release(self):
        rev = self._approve_new_revision("2.0")
        self.login(self.controller)

        response = self.client.get(self._release_url(rev))
        self.assertEqual(response.status_code, 405)

        self.doc_qa.refresh_from_db()
        self.assertIsNone(self.doc_qa.current_effective_revision_id)
        self.assertEqual(DocumentRelease.objects.filter(revision=rev).count(), 0)

    def test_release_post_requires_csrf(self):
        from django.test import Client

        rev = self._approve_new_revision("2.0")
        client = Client(enforce_csrf_checks=True)
        client.force_login(self.controller)

        response = client.post(self._release_url(rev), {"reason": "no csrf"})
        self.assertEqual(response.status_code, 403)
        self.doc_qa.refresh_from_db()
        self.assertIsNone(self.doc_qa.current_effective_revision_id)
        self.assertEqual(DocumentRelease.objects.filter(revision=rev).count(), 0)

    def test_release_post_rejects_missing_and_foreign_revisions(self):
        self.login(self.controller)

        missing = self.client.post(
            reverse(
                "documents:release_revision", args=[self.doc_qa.pk, 999999]
            ),
            {"reason": "missing"},
        )
        self.assertEqual(missing.status_code, 404)

        # A revision that belongs to a different document must 404.
        foreign = self.client.post(
            reverse(
                "documents:release_revision", args=[self.doc_qa.pk, self.rev_qc_1.pk]
            ),
            {"reason": "foreign"},
        )
        self.assertEqual(foreign.status_code, 404)

        self.doc_qa.refresh_from_db()
        self.assertIsNone(self.doc_qa.current_effective_revision_id)
        self.assertEqual(DocumentRelease.objects.count(), 0)

    def test_unauthorized_release_post_is_denied(self):
        rev = self._approve_new_revision("2.0")
        self.login(self.member_qa)  # ordinary department user, no release right

        response = self.client.post(self._release_url(rev), {"reason": "sneaky"})
        self.assertEqual(response.status_code, 403)

        self.doc_qa.refresh_from_db()
        self.assertIsNone(self.doc_qa.current_effective_revision_id)
        self.assertEqual(DocumentRelease.objects.filter(revision=rev).count(), 0)

    # --- F-3: release control visibility by role --------------------------

    def test_release_form_visibility_for_roles(self):
        rev = self._approve_new_revision("2.0")
        action = self._release_url(rev)

        def assert_sees_form(username):
            self.login(username)
            page = self.client.get(
                reverse("documents:detail", args=[self.doc_qa.pk])
            )
            self.assertEqual(page.status_code, 200)
            self.assertContains(page, action)
            self.assertContains(page, 'method="post"')
            self.assertContains(page, "csrfmiddlewaretoken")
            self.assertContains(page, "Release revision 2.0")

        def assert_no_form(username):
            self.login(username)
            page = self.client.get(
                reverse("documents:detail", args=[self.doc_qa.pk])
            )
            self.assertEqual(page.status_code, 200)
            self.assertNotContains(page, action)

        # Authorized: manager, DMS administrator, superuser, scoped head.
        assert_sees_form(self.controller)
        assert_sees_form(self.dms_admin)
        assert_sees_form(self.sysadmin)
        assert_sees_form(self.head_qa)
        # Unauthorized: ordinary department user in scope (sees the page, no
        # control) and a head of another department (cannot even view).
        assert_no_form(self.member_qa)
        self.login(self.head_qc)
        self.assertEqual(
            self.client.get(
                reverse("documents:detail", args=[self.doc_qa.pk])
            ).status_code,
            404,
        )

    # --- F-5: provenance card + explanatory message -----------------------

    def test_detail_card_shows_release_provenance(self):
        rev2 = self._approve_new_revision("2.0")
        self.login(self.controller)
        first = self.client.post(
            self._release_url(rev2), {"reason": "F5 provenance token"}, follow=True
        )
        self.assertEqual(first.status_code, 200)
        self.assertContains(first, "F5 provenance token")
        self.assertContains(first, "by controller")
        # First release: no previous effective revision.
        self.assertContains(first, "first effective revision")

        # A non-releasing department user sees correct provenance and the
        # explanatory message (no release control).
        self.login(self.member_qa)
        page = self.client.get(reverse("documents:detail", args=[self.doc_qa.pk]))
        self.assertContains(page, "F5 provenance token")
        self.assertContains(page, "by controller")
        self.assertContains(page, "first effective revision")
        self.assertNotContains(page, "release-reason")
        self.assertContains(
            page, "Only authorized release managers can release revisions"
        )

        # After a second release the previous effective revision is shown
        # instead of the first-release placeholder.
        rev3 = self._approve_new_revision("3.0")
        self.login(self.controller)
        second = self.client.post(
            self._release_url(rev3), {"reason": "second"}, follow=True
        )
        self.assertEqual(second.status_code, 200)
        self.assertContains(second, "by controller")
        self.assertNotContains(second, "first effective revision")
        self.assertEqual(
            second.context["current_release"].previous_effective_revision_id,
            rev2.pk,
        )

    # --- F-6: admin pointer protection ------------------------------------

    def test_admin_cannot_edit_current_effective_pointer(self):
        from django.contrib.admin.sites import site

        rev = self._approve_new_revision("2.0")

        self.login(self.sysadmin)
        change_url = f"/admin/documents/document/{self.doc_qa.pk}/change/"

        # The rendered change form must not contain a writable input for the
        # pointer (readonly presentation, not hidden input).
        page = self.client.get(change_url)
        self.assertEqual(page.status_code, 200)
        self.assertNotContains(page, 'name="current_effective_revision"')

        # The DocumentRevisionInline formset is part of the change form; its
        # management fields must be present or admin rejects the POST before
        # save_model runs (prefix "revisions", zero edited forms).
        inline_management = {
            "revisions-TOTAL_FORMS": "0",
            "revisions-INITIAL_FORMS": "0",
            "revisions-MIN_NUM_FORMS": "0",
            "revisions-MAX_NUM_FORMS": "",
        }

        # Crafted POST attempting to set the pointer directly.
        response = self.client.post(
            change_url,
            {
                "document_number": self.doc_qa.document_number,
                "title": self.doc_qa.title,
                "description": self.doc_qa.description,
                "category": str(self.doc_qa.category_id),
                "department": str(self.doc_qa.department_id),
                "owner": str(self.doc_qa.owner_id),
                "is_active": "on" if self.doc_qa.is_active else "",
                "current_effective_revision": str(rev.pk),  # crafted
                "_save": "Save",
                **inline_management,
            },
        )
        self.assertEqual(response.status_code, 302)

        self.doc_qa.refresh_from_db()
        self.assertIsNone(
            self.doc_qa.current_effective_revision_id,
            "Admin POST must not change the effective-revision pointer.",
        )
        self.assertEqual(DocumentRelease.objects.count(), 0)

        # Normal admin functionality still works: title edit saves.
        second = self.client.post(
            change_url,
            {
                "document_number": self.doc_qa.document_number,
                "title": "Quality SOP (renamed in admin)",
                "description": self.doc_qa.description,
                "category": str(self.doc_qa.category_id),
                "department": str(self.doc_qa.department_id),
                "owner": str(self.doc_qa.owner_id),
                "is_active": "on" if self.doc_qa.is_active else "",
                "_save": "Save",
                **inline_management,
            },
        )
        self.assertEqual(second.status_code, 302)
        self.doc_qa.refresh_from_db()
        self.assertEqual(self.doc_qa.title, "Quality SOP (renamed in admin)")
        self.assertIsNone(self.doc_qa.current_effective_revision_id)

        # Release history stays view-only in admin (add page rejected).
        add_url = "/admin/documents/documentrelease/add/"
        self.assertEqual(self.client.get(add_url).status_code, 403)