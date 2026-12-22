"""View, form and UI integration tests for the review/approval workflow.

These tests exercise the thin view layer and forms introduced in Task 5.2.3:
submission with a mandatory reviewer, reviewer/approver task inboxes and
decisions, assignment/reassignment screens, document workflow history, and
server-side authorization/CSRF boundaries.
"""

from __future__ import annotations

from django.contrib.auth import get_user_model
from django.contrib.auth.models import Group
from django.test import Client, override_settings
from django.urls import reverse

from apps.departments.models import DepartmentMembership

from . import services
from .forms import (
    ApprovalDecisionForm,
    ReviewDecisionForm,
    RevisionSubmitForReviewForm,
    WorkflowAssignmentForm,
    WorkflowReassignmentForm,
)
from .models import DocumentRevision, LifecycleHistory, WorkflowTask
from .tests import TEST_STORAGE_ROOT, DocumentRegistryTestCase

User = get_user_model()


@override_settings(DOCUMENT_STORAGE_ROOT=TEST_STORAGE_ROOT)
class WorkflowUIViewTests(DocumentRegistryTestCase):
    """End-to-end view tests for the review and approval workflow UI."""

    def setUp(self):
        super().setUp()
        self.draft = DocumentRevision.objects.create(
            document=self.doc_qa,
            sequence=2,
            revision_label="2.0",
            file=self.uploaded_file("draft.pdf", b"draft content"),
            change_summary="Draft change summary for review.",
            uploaded_by=self.author_qa,
            status=DocumentRevision.DRAFT,
        )

    # -- helpers ---------------------------------------------------------
    def url_submit(self, revision=None):
        revision = revision or self.draft
        return reverse(
            "documents:revision_submit_for_review",
            args=[revision.document_id, revision.pk],
        )

    def url_withdraw(self, revision=None):
        revision = revision or self.draft
        return reverse(
            "documents:revision_withdraw_from_review",
            args=[revision.document_id, revision.pk],
        )

    def url_assign_reviewer(self, revision=None):
        revision = revision or self.draft
        return reverse(
            "documents:revision_assign_reviewer",
            args=[revision.document_id, revision.pk],
        )

    def url_assign_approver(self, revision=None):
        revision = revision or self.draft
        return reverse(
            "documents:revision_assign_approver",
            args=[revision.document_id, revision.pk],
        )

    def url_reassign(self, task):
        return reverse(
            "documents:workflow_task_reassign",
            args=[task.revision.document_id, task.pk],
        )

    def fresh(self, revision=None):
        revision = revision or self.draft
        revision.refresh_from_db()
        return revision

    def submit_via_service(self, *, reviewer=None, revision=None, user=None):
        return services.submit_revision_for_review(
            revision=revision or self.draft,
            user=user or self.author_qa,
            reviewer=reviewer or self.reviewer_qa,
        )

    def accepted_review_via_service(
        self, *, reviewer=None, comments="Review accepted."
    ):
        reviewer = reviewer or self.reviewer_qa
        task = self.submit_via_service(reviewer=reviewer)
        services.complete_review_task(
            task=task,
            user=reviewer,
            decision=WorkflowTask.ACCEPT,
            comments=comments,
        )
        return task

    def assign_approver_via_service(
        self, *, approver=None, actor=None, reason="Approval needed."
    ):
        return services.assign_approver(
            revision=self.fresh(),
            approver=approver or self.approver_qa,
            actor=actor or self.controller,
            reason=reason,
        )

    def add_draft_revision(self, *, sequence, label, summary="Another draft."):
        return DocumentRevision.objects.create(
            document=self.doc_qa,
            sequence=sequence,
            revision_label=label,
            file=self.uploaded_file(f"draft-{label}.pdf", b"another draft"),
            change_summary=summary,
            uploaded_by=self.author_qa,
            status=DocumentRevision.DRAFT,
        )

    def make_in_review_without_task(self):
        DocumentRevision.objects.filter(pk=self.draft.pk).update(
            status=DocumentRevision.IN_REVIEW,
            current_workflow_cycle=1,
        )
        return self.fresh()

    def add_inactive_reviewer(self):
        user = User.objects.create_user(
            username="inactive.reviewer", password=None, is_active=False
        )
        user.groups.add(Group.objects.get(name="Document Reviewer"))
        DepartmentMembership.objects.create(
            user=user, department=self.qa, is_primary=True
        )
        return user

    # -- submission ------------------------------------------------------
    def test_submission_get_lists_only_eligible_active_reviewers(self):
        inactive_reviewer = self.add_inactive_reviewer()
        self.login(self.author_qa)
        response = self.client.get(self.url_submit())
        self.assertEqual(response.status_code, 200)
        form = response.context["form"]
        choices = set(form.fields["reviewer"].queryset)
        self.assertIn(self.reviewer_qa, choices)
        self.assertIn(self.reviewer_qa2, choices)
        # Out-of-department reviewers are not offered to a department author.
        self.assertNotIn(self.reviewer_qc, choices)
        self.assertNotIn(self.member_qa, choices)
        self.assertNotIn(self.approver_qa, choices)
        self.assertNotIn(inactive_reviewer, choices)
        self.assertNotIn(self.author_qa, choices)
        self.assertEqual(
            set(form.fields), {"reviewer", "assignment_reason"}
        )
        self.assertNotIn("acted_by", form.fields)
        self.assertNotIn("assigning_user", form.fields)
        self.assertNotIn("status", form.fields)

    def test_submission_form_excludes_author_even_with_reviewer_role(self):
        self.author_qa.groups.add(
            Group.objects.get(name="Document Reviewer")
        )
        self.login(self.author_qa)
        response = self.client.get(self.url_submit())
        choices = set(response.context["form"].fields["reviewer"].queryset)
        self.assertNotIn(self.author_qa, choices)
        self.assertIn(self.reviewer_qa, choices)

    def test_submission_post_creates_review_task_and_success_message(self):
        self.login(self.author_qa)
        response = self.client.post(
            self.url_submit(),
            {
                "reviewer": self.reviewer_qa.pk,
                "assignment_reason": "Please review section 2.",
            },
            follow=True,
        )
        self.assertEqual(response.status_code, 200)
        self.assertRedirects(
            response,
            reverse("documents:detail", args=[self.doc_qa.pk]),
        )
        draft = self.fresh()
        self.assertEqual(draft.status, DocumentRevision.IN_REVIEW)
        self.assertEqual(draft.current_workflow_cycle, 1)
        history = draft.lifecycle_history.get()
        self.assertEqual(history.action, LifecycleHistory.REVIEW_SUBMITTED)
        self.assertEqual(history.acted_by, self.author_qa)
        task = WorkflowTask.objects.get(revision=draft)
        self.assertEqual(task.task_type, WorkflowTask.REVIEW)
        self.assertEqual(task.assigned_to, self.reviewer_qa)
        self.assertEqual(task.assigning_user, self.author_qa)
        self.assertEqual(task.assignment_reason, "Please review section 2.")
        self.assertEqual(task.cycle_sequence, 1)
        self.assertEqual(task.status, WorkflowTask.PENDING)
        self.assertContains(response, "submitted for review")
        self.assertContains(response, "cycle 1")
        self.assertContains(response, self.reviewer_qa.username)
        self.assertContains(response, "Current cycle: 1")

    def test_submission_invalid_preserves_input_and_errors(self):
        self.login(self.author_qa)
        response = self.client.post(
            self.url_submit(),
            {"reviewer": "", "assignment_reason": "Keep this note"},
        )
        self.assertEqual(response.status_code, 200)
        form = response.context["form"]
        self.assertIn("reviewer", form.errors)
        self.assertEqual(
            form.data.get("assignment_reason"), "Keep this note"
        )
        self.assertContains(response, "Keep this note")
        draft = self.fresh()
        self.assertEqual(draft.status, DocumentRevision.DRAFT)
        self.assertEqual(draft.current_workflow_cycle, 0)
        self.assertFalse(WorkflowTask.objects.exists())
        self.assertFalse(draft.lifecycle_history.exists())

    def test_submission_rejects_ineligible_reviewer_without_changes(self):
        self.login(self.author_qa)
        for reviewer in (self.member_qa, self.reviewer_qc, self.approver_qa):
            with self.subTest(reviewer=reviewer.username):
                response = self.client.post(
                    self.url_submit(),
                    {"reviewer": reviewer.pk, "assignment_reason": "Note"},
                )
                self.assertEqual(response.status_code, 200)
                self.assertIn("reviewer", response.context["form"].errors)
                draft = self.fresh()
                self.assertEqual(draft.status, DocumentRevision.DRAFT)
                self.assertEqual(draft.current_workflow_cycle, 0)
                self.assertFalse(WorkflowTask.objects.exists())
                self.assertFalse(draft.lifecycle_history.exists())

    def test_submission_rejects_author_as_reviewer_even_with_role(self):
        self.author_qa.groups.add(
            Group.objects.get(name="Document Reviewer")
        )
        self.login(self.author_qa)
        response = self.client.post(
            self.url_submit(), {"reviewer": self.author_qa.pk}
        )
        self.assertEqual(response.status_code, 200)
        self.assertIn("reviewer", response.context["form"].errors)
        self.assertEqual(self.fresh().status, DocumentRevision.DRAFT)
        self.assertFalse(WorkflowTask.objects.exists())

    def test_submission_duplicate_returns_400_without_second_task(self):
        self.login(self.author_qa)
        first = self.client.post(
            self.url_submit(), {"reviewer": self.reviewer_qa.pk}
        )
        self.assertEqual(first.status_code, 302)
        second = self.client.post(
            self.url_submit(), {"reviewer": self.reviewer_qa2.pk}
        )
        self.assertEqual(second.status_code, 400)
        draft = self.fresh()
        self.assertEqual(draft.current_workflow_cycle, 1)
        self.assertEqual(draft.lifecycle_history.count(), 1)
        self.assertEqual(WorkflowTask.objects.filter(revision=draft).count(), 1)
        self.assertEqual(
            WorkflowTask.objects.get(revision=draft).assigned_to,
            self.reviewer_qa,
        )

    def test_submission_get_rejects_non_draft_revision(self):
        task = self.submit_via_service()
        self.login(self.author_qa)
        response = self.client.get(self.url_submit())
        self.assertEqual(response.status_code, 400)
        self.assertContains(
            response, "not in DRAFT", status_code=400
        )
        draft = self.fresh()
        self.assertEqual(draft.current_workflow_cycle, 1)
        self.assertEqual(
            WorkflowTask.objects.filter(revision=draft).count(), 1
        )
        task.refresh_from_db()
        self.assertEqual(task.status, WorkflowTask.PENDING)

    def test_withdraw_get_does_not_change_state(self):
        task = self.submit_via_service()
        self.login(self.author_qa)
        response = self.client.get(self.url_withdraw())
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "csrfmiddlewaretoken")
        draft = self.fresh()
        self.assertEqual(draft.status, DocumentRevision.IN_REVIEW)
        task.refresh_from_db()
        self.assertEqual(task.status, WorkflowTask.PENDING)
        self.assertEqual(draft.lifecycle_history.count(), 1)

        post_response = self.client.post(
            self.url_withdraw(), {"reason": "Scope adjusted."}
        )
        self.assertEqual(post_response.status_code, 302)
        self.assertEqual(self.fresh().status, DocumentRevision.DRAFT)
        task.refresh_from_db()
        self.assertEqual(task.status, WorkflowTask.CANCELLED)

    def test_submission_authorization_and_existence_protection(self):
        # Same-department ordinary member: visible document, but may not submit.
        self.login(self.member_qa)
        response = self.client.post(
            self.url_submit(), {"reviewer": self.reviewer_qa.pk}
        )
        self.assertEqual(response.status_code, 403)
        self.assertEqual(self.fresh().status, DocumentRevision.DRAFT)
        self.assertFalse(WorkflowTask.objects.exists())

        # User without document access gets 404 (identifiers are not leaked).
        self.login(self.member_qc)
        response = self.client.post(
            self.url_submit(), {"reviewer": self.reviewer_qa.pk}
        )
        self.assertEqual(response.status_code, 404)
        self.assertEqual(self.fresh().status, DocumentRevision.DRAFT)
        self.assertFalse(WorkflowTask.objects.exists())

    def test_submission_get_does_not_change_state(self):
        self.login(self.author_qa)
        response = self.client.get(self.url_submit())
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "csrfmiddlewaretoken")
        draft = self.fresh()
        self.assertEqual(draft.status, DocumentRevision.DRAFT)
        self.assertEqual(draft.current_workflow_cycle, 0)
        self.assertFalse(WorkflowTask.objects.exists())
        self.assertFalse(draft.lifecycle_history.exists())

    def test_submission_requires_csrf_token(self):
        client = Client(enforce_csrf_checks=True)
        client.force_login(self.author_qa)
        response = client.post(
            self.url_submit(), {"reviewer": self.reviewer_qa.pk}
        )
        self.assertEqual(response.status_code, 403)
        draft = self.fresh()
        self.assertEqual(draft.status, DocumentRevision.DRAFT)
        self.assertEqual(draft.current_workflow_cycle, 0)
        self.assertFalse(WorkflowTask.objects.exists())

    # -- detail and history ---------------------------------------------
    def test_detail_shows_current_and_historical_workflow_information(self):
        cycle1 = self.submit_via_service()
        services.complete_review_task(
            task=cycle1,
            user=self.reviewer_qa,
            decision=WorkflowTask.REQUEST_CHANGES,
            comments="Fix section 3 before resubmission.",
        )
        cycle2 = self.submit_via_service()
        services.complete_review_task(
            task=cycle2,
            user=self.reviewer_qa,
            decision=WorkflowTask.ACCEPT,
            comments="Cycle two review accepted.",
        )
        approval = self.assign_approver_via_service(
            reason="Approval needed for cycle two."
        )
        self.login(self.controller)
        response = self.client.get(self.doc_qa.get_absolute_url())
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Revision status: In Review")
        self.assertContains(response, "Current cycle: 2")
        self.assertContains(response, "Task status")
        self.assertContains(response, "Historical cycles and assignments")
        self.assertContains(response, "Cycle 1")
        self.assertContains(response, "Review changes requested")
        self.assertContains(response, "Fix section 3 before resubmission.")
        self.assertContains(response, "Cycle two review accepted.")
        self.assertContains(response, "Approval needed for cycle two.")
        self.assertContains(response, "Submitted for review")
        self.assertContains(response, self.approver_qa.username)
        self.assertContains(response, self.reviewer_qa.username)
        self.assertContains(response, "Assigned by")
        self.assertContains(response, "Pending")
        self.assertContains(response, "Completed")
        section = response.context["revision_sections"][0]
        self.assertEqual(section["revision"], self.fresh())
        self.assertEqual(
            {task.pk for task in section["current_cycle_tasks"]},
            {cycle2.pk, approval.pk},
        )
        self.assertEqual(
            [group["cycle"] for group in section["historical_task_groups"]],
            [1],
        )

    def test_detail_shows_actions_only_to_authorized_users(self):
        self.login(self.author_qa)
        response = self.client.get(self.doc_qa.get_absolute_url())
        draft_section = response.context["revision_sections"][0]
        self.assertTrue(draft_section["can_submit"])
        self.assertFalse(draft_section["can_withdraw"])
        self.assertContains(response, self.url_submit())

        self.login(self.member_qa)
        response = self.client.get(self.doc_qa.get_absolute_url())
        draft_section = response.context["revision_sections"][0]
        self.assertFalse(draft_section["can_submit"])
        self.assertFalse(draft_section["can_withdraw"])
        self.assertFalse(draft_section["can_manage_workflow"])
        self.assertNotContains(response, "/submit-for-review/")
        self.assertNotContains(response, "/withdraw-from-review/")
        self.assertNotContains(response, "/assign-reviewer/")
        self.assertNotContains(response, "/assign-approver/")

        task = self.submit_via_service()
        self.login(self.author_qa)
        response = self.client.get(self.doc_qa.get_absolute_url())
        draft_section = response.context["revision_sections"][0]
        self.assertFalse(draft_section["can_submit"])
        self.assertTrue(draft_section["can_withdraw"])
        self.assertContains(response, self.url_withdraw())

        self.login(self.reviewer_qa)
        response = self.client.get(self.doc_qa.get_absolute_url())
        task_url = reverse("documents:task_detail", args=[task.pk])
        self.assertContains(response, task_url)
        self.login(self.reviewer_qa2)
        response = self.client.get(self.doc_qa.get_absolute_url())
        self.assertNotContains(response, task_url)

        services.complete_review_task(
            task=task,
            user=self.reviewer_qa,
            decision=WorkflowTask.ACCEPT,
            comments="Accepted.",
        )
        self.login(self.controller)
        response = self.client.get(self.doc_qa.get_absolute_url())
        draft_section = response.context["revision_sections"][0]
        self.assertTrue(draft_section["can_assign_approver"])
        self.assertContains(response, self.url_assign_approver())
        self.login(self.member_qa)
        response = self.client.get(self.doc_qa.get_absolute_url())
        self.assertNotContains(response, "/assign-approver/")

    # -- reviewer inbox and decisions ------------------------------------
    def test_review_task_list_separates_active_history_and_users(self):
        accepted = self.submit_via_service()
        services.complete_review_task(
            task=accepted,
            user=self.reviewer_qa,
            decision=WorkflowTask.ACCEPT,
            comments="Accepted cycle one.",
        )
        second_draft = self.add_draft_revision(sequence=3, label="3.0")
        active = self.submit_via_service(revision=second_draft)
        third_draft = self.add_draft_revision(sequence=4, label="4.0")
        self.submit_via_service(
            revision=third_draft, reviewer=self.reviewer_qa2
        )

        # A stale-cycle task on a document the reviewer cannot access is hidden.
        qc_revision = DocumentRevision.objects.get(
            document=self.doc_qc, sequence=1
        )
        DocumentRevision.objects.filter(pk=qc_revision.pk).update(
            status=DocumentRevision.IN_REVIEW, current_workflow_cycle=2
        )
        WorkflowTask.objects.create(
            revision=qc_revision,
            task_type=WorkflowTask.REVIEW,
            assigned_to=self.reviewer_qa,
            assigning_user=self.controller,
            cycle_sequence=1,
            status=WorkflowTask.PENDING,
        )

        self.login(self.reviewer_qa)
        response = self.client.get(reverse("documents:review_task_list"))
        self.assertEqual(response.status_code, 200)
        self.assertEqual(
            [task.pk for task in response.context["active_tasks"]],
            [active.pk],
        )
        self.assertEqual(
            [task.pk for task in response.context["history_tasks"]],
            [accepted.pk],
        )
        self.assertContains(response, self.doc_qa.document_number)
        self.assertContains(response, "Accepted cycle one.")
        self.assertNotContains(response, self.doc_qc.document_number)
        self.assertNotContains(response, "4.0")

        self.login(self.member_qa)
        response = self.client.get(reverse("documents:review_task_list"))
        self.assertEqual(response.context["active_tasks"], [])
        self.assertEqual(response.context["history_tasks"], [])

    def test_task_detail_shows_document_revision_history_and_download(self):
        task = self.submit_via_service()
        self.login(self.reviewer_qa)
        response = self.client.get(
            reverse("documents:task_detail", args=[task.pk])
        )
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, self.doc_qa.document_number)
        self.assertContains(response, self.doc_qa.title)
        self.assertContains(response, "2.0")
        self.assertContains(response, "Draft change summary for review.")
        self.assertContains(response, "Submitted for review")
        self.assertContains(response, "Revision status: In Review")
        self.assertContains(response, "Task status")
        self.assertContains(response, "Workflow history")
        self.assertContains(response, "Lifecycle history")
        self.assertContains(response, "Assigned by")
        download_url = reverse(
            "documents:revision_download", args=[self.doc_qa.pk, self.draft.pk]
        )
        self.assertContains(response, download_url)
        self.assertTrue(response.context["can_download"])

        download = self.client.get(download_url)
        self.assertEqual(download.status_code, 200)
        content = b"".join(download.streaming_content)
        self.assertEqual(content, b"draft content")

    def test_task_detail_is_private_to_assignee_and_document_viewers(self):
        task = self.submit_via_service()
        task_url = reverse("documents:task_detail", args=[task.pk])
        for user in (
            self.reviewer_qa2,
            self.member_qa,
            self.author_qa,
            self.sysadmin,
        ):
            with self.subTest(user=user.username):
                self.login(user)
                response = self.client.get(task_url)
                self.assertEqual(response.status_code, 404)

        # A stale-cycle task on an inaccessible document is also invisible.
        qc_revision = DocumentRevision.objects.get(
            document=self.doc_qc, sequence=1
        )
        DocumentRevision.objects.filter(pk=qc_revision.pk).update(
            status=DocumentRevision.IN_REVIEW, current_workflow_cycle=2
        )
        hidden = WorkflowTask.objects.create(
            revision=qc_revision,
            task_type=WorkflowTask.REVIEW,
            assigned_to=self.reviewer_qa,
            assigning_user=self.controller,
            cycle_sequence=1,
            status=WorkflowTask.PENDING,
        )
        self.login(self.reviewer_qa)
        response = self.client.get(
            reverse("documents:task_detail", args=[hidden.pk])
        )
        self.assertEqual(response.status_code, 404)

    def test_task_list_history_includes_superseded_and_cancelled_tasks(self):
        original = self.submit_via_service()
        replacement = services.reassign_workflow_task(
            task=original,
            assignee=self.reviewer_qa2,
            actor=self.controller,
            reason="Reviewer unavailable.",
        )
        second_draft = self.add_draft_revision(sequence=3, label="3.0")
        cancelled_task = self.submit_via_service(revision=second_draft)
        services.withdraw_from_review(
            revision=second_draft,
            user=self.author_qa,
            reason="Withdrawing for major rewrite.",
        )
        original.refresh_from_db()
        replacement.refresh_from_db()
        cancelled_task.refresh_from_db()
        self.assertEqual(original.status, WorkflowTask.SUPERSEDED)
        self.assertEqual(replacement.status, WorkflowTask.PENDING)
        self.assertEqual(cancelled_task.status, WorkflowTask.CANCELLED)

        self.login(self.reviewer_qa)
        response = self.client.get(reverse("documents:review_task_list"))
        self.assertEqual(response.context["active_tasks"], [])
        self.assertEqual(
            {task.pk for task in response.context["history_tasks"]},
            {original.pk, cancelled_task.pk},
        )
        self.assertContains(response, "Superseded")
        self.assertContains(response, "Cancelled")

        self.login(self.reviewer_qa2)
        response = self.client.get(reverse("documents:review_task_list"))
        self.assertEqual(
            [task.pk for task in response.context["active_tasks"]],
            [replacement.pk],
        )
        self.assertContains(response, "Reviewer unavailable.")

    def test_review_task_list_renders_assignment_note_only_in_note_column(self):
        services.submit_revision_for_review(
            revision=self.draft,
            user=self.author_qa,
            reviewer=self.reviewer_qa,
            assignment_reason="Unique assignment note L5",
        )
        self.login(self.reviewer_qa)
        response = self.client.get(reverse("documents:review_task_list"))
        self.assertEqual(response.status_code, 200)
        self.assertEqual(
            response.content.decode().count("Unique assignment note L5"),
            1,
        )

    # -- M2 cross-department task-scoped access -------------------------
    def test_cross_department_assignee_has_scoped_access_until_completion(self):
        self.make_in_review_without_task()
        self.login(self.controller)
        get_response = self.client.get(self.url_assign_reviewer())
        self.assertEqual(get_response.status_code, 200)
        choices = set(
            get_response.context["form"].fields["assignee"].queryset
        )
        self.assertIn(self.reviewer_qc, choices)
        post_response = self.client.post(
            self.url_assign_reviewer(),
            {
                "assignee": self.reviewer_qc.pk,
                "assignment_reason": "Cross-department coverage.",
            },
        )
        self.assertEqual(post_response.status_code, 302)
        task = WorkflowTask.objects.get(revision=self.draft)
        self.assertEqual(task.assigned_to, self.reviewer_qc)

        self.login(self.reviewer_qc)
        # No general document detail or registry access.
        self.assertEqual(
            self.client.get(self.doc_qa.get_absolute_url()).status_code, 404
        )
        self.assertNotContains(
            self.client.get(reverse("documents:list")),
            self.doc_qa.document_number,
        )

        list_response = self.client.get(
            reverse("documents:review_task_list")
        )
        self.assertEqual(list_response.status_code, 200)
        self.assertEqual(
            [item.pk for item in list_response.context["active_tasks"]],
            [task.pk],
        )
        self.assertContains(list_response, self.doc_qa.document_number)

        detail_url = reverse("documents:task_detail", args=[task.pk])
        detail = self.client.get(detail_url)
        self.assertEqual(detail.status_code, 200)
        self.assertTrue(detail.context["can_act"])
        self.assertTrue(detail.context["can_start_task"])
        self.assertTrue(detail.context["can_download"])
        download_url = reverse(
            "documents:revision_download",
            args=[self.doc_qa.pk, self.draft.pk],
        )
        self.assertContains(detail, download_url)
        download = self.client.get(download_url)
        self.assertEqual(download.status_code, 200)
        self.assertEqual(
            b"".join(download.streaming_content), b"draft content"
        )

        start_response = self.client.post(
            reverse("documents:task_start", args=[task.pk])
        )
        self.assertEqual(start_response.status_code, 302)
        task.refresh_from_db()
        self.assertEqual(task.status, WorkflowTask.IN_PROGRESS)

        decision_response = self.client.post(
            detail_url,
            {
                "decision": WorkflowTask.ACCEPT,
                "comments": "Cross-department accepted.",
            },
        )
        self.assertEqual(decision_response.status_code, 302)
        task.refresh_from_db()
        self.assertEqual(task.status, WorkflowTask.COMPLETED)
        self.assertEqual(task.decision, WorkflowTask.ACCEPT)
        self.assertEqual(task.acted_by, self.reviewer_qc)

        # Task-scoped access is revoked immediately on completion.
        self.assertEqual(self.client.get(detail_url).status_code, 404)
        self.assertEqual(self.client.get(download_url).status_code, 404)
        self.assertEqual(
            self.client.post(
                reverse("documents:task_start", args=[task.pk])
            ).status_code,
            404,
        )
        final_list = self.client.get(
            reverse("documents:review_task_list")
        )
        self.assertEqual(final_list.context["active_tasks"], [])
        self.assertEqual(final_list.context["history_tasks"], [])
        self.draft.refresh_from_db()
        self.assertEqual(self.draft.status, DocumentRevision.IN_REVIEW)

    def test_cross_department_task_access_revoked_on_reassignment(self):
        rev = self.make_in_review_without_task()
        task = services.assign_reviewer(
            revision=rev,
            reviewer=self.reviewer_qc,
            actor=self.controller,
            reason="Cross-department coverage.",
        )
        self.login(self.controller)
        response = self.client.post(
            self.url_reassign(task),
            {
                "assignee": self.reviewer_qa.pk,
                "assignment_reason": "Reassigned in department.",
            },
        )
        self.assertEqual(response.status_code, 302)
        task.refresh_from_db()
        self.assertEqual(task.status, WorkflowTask.SUPERSEDED)

        self.login(self.reviewer_qc)
        self.assertEqual(
            self.client.get(
                reverse("documents:task_detail", args=[task.pk])
            ).status_code,
            404,
        )
        self.assertEqual(
            self.client.get(
                reverse(
                    "documents:revision_download",
                    args=[self.doc_qa.pk, self.draft.pk],
                )
            ).status_code,
            404,
        )
        listing = self.client.get(reverse("documents:review_task_list"))
        self.assertEqual(listing.context["active_tasks"], [])
        self.assertEqual(listing.context["history_tasks"], [])

    def test_cross_department_task_access_revoked_on_withdrawal(self):
        rev = self.make_in_review_without_task()
        task = services.assign_reviewer(
            revision=rev,
            reviewer=self.reviewer_qc,
            actor=self.controller,
            reason="Cross-department coverage.",
        )
        self.login(self.author_qa)
        response = self.client.post(
            self.url_withdraw(),
            {"reason": "Withdrawing cross-department review."},
        )
        self.assertEqual(response.status_code, 302)
        task.refresh_from_db()
        self.assertEqual(task.status, WorkflowTask.CANCELLED)
        self.assertIsNotNone(task.cancelled_at)

        self.login(self.reviewer_qc)
        self.assertEqual(
            self.client.get(
                reverse("documents:task_detail", args=[task.pk])
            ).status_code,
            404,
        )
        self.assertEqual(
            self.client.get(
                reverse(
                    "documents:revision_download",
                    args=[self.doc_qa.pk, self.draft.pk],
                )
            ).status_code,
            404,
        )
        listing = self.client.get(reverse("documents:review_task_list"))
        self.assertEqual(listing.context["active_tasks"], [])
        self.assertEqual(listing.context["history_tasks"], [])

    def test_cross_department_stale_cycle_task_is_hidden(self):
        rev = self.make_in_review_without_task()
        DocumentRevision.objects.filter(pk=rev.pk).update(
            current_workflow_cycle=2
        )
        task = WorkflowTask.objects.create(
            revision=self.draft,
            task_type=WorkflowTask.REVIEW,
            assigned_to=self.reviewer_qc,
            assigning_user=self.controller,
            cycle_sequence=1,
            status=WorkflowTask.PENDING,
        )
        self.login(self.reviewer_qc)
        self.assertEqual(
            self.client.get(
                reverse("documents:task_detail", args=[task.pk])
            ).status_code,
            404,
        )
        self.assertEqual(
            self.client.get(
                reverse(
                    "documents:revision_download",
                    args=[self.doc_qa.pk, self.draft.pk],
                )
            ).status_code,
            404,
        )
        listing = self.client.get(reverse("documents:review_task_list"))
        self.assertEqual(listing.context["active_tasks"], [])
        self.assertEqual(listing.context["history_tasks"], [])

    def test_anonymous_workflow_urls_redirect_to_login(self):
        task = self.submit_via_service()
        urls = [
            self.url_submit(),
            self.url_withdraw(),
            self.url_assign_reviewer(),
            self.url_assign_approver(),
            self.url_reassign(task),
            reverse("documents:review_task_list"),
            reverse("documents:approval_task_list"),
            reverse("documents:task_detail", args=[task.pk]),
            reverse("documents:task_start", args=[task.pk]),
        ]
        self.client.logout()
        for url in urls:
            with self.subTest(url=url):
                response = self.client.get(url)
                self.assertEqual(response.status_code, 302)
                self.assertIn(reverse("accounts:login"), response["Location"])

    def test_start_task_moves_to_in_progress_and_get_is_rejected(self):
        task = self.submit_via_service()
        start_url = reverse("documents:task_start", args=[task.pk])
        self.login(self.reviewer_qa)
        get_response = self.client.get(start_url)
        self.assertEqual(get_response.status_code, 405)
        task.refresh_from_db()
        self.assertEqual(task.status, WorkflowTask.PENDING)

        # Another user cannot start someone else's task.
        self.login(self.reviewer_qa2)
        other_response = self.client.post(start_url)
        self.assertEqual(other_response.status_code, 404)
        task.refresh_from_db()
        self.assertEqual(task.status, WorkflowTask.PENDING)

        self.login(self.reviewer_qa)
        post_response = self.client.post(start_url)
        self.assertEqual(post_response.status_code, 302)
        self.assertRedirects(
            post_response,
            reverse("documents:task_detail", args=[task.pk]),
        )
        task.refresh_from_db()
        self.assertEqual(task.status, WorkflowTask.IN_PROGRESS)
        self.assertIsNotNone(task.started_at)

    def test_inactive_authenticated_user_is_forbidden_on_workflow_views(self):
        task = self.submit_via_service()
        inactive = self.add_inactive_reviewer()
        self.client.force_login(inactive)
        urls = [
            self.url_submit(),
            self.url_withdraw(),
            self.url_assign_reviewer(),
            self.url_assign_approver(),
            self.url_reassign(task),
            reverse("documents:review_task_list"),
            reverse("documents:approval_task_list"),
            reverse("documents:task_detail", args=[task.pk]),
            reverse("documents:task_start", args=[task.pk]),
            reverse(
                "documents:revision_download",
                args=[self.doc_qa.pk, self.draft.pk],
            ),
        ]
        for url in urls:
            with self.subTest(url=url):
                response = self.client.get(url)
                # Django's authentication layer treats inactive accounts as
                # anonymous; no protected endpoint is rendered.
                self.assertEqual(response.status_code, 302)
                self.assertIn(reverse("accounts:login"), response["Location"])
        task.refresh_from_db()
        self.assertEqual(task.status, WorkflowTask.PENDING)
        self.assertEqual(self.fresh().status, DocumentRevision.IN_REVIEW)

    def test_review_accept_completes_task_and_ignores_trusted_post_fields(self):
        task = self.submit_via_service()
        self.login(self.reviewer_qa)
        response = self.client.post(
            reverse("documents:task_detail", args=[task.pk]),
            {
                "decision": WorkflowTask.ACCEPT,
                "comments": "Approved after review.",
                # These fields must never be trusted even if posted.
                "acted_by": self.member_qa.pk,
                "assigning_user": self.member_qa.pk,
                "status": WorkflowTask.COMPLETED,
            },
            follow=True,
        )
        self.assertEqual(response.status_code, 200)
        task.refresh_from_db()
        self.assertEqual(task.status, WorkflowTask.COMPLETED)
        self.assertEqual(task.decision, WorkflowTask.ACCEPT)
        self.assertEqual(task.acted_by, self.reviewer_qa)
        self.assertEqual(task.assigning_user, self.author_qa)
        self.assertEqual(task.comments, "Approved after review.")
        self.assertIsNotNone(task.completed_at)
        draft = self.fresh()
        self.assertEqual(draft.status, DocumentRevision.IN_REVIEW)
        self.assertEqual(draft.current_workflow_cycle, 1)
        self.assertEqual(draft.lifecycle_history.count(), 1)
        self.assertContains(response, "remains In Review pending approval")
        self.assertContains(response, "Completed")
        self.assertNotContains(response, "Submit review decision")

    def test_review_request_changes_requires_comments(self):
        task = self.submit_via_service()
        self.login(self.reviewer_qa)
        response = self.client.post(
            reverse("documents:task_detail", args=[task.pk]),
            {
                "decision": WorkflowTask.REQUEST_CHANGES,
                "comments": "   ",
            },
        )
        self.assertEqual(response.status_code, 200)
        self.assertIn("comments", response.context["action_form"].errors)
        task.refresh_from_db()
        self.assertEqual(task.status, WorkflowTask.PENDING)
        draft = self.fresh()
        self.assertEqual(draft.status, DocumentRevision.IN_REVIEW)
        self.assertEqual(draft.lifecycle_history.count(), 1)

    def test_review_request_changes_returns_revision_to_draft(self):
        task = self.submit_via_service()
        self.login(self.reviewer_qa)
        response = self.client.post(
            reverse("documents:task_detail", args=[task.pk]),
            {
                "decision": WorkflowTask.REQUEST_CHANGES,
                "comments": "Fix the validation section.",
            },
            follow=True,
        )
        self.assertEqual(response.status_code, 200)
        task.refresh_from_db()
        self.assertEqual(task.status, WorkflowTask.COMPLETED)
        self.assertEqual(task.decision, WorkflowTask.REQUEST_CHANGES)
        self.assertEqual(task.acted_by, self.reviewer_qa)
        draft = self.fresh()
        self.assertEqual(draft.status, DocumentRevision.DRAFT)
        self.assertEqual(draft.current_workflow_cycle, 1)
        history = draft.lifecycle_history.order_by("-pk").first()
        self.assertEqual(
            history.action, LifecycleHistory.REVIEW_CHANGES_REQUESTED
        )
        self.assertEqual(history.acted_by, self.reviewer_qa)
        self.assertEqual(history.reason, "Fix the validation section.")
        self.assertEqual(history.previous_status, DocumentRevision.IN_REVIEW)
        self.assertEqual(history.new_status, DocumentRevision.DRAFT)
        self.assertContains(response, "back in Draft")

    def test_review_invalid_decision_is_rejected_by_form(self):
        task = self.submit_via_service()
        self.login(self.reviewer_qa)
        response = self.client.post(
            reverse("documents:task_detail", args=[task.pk]),
            {"decision": "reject", "comments": "Should not be possible."},
        )
        self.assertEqual(response.status_code, 200)
        self.assertIn("decision", response.context["action_form"].errors)
        task.refresh_from_db()
        self.assertEqual(task.status, WorkflowTask.PENDING)
        self.assertEqual(self.fresh().status, DocumentRevision.IN_REVIEW)

    def test_closed_review_task_cannot_be_completed_again(self):
        task = self.submit_via_service()
        services.complete_review_task(
            task=task,
            user=self.reviewer_qa,
            decision=WorkflowTask.ACCEPT,
            comments="Accepted.",
        )
        self.login(self.reviewer_qa)
        task_url = reverse("documents:task_detail", args=[task.pk])
        response = self.client.post(
            task_url,
            {
                "decision": WorkflowTask.REQUEST_CHANGES,
                "comments": "Trying again.",
            },
        )
        self.assertEqual(response.status_code, 400)
        task.refresh_from_db()
        self.assertEqual(task.status, WorkflowTask.COMPLETED)
        self.assertEqual(task.decision, WorkflowTask.ACCEPT)
        self.assertEqual(
            self.fresh()
            .lifecycle_history.filter(
                action=LifecycleHistory.REVIEW_CHANGES_REQUESTED
            )
            .count(),
            0,
        )

    def test_task_decision_requires_csrf_token(self):
        task = self.submit_via_service()
        client = Client(enforce_csrf_checks=True)
        client.force_login(self.reviewer_qa)
        response = client.post(
            reverse("documents:task_detail", args=[task.pk]),
            {"decision": WorkflowTask.ACCEPT, "comments": "No token."},
        )
        self.assertEqual(response.status_code, 403)
        task.refresh_from_db()
        self.assertEqual(task.status, WorkflowTask.PENDING)

    # -- approver inbox and decisions ------------------------------------
    def test_approval_task_list_shows_only_own_approval_tasks(self):
        self.accepted_review_via_service()
        approval = self.assign_approver_via_service()
        self.login(self.approver_qa)
        response = self.client.get(
            reverse("documents:approval_task_list")
        )
        self.assertEqual(response.status_code, 200)
        self.assertEqual(
            [task.pk for task in response.context["active_tasks"]],
            [approval.pk],
        )
        self.assertContains(response, self.doc_qa.document_number)
        self.assertContains(response, "2.0")

        self.login(self.approver_qc)
        response = self.client.get(
            reverse("documents:approval_task_list")
        )
        self.assertEqual(response.context["active_tasks"], [])
        self.assertEqual(response.context["history_tasks"], [])

        self.login(self.reviewer_qa)
        response = self.client.get(
            reverse("documents:approval_task_list")
        )
        self.assertEqual(response.context["active_tasks"], [])

    def test_approval_detail_shows_review_completion_info(self):
        review_task = self.accepted_review_via_service(
            comments="Review complete: all sections checked."
        )
        approval = self.assign_approver_via_service()
        self.login(self.approver_qa)
        response = self.client.get(
            reverse("documents:task_detail", args=[approval.pk])
        )
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Review completion")
        self.assertContains(response, self.reviewer_qa.username)
        self.assertContains(response, "Review complete: all sections checked.")
        self.assertContains(response, "Accept")
        self.assertContains(response, "Submitted for review")
        self.assertEqual(response.context["accepted_review"].pk, review_task.pk)
        self.assertTrue(response.context["can_act"])
        self.assertContains(response, "Record approval decision")

    def test_approval_accept_does_not_release_or_make_effective(self):
        self.accepted_review_via_service()
        approval = self.assign_approver_via_service()
        self.login(self.approver_qa)
        response = self.client.post(
            reverse("documents:task_detail", args=[approval.pk]),
            {
                "decision": WorkflowTask.ACCEPT,
                "comments": "Approved for quality.",
                "acted_by": self.member_qa.pk,
            },
            follow=True,
        )
        self.assertEqual(response.status_code, 200)
        approval.refresh_from_db()
        self.assertEqual(approval.status, WorkflowTask.COMPLETED)
        self.assertEqual(approval.decision, WorkflowTask.ACCEPT)
        self.assertEqual(approval.acted_by, self.approver_qa)
        self.assertEqual(approval.assigned_to, self.approver_qa)
        draft = self.fresh()
        # Approval acceptance must not imply release/effective status.
        self.assertEqual(draft.status, DocumentRevision.IN_REVIEW)
        self.assertEqual(draft.current_workflow_cycle, 1)
        self.assertEqual(draft.lifecycle_history.count(), 1)
        self.assertContains(
            response, "not been released or made effective"
        )

    def test_approval_reject_requires_comments(self):
        self.accepted_review_via_service()
        approval = self.assign_approver_via_service()
        self.login(self.approver_qa)
        response = self.client.post(
            reverse("documents:task_detail", args=[approval.pk]),
            {"decision": WorkflowTask.REJECT, "comments": ""},
        )
        self.assertEqual(response.status_code, 200)
        self.assertIn("comments", response.context["action_form"].errors)
        approval.refresh_from_db()
        self.assertEqual(approval.status, WorkflowTask.PENDING)
        draft = self.fresh()
        self.assertEqual(draft.status, DocumentRevision.IN_REVIEW)
        self.assertEqual(draft.lifecycle_history.count(), 1)

    def test_approval_reject_returns_revision_to_draft_with_history(self):
        self.accepted_review_via_service()
        approval = self.assign_approver_via_service()
        self.login(self.approver_qa)
        response = self.client.post(
            reverse("documents:task_detail", args=[approval.pk]),
            {
                "decision": WorkflowTask.REJECT,
                "comments": "Limits are incorrect.",
            },
            follow=True,
        )
        self.assertEqual(response.status_code, 200)
        approval.refresh_from_db()
        self.assertEqual(approval.status, WorkflowTask.COMPLETED)
        self.assertEqual(approval.decision, WorkflowTask.REJECT)
        self.assertEqual(approval.acted_by, self.approver_qa)
        draft = self.fresh()
        self.assertEqual(draft.status, DocumentRevision.DRAFT)
        self.assertEqual(draft.current_workflow_cycle, 1)
        history = draft.lifecycle_history.order_by("-pk").first()
        self.assertEqual(history.action, LifecycleHistory.APPROVAL_REJECTED)
        self.assertEqual(history.acted_by, self.approver_qa)
        self.assertEqual(history.reason, "Limits are incorrect.")
        self.assertEqual(history.previous_status, DocumentRevision.IN_REVIEW)
        self.assertEqual(history.new_status, DocumentRevision.DRAFT)
        self.assertContains(response, "back in Draft")

    def test_approval_task_cannot_be_completed_by_another_user(self):
        self.accepted_review_via_service()
        approval = self.assign_approver_via_service()
        approval_url = reverse("documents:task_detail", args=[approval.pk])
        for user in (
            self.reviewer_qa,
            self.approver_qc,
            self.controller,
            self.sysadmin,
        ):
            with self.subTest(user=user.username):
                self.login(user)
                response = self.client.post(
                    approval_url,
                    {
                        "decision": WorkflowTask.ACCEPT,
                        "comments": "Not mine.",
                    },
                )
                self.assertEqual(response.status_code, 404)
        approval.refresh_from_db()
        self.assertEqual(approval.status, WorkflowTask.PENDING)
        self.assertEqual(self.fresh().status, DocumentRevision.IN_REVIEW)

    def test_completed_approval_blocks_and_hides_further_assignment(self):
        self.accepted_review_via_service()
        approval = self.assign_approver_via_service()
        services.complete_approval_task(
            task=approval,
            user=self.approver_qa,
            decision=WorkflowTask.ACCEPT,
            comments="Approved.",
        )
        self.login(self.controller)
        detail = self.client.get(self.doc_qa.get_absolute_url())
        self.assertEqual(detail.status_code, 200)
        section = detail.context["revision_sections"][0]
        self.assertFalse(section["can_assign_approver"])
        self.assertNotContains(detail, self.url_assign_approver())
        self.assertContains(detail, "Approved.")

        get_response = self.client.get(self.url_assign_approver())
        self.assertEqual(get_response.status_code, 400)
        self.assertContains(
            get_response, "approval for this cycle is already complete",
            status_code=400,
        )
        post_response = self.client.post(
            self.url_assign_approver(),
            {"assignee": self.approver_qc.pk},
        )
        self.assertEqual(post_response.status_code, 400)
        self.assertEqual(
            WorkflowTask.objects.filter(
                revision=self.draft, task_type=WorkflowTask.APPROVAL
            ).count(),
            1,
        )

    def test_approval_without_accepted_review_fails_with_state_error(self):
        self.submit_via_service()
        services.complete_review_task(
            task=WorkflowTask.objects.get(
                revision=self.draft, task_type=WorkflowTask.REVIEW
            ),
            user=self.reviewer_qa,
            decision=WorkflowTask.REQUEST_CHANGES,
            comments="Changes needed.",
        )
        # Even a malformed/fixture task cannot be completed without acceptance.
        self.make_in_review_without_task()
        approval = WorkflowTask.objects.create(
            revision=self.draft,
            task_type=WorkflowTask.APPROVAL,
            assigned_to=self.approver_qa,
            assigning_user=self.controller,
            cycle_sequence=1,
            status=WorkflowTask.PENDING,
        )
        self.login(self.approver_qa)
        response = self.client.post(
            reverse("documents:task_detail", args=[approval.pk]),
            {
                "decision": WorkflowTask.ACCEPT,
                "comments": "Trying to skip review.",
            },
        )
        self.assertEqual(response.status_code, 400)
        approval.refresh_from_db()
        self.assertEqual(approval.status, WorkflowTask.PENDING)

    # -- assignment and reassignment screens -----------------------------
    def test_assignment_forms_filter_eligibility_and_do_not_expose_trusted_fields(
        self,
    ):
        inactive_reviewer = self.add_inactive_reviewer()
        head_form = WorkflowAssignmentForm(
            document=self.doc_qa,
            task_type=WorkflowTask.REVIEW,
            actor=self.head_qa,
        )
        self.assertEqual(
            set(head_form.fields), {"assignee", "assignment_reason"}
        )
        head_choices = set(head_form.fields["assignee"].queryset)
        self.assertIn(self.reviewer_qa, head_choices)
        self.assertIn(self.reviewer_qa2, head_choices)
        self.assertNotIn(self.reviewer_qc, head_choices)
        self.assertNotIn(self.member_qa, head_choices)
        self.assertNotIn(self.approver_qa, head_choices)
        self.assertNotIn(self.author_qa, head_choices)
        self.assertNotIn(inactive_reviewer, head_choices)

        manager_form = WorkflowAssignmentForm(
            document=self.doc_qa,
            task_type=WorkflowTask.REVIEW,
            actor=self.controller,
        )
        manager_choices = set(manager_form.fields["assignee"].queryset)
        self.assertIn(self.reviewer_qc, manager_choices)
        self.assertNotIn(self.author_qa, manager_choices)

        self.reviewer_qa.groups.add(
            Group.objects.get(name="Document Approver")
        )
        approval_form = WorkflowAssignmentForm(
            document=self.doc_qa,
            task_type=WorkflowTask.APPROVAL,
            actor=self.controller,
            exclude_user_ids={self.reviewer_qa.pk},
        )
        approval_choices = set(approval_form.fields["assignee"].queryset)
        self.assertNotIn(self.reviewer_qa, approval_choices)
        self.assertIn(self.approver_qa, approval_choices)
        self.assertIn(self.approver_qc, approval_choices)

        reassign_form = WorkflowReassignmentForm(
            document=self.doc_qa,
            task_type=WorkflowTask.REVIEW,
            actor=self.controller,
        )
        self.assertEqual(
            set(reassign_form.fields), {"assignee", "assignment_reason"}
        )
        self.assertNotIn("acted_by", reassign_form.fields)
        self.assertNotIn("assigning_user", reassign_form.fields)
        self.assertNotIn("status", reassign_form.fields)

    def test_task_action_forms_have_only_decision_and_comments(self):
        review_form = ReviewDecisionForm()
        approval_form = ApprovalDecisionForm()
        self.assertEqual(set(review_form.fields), {"decision", "comments"})
        self.assertEqual(set(approval_form.fields), {"decision", "comments"})
        self.assertFalse(
            ReviewDecisionForm(
                data={
                    "decision": WorkflowTask.REQUEST_CHANGES,
                    "comments": "",
                }
            ).is_valid()
        )
        self.assertFalse(
            ApprovalDecisionForm(
                data={"decision": WorkflowTask.REJECT, "comments": ""}
            ).is_valid()
        )
        self.assertTrue(
            ReviewDecisionForm(
                data={
                    "decision": WorkflowTask.ACCEPT,
                    "comments": "",
                }
            ).is_valid()
        )
        self.assertTrue(
            ApprovalDecisionForm(
                data={
                    "decision": WorkflowTask.ACCEPT,
                    "comments": "",
                }
            ).is_valid()
        )

    def test_all_workflow_managers_can_assign_reviewer_through_ui(self):
        for actor in (
            self.sysadmin,
            self.dms_admin,
            self.controller,
            self.head_qa,
        ):
            with self.subTest(actor=actor.username):
                WorkflowTask.objects.all().delete()
                DocumentRevision.objects.filter(pk=self.draft.pk).update(
                    status=DocumentRevision.IN_REVIEW,
                    current_workflow_cycle=1,
                )
                self.login(actor)
                get_response = self.client.get(self.url_assign_reviewer())
                self.assertEqual(get_response.status_code, 200)
                post_response = self.client.post(
                    self.url_assign_reviewer(),
                    {
                        "assignee": self.reviewer_qa.pk,
                        "assignment_reason": f"Assigned by {actor.username}",
                    },
                )
                self.assertEqual(post_response.status_code, 302)
                task = WorkflowTask.objects.get(revision=self.draft)
                self.assertEqual(task.task_type, WorkflowTask.REVIEW)
                self.assertEqual(task.assigned_to, self.reviewer_qa)
                self.assertEqual(task.assigning_user, actor)
                self.assertEqual(task.cycle_sequence, 1)
                self.assertEqual(
                    task.assignment_reason,
                    f"Assigned by {actor.username}",
                )

    def test_department_head_can_assign_approver_within_scope(self):
        self.accepted_review_via_service()
        self.login(self.head_qa)
        get_response = self.client.get(self.url_assign_approver())
        self.assertEqual(get_response.status_code, 200)
        choices = set(
            get_response.context["form"].fields["assignee"].queryset
        )
        self.assertIn(self.approver_qa, choices)
        self.assertNotIn(self.approver_qc, choices)
        response = self.client.post(
            self.url_assign_approver(),
            {
                "assignee": self.approver_qa.pk,
                "assignment_reason": "QA approval.",
            },
        )
        self.assertEqual(response.status_code, 302)
        approval = WorkflowTask.objects.get(
            revision=self.draft, task_type=WorkflowTask.APPROVAL
        )
        self.assertEqual(approval.assigned_to, self.approver_qa)
        self.assertEqual(approval.assigning_user, self.head_qa)
        self.assertEqual(approval.status, WorkflowTask.PENDING)

    def test_assignment_ui_blocks_members_and_protects_document_existence(self):
        self.make_in_review_without_task()
        self.login(self.member_qa)
        for url in (self.url_assign_reviewer(), self.url_assign_approver()):
            with self.subTest(url=url):
                self.assertEqual(self.client.get(url).status_code, 403)
                self.assertEqual(
                    self.client.post(url, {"assignee": self.reviewer_qa.pk}).status_code,
                    403,
                )
        self.assertFalse(WorkflowTask.objects.exists())

        self.login(self.member_qc)
        self.assertEqual(
            self.client.get(self.url_assign_reviewer()).status_code, 404
        )
        # Department Head from another department cannot see/resolve this doc.
        self.login(self.head_qc)
        self.assertEqual(
            self.client.get(self.url_assign_reviewer()).status_code, 404
        )
        self.assertFalse(WorkflowTask.objects.exists())

    def test_department_head_assignment_post_enforces_department_scope(self):
        self.make_in_review_without_task()
        self.login(self.head_qa)
        response = self.client.post(
            self.url_assign_reviewer(),
            {
                "assignee": self.reviewer_qc.pk,
                "assignment_reason": "Out of scope",
            },
        )
        self.assertEqual(response.status_code, 200)
        self.assertIn("assignee", response.context["form"].errors)
        self.assertEqual(
            response.context["form"].data["assignment_reason"],
            "Out of scope",
        )
        self.assertFalse(WorkflowTask.objects.exists())

    def test_assignment_ui_rejects_wrong_lifecycle_state(self):
        # DRAFT revision: cannot assign a task yet.
        self.login(self.controller)
        response = self.client.get(self.url_assign_reviewer())
        self.assertEqual(response.status_code, 400)
        self.assertContains(
            response,
            "only be assigned while the revision is in review",
            status_code=400,
        )
        self.assertEqual(
            self.client.post(
                self.url_assign_reviewer(), {"assignee": self.reviewer_qa.pk}
            ).status_code,
            400,
        )
        self.assertFalse(WorkflowTask.objects.exists())

        # Strict submission already has an active review task.
        self.submit_via_service()
        self.login(self.controller)
        response = self.client.get(self.url_assign_reviewer())
        self.assertEqual(response.status_code, 400)
        self.assertContains(
            response,
            "active review task already exists",
            status_code=400,
        )
        # Approval cannot be assigned before the review is accepted.
        response = self.client.post(
            self.url_assign_approver(),
            {"assignee": self.approver_qa.pk},
        )
        self.assertEqual(response.status_code, 400)
        self.assertContains(
            response,
            "only be assigned after the review is accepted",
            status_code=400,
        )
        self.assertEqual(
            WorkflowTask.objects.filter(
                revision=self.draft, task_type=WorkflowTask.APPROVAL
            ).count(),
            0,
        )

    def test_reassignment_supersedes_and_retains_history(self):
        original = self.submit_via_service()
        self.login(self.controller)
        get_response = self.client.get(self.url_reassign(original))
        self.assertEqual(get_response.status_code, 200)
        response = self.client.post(
            self.url_reassign(original),
            {
                "assignee": self.reviewer_qa2.pk,
                "assignment_reason": "Original reviewer on leave.",
            },
        )
        self.assertEqual(response.status_code, 302)
        original.refresh_from_db()
        self.assertEqual(original.status, WorkflowTask.SUPERSEDED)
        self.assertIsNotNone(original.superseded_at)
        self.assertEqual(original.assigned_to, self.reviewer_qa)
        new_task = WorkflowTask.objects.get(
            revision=self.draft, status=WorkflowTask.PENDING
        )
        self.assertEqual(new_task.assigned_to, self.reviewer_qa2)
        self.assertEqual(new_task.assigning_user, self.controller)
        self.assertEqual(new_task.cycle_sequence, 1)
        self.assertEqual(new_task.assignment_reason, "Original reviewer on leave.")
        self.assertEqual(
            WorkflowTask.objects.filter(revision=self.draft).count(), 2
        )

        self.login(self.author_qa)
        detail = self.client.get(self.doc_qa.get_absolute_url())
        self.assertContains(detail, self.reviewer_qa.username)
        self.assertContains(detail, self.reviewer_qa2.username)
        self.assertContains(detail, "Superseded")
        self.assertContains(detail, "Original reviewer on leave.")

        # Only workflow managers see the reassign control for the active task.
        reassign_url = self.url_reassign(new_task)
        self.login(self.controller)
        manager_detail = self.client.get(self.doc_qa.get_absolute_url())
        self.assertContains(manager_detail, reassign_url)
        self.login(self.member_qa)
        member_detail = self.client.get(self.doc_qa.get_absolute_url())
        self.assertNotContains(member_detail, reassign_url)

    def test_reassignment_invalid_input_preserves_form_and_state(self):
        original = self.submit_via_service()
        self.login(self.controller)
        response = self.client.post(
            self.url_reassign(original),
            {"assignee": "", "assignment_reason": "Keep this note"},
        )
        self.assertEqual(response.status_code, 200)
        form = response.context["form"]
        self.assertIn("assignee", form.errors)
        self.assertEqual(
            form.data["assignment_reason"], "Keep this note"
        )
        self.assertContains(response, "Keep this note")
        original.refresh_from_db()
        self.assertEqual(original.status, WorkflowTask.PENDING)
        self.assertEqual(
            WorkflowTask.objects.filter(revision=self.draft).count(), 1
        )

    def test_department_head_can_reassign_within_scope(self):
        original = self.submit_via_service()
        self.login(self.head_qa)
        response = self.client.post(
            self.url_reassign(original),
            {
                "assignee": self.reviewer_qa2.pk,
                "assignment_reason": "Head reassignment.",
            },
        )
        self.assertEqual(response.status_code, 302)
        original.refresh_from_db()
        self.assertEqual(original.status, WorkflowTask.SUPERSEDED)
        new_task = WorkflowTask.objects.get(
            revision=self.draft, status=WorkflowTask.PENDING
        )
        self.assertEqual(new_task.assigning_user, self.head_qa)
        self.assertEqual(new_task.assigned_to, self.reviewer_qa2)

    def test_reassignment_denied_for_member_and_out_of_scope_head(self):
        original = self.submit_via_service()
        self.login(self.member_qa)
        response = self.client.post(
            self.url_reassign(original),
            {"assignee": self.reviewer_qa2.pk},
        )
        self.assertEqual(response.status_code, 403)
        original.refresh_from_db()
        self.assertEqual(original.status, WorkflowTask.PENDING)
        self.assertEqual(original.assigned_to, self.reviewer_qa)

        # Head of another department cannot even resolve the document.
        self.login(self.head_qc)
        self.assertEqual(
            self.client.get(self.url_reassign(original)).status_code, 404
        )
        self.assertEqual(
            self.client.post(
                self.url_reassign(original),
                {"assignee": self.reviewer_qa2.pk},
            ).status_code,
            404,
        )
        self.assertEqual(
            WorkflowTask.objects.filter(revision=self.draft).count(), 1
        )

    def test_closed_tasks_cannot_be_reassigned(self):
        task = self.submit_via_service()
        services.complete_review_task(
            task=task,
            user=self.reviewer_qa,
            decision=WorkflowTask.ACCEPT,
            comments="Accepted.",
        )
        self.login(self.controller)
        get_response = self.client.get(self.url_reassign(task))
        self.assertEqual(get_response.status_code, 400)
        self.assertContains(
            get_response,
            "Only an active task can be reassigned",
            status_code=400,
        )
        post_response = self.client.post(
            self.url_reassign(task),
            {"assignee": self.reviewer_qa2.pk},
        )
        self.assertEqual(post_response.status_code, 400)
        task.refresh_from_db()
        self.assertEqual(task.status, WorkflowTask.COMPLETED)
        self.assertEqual(task.assigned_to, self.reviewer_qa)
        self.assertEqual(
            WorkflowTask.objects.filter(revision=self.draft).count(), 1
        )

        # A superseded assignment is also closed and cannot be reassigned.
        second_draft = self.add_draft_revision(sequence=3, label="3.0")
        original = self.submit_via_service(revision=second_draft)
        replacement = services.reassign_workflow_task(
            task=original,
            assignee=self.reviewer_qa2,
            actor=self.controller,
            reason="Swap.",
        )
        original.refresh_from_db()
        self.assertEqual(original.status, WorkflowTask.SUPERSEDED)
        response = self.client.post(
            self.url_reassign(original),
            {"assignee": self.reviewer_qa.pk},
        )
        self.assertEqual(response.status_code, 400)
        self.assertEqual(
            WorkflowTask.objects.filter(revision=second_draft).count(), 2
        )
        self.assertEqual(
            WorkflowTask.objects.get(pk=replacement.pk).assigned_to,
            self.reviewer_qa2,
        )

    def test_reassignment_of_approval_respects_separation_of_duties(self):
        self.reviewer_qa.groups.add(
            Group.objects.get(name="Document Approver")
        )
        self.accepted_review_via_service(reviewer=self.reviewer_qa)
        approval = self.assign_approver_via_service()
        self.login(self.controller)
        get_response = self.client.get(self.url_reassign(approval))
        self.assertEqual(get_response.status_code, 200)
        choices = set(get_response.context["form"].fields["assignee"].queryset)
        self.assertNotIn(self.reviewer_qa, choices)
        self.assertIn(self.approver_qa, choices)

        response = self.client.post(
            self.url_reassign(approval),
            {"assignee": self.reviewer_qa.pk},
        )
        self.assertEqual(response.status_code, 200)
        self.assertIn("assignee", response.context["form"].errors)
        approval.refresh_from_db()
        self.assertEqual(approval.status, WorkflowTask.PENDING)
        self.assertEqual(approval.assigned_to, self.approver_qa)
        self.assertEqual(
            WorkflowTask.objects.filter(
                revision=self.draft, task_type=WorkflowTask.APPROVAL
            ).count(),
            1,
        )
