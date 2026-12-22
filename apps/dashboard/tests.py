import tempfile

from django.contrib.auth import get_user_model
from django.core.files.uploadedfile import SimpleUploadedFile
from django.db import connection
from django.test import TestCase, override_settings
from django.test.utils import CaptureQueriesContext
from django.urls import reverse
from django.utils import timezone

from apps.departments.models import Department, DepartmentMembership
from apps.documents.models import (
    Document,
    DocumentCategory,
    DocumentRevision,
    WorkflowTask,
)

User = get_user_model()

PASSWORD = "Str0ng-Passphrase-2026"

DASHBOARD_TEST_STORAGE_ROOT = tempfile.mkdtemp(
    prefix="dms_dashboard_tests_"
)


class DashboardAccessTests(TestCase):
    def test_anonymous_user_is_redirected_to_login(self):
        response = self.client.get(reverse("dashboard:index"))

        expected = f"{reverse('accounts:login')}?next={reverse('dashboard:index')}"
        self.assertRedirects(response, expected)

    def test_dashboard_renders_for_authenticated_user(self):
        user = User.objects.create_user(
            username="qa.officer",
            password=PASSWORD,
            first_name="Asha",
            last_name="Rai",
            job_title="QA Officer",
        )
        self.client.force_login(user)

        response = self.client.get(reverse("dashboard:index"))

        self.assertEqual(response.status_code, 200)
        self.assertTemplateUsed(response, "dashboard/index.html")
        self.assertTemplateUsed(response, "base.html")
        self.assertContains(response, "PharmaDMS")
        self.assertContains(response, "Registered documents")
        self.assertContains(response, "No documents registered")

    def test_document_statistics_are_zero_without_documents(self):
        self.client.force_login(
            User.objects.create_user(username="qa.officer", password=PASSWORD)
        )

        response = self.client.get(reverse("dashboard:index"))

        document_stats = [
            stat for stat in response.context["stats"] if stat["key"] != "users"
        ]
        self.assertTrue(document_stats)
        for stat in document_stats:
            self.assertEqual(stat["value"], 0)

    def test_active_user_count_reflects_reality(self):
        User.objects.create_user(username="active.one", password=PASSWORD)
        User.objects.create_user(username="active.two", password=PASSWORD)
        User.objects.create_user(
            username="inactive.one", password=PASSWORD, is_active=False
        )

        self.client.force_login(User.objects.get(username="active.one"))
        response = self.client.get(reverse("dashboard:index"))

        user_stat = next(
            stat for stat in response.context["stats"] if stat["key"] == "users"
        )
        self.assertEqual(user_stat["value"], 2)

    def test_dashboard_does_not_show_admin_link_for_regular_users(self):
        self.client.force_login(
            User.objects.create_user(username="employee", password=PASSWORD)
        )

        response = self.client.get(reverse("dashboard:index"))

        self.assertNotContains(response, reverse("admin:index"))


@override_settings(DOCUMENT_STORAGE_ROOT=DASHBOARD_TEST_STORAGE_ROOT)
class DashboardWorkflowStatsTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.qa = Department.objects.create(name="Dashboard QA", code="DQA")
        cls.qc = Department.objects.create(name="Dashboard QC", code="DQC")
        category, _ = DocumentCategory.objects.get_or_create(name="SOP")

        cls.author = User.objects.create_user(
            username="dash.author", password=None
        )
        cls.reviewer = User.objects.create_user(
            username="dash.reviewer", password=None
        )
        cls.other_reviewer = User.objects.create_user(
            username="dash.other.reviewer", password=None
        )
        cls.outsider = User.objects.create_user(
            username="dash.outsider", password=None
        )
        for user in (cls.author, cls.reviewer, cls.other_reviewer):
            DepartmentMembership.objects.create(
                user=user, department=cls.qa, is_primary=True
            )
        DepartmentMembership.objects.create(
            user=cls.outsider, department=cls.qc, is_primary=True
        )

        cls.document = Document.objects.create(
            document_number="DASH-001",
            title="Dashboard workflow document",
            category=category,
            department=cls.qa,
            owner=cls.author,
            created_by=cls.author,
        )
        cls.revisions = []
        for sequence in range(1, 6):
            cls.revisions.append(
                DocumentRevision.objects.create(
                    document=cls.document,
                    sequence=sequence,
                    revision_label=f"{sequence}.0",
                    file=SimpleUploadedFile(
                        f"dash-{sequence}.pdf",
                        b"dashboard revision",
                        content_type="application/pdf",
                    ),
                    change_summary="Dashboard test.",
                    uploaded_by=cls.author,
                    status=DocumentRevision.IN_REVIEW,
                    current_workflow_cycle=1,
                )
            )

        def make_task(
            revision,
            *,
            task_type=WorkflowTask.REVIEW,
            assigned_to=None,
            status=WorkflowTask.PENDING,
            **extra,
        ):
            return WorkflowTask.objects.create(
                revision=revision,
                task_type=task_type,
                assigned_to=assigned_to or cls.reviewer,
                assigning_user=cls.author,
                cycle_sequence=1,
                status=status,
                **extra,
            )

        # One active review and one active approval for the signed-in reviewer.
        make_task(cls.revisions[0], task_type=WorkflowTask.REVIEW)
        make_task(cls.revisions[1], task_type=WorkflowTask.APPROVAL)
        # Assigned to someone who cannot view the document: must not be counted.
        make_task(
            cls.revisions[2],
            task_type=WorkflowTask.APPROVAL,
            assigned_to=cls.outsider,
        )
        # Closed task: must not count as awaiting decision.
        make_task(
            cls.revisions[3],
            task_type=WorkflowTask.REVIEW,
            status=WorkflowTask.COMPLETED,
            decision=WorkflowTask.ACCEPT,
            completed_at=timezone.now(),
            acted_by=cls.reviewer,
        )
        # Assigned to another user: must not count for the signed-in reviewer.
        make_task(
            cls.revisions[4],
            task_type=WorkflowTask.REVIEW,
            assigned_to=cls.other_reviewer,
        )

    def _stat(self, response, key):
        return next(
            stat
            for stat in response.context["stats"]
            if stat["key"] == key
        )

    def test_dashboard_counts_only_current_users_active_visible_tasks(self):
        self.client.force_login(self.reviewer)
        response = self.client.get(reverse("dashboard:index"))
        self.assertEqual(response.status_code, 200)
        self.assertEqual(self._stat(response, "reviews")["value"], 1)
        self.assertEqual(self._stat(response, "approvals")["value"], 1)
        self.assertEqual(response.context["review_task_count"], 1)
        self.assertEqual(response.context["approval_task_count"], 1)
        self.assertContains(response, reverse("documents:review_task_list"))
        self.assertContains(response, reverse("documents:approval_task_list"))

    def test_dashboard_does_not_count_inaccessible_or_other_users_tasks(self):
        self.client.force_login(self.outsider)
        response = self.client.get(reverse("dashboard:index"))
        self.assertEqual(self._stat(response, "reviews")["value"], 0)
        self.assertEqual(self._stat(response, "approvals")["value"], 0)

        self.client.force_login(self.other_reviewer)
        response = self.client.get(reverse("dashboard:index"))
        self.assertEqual(self._stat(response, "reviews")["value"], 1)
        self.assertEqual(self._stat(response, "approvals")["value"], 0)

    def test_dashboard_excludes_stale_and_non_review_tasks_and_scopes_documents(
        self,
    ):
        stale_revision = DocumentRevision.objects.create(
            document=self.document,
            sequence=10,
            revision_label="10.0",
            file=SimpleUploadedFile(
                "dash-10.pdf",
                b"dashboard revision",
                content_type="application/pdf",
            ),
            change_summary="Stale cycle test.",
            uploaded_by=self.author,
            status=DocumentRevision.IN_REVIEW,
            current_workflow_cycle=2,
        )
        WorkflowTask.objects.create(
            revision=stale_revision,
            task_type=WorkflowTask.REVIEW,
            assigned_to=self.reviewer,
            assigning_user=self.author,
            cycle_sequence=1,
            status=WorkflowTask.PENDING,
        )
        draft_revision = DocumentRevision.objects.create(
            document=self.document,
            sequence=11,
            revision_label="11.0",
            file=SimpleUploadedFile(
                "dash-11.pdf",
                b"dashboard revision",
                content_type="application/pdf",
            ),
            change_summary="Draft revision test.",
            uploaded_by=self.author,
            status=DocumentRevision.DRAFT,
            current_workflow_cycle=1,
        )
        WorkflowTask.objects.create(
            revision=draft_revision,
            task_type=WorkflowTask.REVIEW,
            assigned_to=self.reviewer,
            assigning_user=self.author,
            cycle_sequence=1,
            status=WorkflowTask.PENDING,
        )

        self.client.force_login(self.reviewer)
        response = self.client.get(reverse("dashboard:index"))
        self.assertEqual(self._stat(response, "reviews")["value"], 1)
        self.assertEqual(self._stat(response, "approvals")["value"], 1)
        self.assertEqual(self._stat(response, "documents")["value"], 1)

        # The outsider sees neither the QA document nor its global count.
        self.assertEqual(Document.objects.count(), 1)
        self.client.force_login(self.outsider)
        response = self.client.get(reverse("dashboard:index"))
        self.assertEqual(self._stat(response, "reviews")["value"], 0)
        self.assertEqual(self._stat(response, "approvals")["value"], 0)
        self.assertEqual(self._stat(response, "documents")["value"], 0)

    def test_dashboard_task_counts_do_not_scale_queries_with_task_count(self):
        self.client.force_login(self.reviewer)
        with CaptureQueriesContext(connection) as first:
            response = self.client.get(reverse("dashboard:index"))
            self.assertEqual(response.status_code, 200)
        initial_query_count = len(first)

        # Add several more assigned tasks; the dashboard count query must stay
        # constant (no per-task queries / no N+1).
        for number in range(6, 10):
            revision = DocumentRevision.objects.create(
                document=self.document,
                sequence=number,
                revision_label=f"{number}.0",
                file=SimpleUploadedFile(
                    f"dash-{number}.pdf",
                    b"dashboard revision",
                    content_type="application/pdf",
                ),
                change_summary="Extra dashboard test.",
                uploaded_by=self.author,
                status=DocumentRevision.IN_REVIEW,
                current_workflow_cycle=1,
            )
            WorkflowTask.objects.create(
                revision=revision,
                task_type=WorkflowTask.REVIEW,
                assigned_to=self.reviewer,
                assigning_user=self.author,
                cycle_sequence=1,
                status=WorkflowTask.PENDING,
            )

        with CaptureQueriesContext(connection) as second:
            response = self.client.get(reverse("dashboard:index"))
            self.assertEqual(response.status_code, 200)
        self.assertEqual(
            self._stat(response, "reviews")["value"], 5
        )
        self.assertEqual(len(second), initial_query_count)
