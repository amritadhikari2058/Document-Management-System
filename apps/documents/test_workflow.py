"""Tests for the review and approval workflow foundation and services.

The suite runs against PostgreSQL (the project's only configured database).
Database constraints are exercised with real writes and ``IntegrityError``;
concurrency tests use ``TransactionTestCase`` and real row locks.
"""

from __future__ import annotations

import tempfile
import threading
import unittest

from django.contrib.auth import get_user_model
from django.contrib.auth.models import Group
from django.core.files.uploadedfile import SimpleUploadedFile
from django.core.management import call_command
from django.db import IntegrityError, connections, transaction
from django.test import TestCase, TransactionTestCase, override_settings
from django.utils import timezone

from apps.departments.models import Department, DepartmentMembership

from . import policies, services
from .models import (
    Document,
    DocumentCategory,
    DocumentRevision,
    LifecycleHistory,
    WorkflowTask,
)

User = get_user_model()

PASSWORD = "Str0ng-Passphrase-2026"

TEST_STORAGE_ROOT = tempfile.mkdtemp(prefix="dms_workflow_tests_")


def uploaded_file(name="draft.pdf", content=b"workflow content"):
    return SimpleUploadedFile(name, content, content_type="application/pdf")


@override_settings(DOCUMENT_STORAGE_ROOT=TEST_STORAGE_ROOT)
class WorkflowTestCase(TestCase):
    """Roles, departments, users and one draft revision for the workflow."""

    @classmethod
    def setUpTestData(cls):
        call_command("provision_roles")

        cls.qa = Department.objects.create(name="Quality Assurance", code="QA")
        cls.qc = Department.objects.create(name="Quality Control", code="QC")

        category, _ = DocumentCategory.objects.get_or_create(name="SOP")

        def make_user(username, groups=(), is_active=True):
            user = User.objects.create_user(
                username=username,
                password=PASSWORD,
                is_active=is_active,
            )
            for group_name in groups:
                user.groups.add(Group.objects.get(name=group_name))
            return user

        cls.sysadmin = User.objects.create_superuser(
            username="workflow.sysadmin",
            email="sysadmin@example.com",
            password=PASSWORD,
        )
        cls.controller = make_user(
            "workflow.controller", ("Document Controller",)
        )
        cls.dms_admin = make_user(
            "workflow.dmsadmin", ("DMS Administrator",)
        )
        cls.head_qa = make_user("workflow.head.qa", ("Department Head",))
        cls.head_qc = make_user("workflow.head.qc", ("Department Head",))

        cls.author = make_user(
            "workflow.author",
            ("Document Author", "Document Reviewer", "Document Approver"),
        )
        cls.reviewer = make_user(
            "workflow.reviewer", ("Document Reviewer",)
        )
        cls.reviewer_two = make_user(
            "workflow.reviewer2", ("Document Reviewer",)
        )
        cls.approver = make_user(
            "workflow.approver", ("Document Approver",)
        )
        cls.approver_two = make_user(
            "workflow.approver2", ("Document Approver",)
        )
        cls.both_roles = make_user(
            "workflow.both",
            ("Document Reviewer", "Document Approver"),
        )
        cls.member = make_user("workflow.member")
        cls.reviewer_qc = make_user(
            "workflow.reviewer.qc", ("Document Reviewer",)
        )
        cls.approver_qc = make_user(
            "workflow.approver.qc", ("Document Approver",)
        )
        cls.inactive_reviewer = make_user(
            "workflow.inactive", ("Document Reviewer",), is_active=False
        )

        for user in (
            cls.head_qa,
            cls.author,
            cls.reviewer,
            cls.reviewer_two,
            cls.approver,
            cls.approver_two,
            cls.both_roles,
            cls.member,
        ):
            DepartmentMembership.objects.create(
                user=user, department=cls.qa, is_primary=True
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

        cls.document = Document.objects.create(
            document_number="WF-001",
            title="Workflow document",
            category=category,
            department=cls.qa,
            owner=cls.author,
            created_by=cls.author,
        )
        cls.revision = DocumentRevision.objects.create(
            document=cls.document,
            sequence=1,
            revision_label="1.0",
            file=uploaded_file(),
            change_summary="Initial issue.",
            uploaded_by=cls.author,
        )

    def setUp(self):
        # A fresh instance per test: services update in-memory state and the
        # class-level fixture object must not leak between tests.
        self.rev = DocumentRevision.objects.get(pk=self.revision.pk)
        self.doc = self.rev.document

    # -- helpers ---------------------------------------------------------
    _DEFAULT = object()

    def submit(self, *, user=None, revision=None, reviewer=_DEFAULT):
        if reviewer is self._DEFAULT:
            reviewer = self.reviewer
        return services.submit_for_review(
            revision=revision or self.rev,
            user=user or self.author,
            reviewer=reviewer,
        )

    def assign_reviewer(self, *, reviewer=None, revision=None, actor=None):
        return services.assign_reviewer(
            revision=revision or self.rev,
            reviewer=reviewer or self.reviewer,
            actor=actor or self.controller,
            reason="Per SOP-01",
        )

    def assign_approver(self, *, approver=None, revision=None, actor=None):
        return services.assign_approver(
            revision=revision or self.rev,
            approver=approver or self.approver,
            actor=actor or self.controller,
            reason="Per SOP-02",
        )

    def submitted_with_review(self, *, reviewer=None):
        return self.submit(reviewer=reviewer or self.reviewer)

    def in_review_without_task(self):
        """Legacy state: IN_REVIEW with no active review task yet.

        Used only to exercise the separate assignment/reassignment services.
        """
        DocumentRevision.objects.filter(pk=self.rev.pk).update(
            status=DocumentRevision.IN_REVIEW,
            current_workflow_cycle=1,
        )
        return DocumentRevision.objects.get(pk=self.rev.pk)

    def accepted_review(self, *, reviewer=None):
        task = self.submitted_with_review(reviewer=reviewer)
        services.complete_review_task(
            task=task,
            user=reviewer or self.reviewer,
            decision=WorkflowTask.ACCEPT,
            comments="Looks good.",
        )
        return WorkflowTask.objects.get(pk=task.pk)

    def reload_revision(self):
        self.rev.refresh_from_db()
        return self.rev


# ---------------------------------------------------------------------------
# Database foundation
# ---------------------------------------------------------------------------


class WorkflowModelConstraintTests(WorkflowTestCase):
    def make_task(self, **overrides):
        data = {
            "revision": self.rev,
            "task_type": WorkflowTask.REVIEW,
            "assigned_to": self.reviewer,
            "assigning_user": self.controller,
            "cycle_sequence": 1,
            "status": WorkflowTask.PENDING,
        }
        data.update(overrides)
        return WorkflowTask.objects.create(**data)

    def test_new_revision_defaults_to_cycle_zero(self):
        self.assertEqual(self.rev.current_workflow_cycle, 0)

    def test_workflow_task_can_be_created_with_valid_fields(self):
        task = self.make_task(assignment_reason="Because")
        task.refresh_from_db()
        self.assertEqual(task.status, WorkflowTask.PENDING)
        self.assertEqual(task.decision, "")
        self.assertIsNotNone(task.assigned_at)
        self.assertIsNotNone(task.created_at)
        self.assertIsNone(task.acted_by)
        self.assertIsNone(task.completed_at)
        self.assertEqual(task.assignment_reason, "Because")

    def test_cycle_sequence_below_one_is_rejected(self):
        with self.assertRaises(IntegrityError):
            with transaction.atomic():
                self.make_task(cycle_sequence=0)

    def test_duplicate_active_task_is_rejected_for_different_assignee(self):
        self.make_task(assigned_to=self.reviewer)
        with self.assertRaises(IntegrityError):
            with transaction.atomic():
                self.make_task(assigned_to=self.reviewer_two)

    def test_in_progress_task_counts_as_active(self):
        self.make_task(status=WorkflowTask.IN_PROGRESS)
        with self.assertRaises(IntegrityError):
            with transaction.atomic():
                self.make_task(
                    assigned_to=self.reviewer_two,
                    status=WorkflowTask.PENDING,
                )

    def test_completed_task_does_not_block_a_new_active_task(self):
        self.make_task(
            status=WorkflowTask.COMPLETED,
            decision=WorkflowTask.ACCEPT,
            completed_at=timezone.now(),
            acted_by=self.reviewer,
        )
        task = self.make_task(
            assigned_to=self.reviewer_two,
            status=WorkflowTask.PENDING,
        )
        self.assertEqual(task.status, WorkflowTask.PENDING)

    def test_cancelled_task_does_not_block_a_new_active_task(self):
        self.make_task(
            status=WorkflowTask.CANCELLED,
            cancelled_at=timezone.now(),
        )
        task = self.make_task(
            assigned_to=self.reviewer_two,
            status=WorkflowTask.PENDING,
        )
        self.assertEqual(task.status, WorkflowTask.PENDING)

    def test_superseded_task_does_not_block_a_new_active_task(self):
        self.make_task(
            status=WorkflowTask.SUPERSEDED,
            superseded_at=timezone.now(),
        )
        task = self.make_task(
            assigned_to=self.reviewer_two,
            status=WorkflowTask.PENDING,
        )
        self.assertEqual(task.status, WorkflowTask.PENDING)

    def test_review_and_approval_tasks_coexist_in_one_cycle(self):
        self.make_task(task_type=WorkflowTask.REVIEW)
        approval = self.make_task(
            task_type=WorkflowTask.APPROVAL,
            assigned_to=self.approver,
        )
        self.assertEqual(approval.task_type, WorkflowTask.APPROVAL)

    def test_different_revisions_keep_independent_cycle_numbers(self):
        second = DocumentRevision.objects.create(
            document=self.document,
            sequence=2,
            revision_label="2.0",
            file=uploaded_file("second.pdf"),
            change_summary="Second revision.",
            uploaded_by=self.author,
            current_workflow_cycle=7,
        )
        self.assertEqual(self.rev.current_workflow_cycle, 0)
        self.assertEqual(second.current_workflow_cycle, 7)

    def test_completed_task_requires_a_valid_decision(self):
        with self.assertRaises(IntegrityError):
            with transaction.atomic():
                self.make_task(
                    status=WorkflowTask.COMPLETED,
                    completed_at=timezone.now(),
                )

    def test_completed_task_requires_completed_at(self):
        with self.assertRaises(IntegrityError):
            with transaction.atomic():
                self.make_task(
                    status=WorkflowTask.COMPLETED,
                    decision=WorkflowTask.ACCEPT,
                )

    def test_non_completed_task_cannot_hold_a_decision(self):
        with self.assertRaises(IntegrityError):
            with transaction.atomic():
                self.make_task(decision=WorkflowTask.ACCEPT)

    def test_non_completed_task_cannot_hold_completed_at(self):
        with self.assertRaises(IntegrityError):
            with transaction.atomic():
                self.make_task(completed_at=timezone.now())

    def test_duplicate_completed_task_in_same_cycle_is_rejected_by_database(self):
        self.make_task(
            status=WorkflowTask.COMPLETED,
            decision=WorkflowTask.ACCEPT,
            completed_at=timezone.now(),
            acted_by=self.reviewer,
        )
        with self.assertRaises(IntegrityError):
            with transaction.atomic():
                self.make_task(
                    assigned_to=self.reviewer_two,
                    status=WorkflowTask.COMPLETED,
                    decision=WorkflowTask.ACCEPT,
                    completed_at=timezone.now(),
                    acted_by=self.reviewer_two,
                )

    def test_one_completed_review_and_one_completed_approval_can_coexist(self):
        self.make_task(
            status=WorkflowTask.COMPLETED,
            decision=WorkflowTask.ACCEPT,
            completed_at=timezone.now(),
        )
        approval = self.make_task(
            task_type=WorkflowTask.APPROVAL,
            assigned_to=self.approver,
            status=WorkflowTask.COMPLETED,
            decision=WorkflowTask.REJECT,
            completed_at=timezone.now(),
        )
        self.assertEqual(approval.status, WorkflowTask.COMPLETED)

        # The same task type is allowed again only in a different cycle.
        later_cycle = self.make_task(
            cycle_sequence=2,
            status=WorkflowTask.COMPLETED,
            decision=WorkflowTask.ACCEPT,
            completed_at=timezone.now(),
        )
        self.assertEqual(later_cycle.cycle_sequence, 2)

    def test_completed_review_rejects_approval_only_decisions(self):
        with self.assertRaises(IntegrityError):
            with transaction.atomic():
                self.make_task(
                    task_type=WorkflowTask.REVIEW,
                    status=WorkflowTask.COMPLETED,
                    decision=WorkflowTask.REJECT,
                    completed_at=timezone.now(),
                )

    def test_completed_review_accepts_request_changes_decision(self):
        task = self.make_task(
            task_type=WorkflowTask.REVIEW,
            status=WorkflowTask.COMPLETED,
            decision=WorkflowTask.REQUEST_CHANGES,
            completed_at=timezone.now(),
        )
        self.assertEqual(task.decision, WorkflowTask.REQUEST_CHANGES)

    def test_completed_approval_rejects_review_only_decisions(self):
        with self.assertRaises(IntegrityError):
            with transaction.atomic():
                self.make_task(
                    task_type=WorkflowTask.APPROVAL,
                    assigned_to=self.approver,
                    status=WorkflowTask.COMPLETED,
                    decision=WorkflowTask.REQUEST_CHANGES,
                    completed_at=timezone.now(),
                )

    def test_completed_approval_accepts_reject_decision(self):
        task = self.make_task(
            task_type=WorkflowTask.APPROVAL,
            assigned_to=self.approver,
            status=WorkflowTask.COMPLETED,
            decision=WorkflowTask.REJECT,
            completed_at=timezone.now(),
        )
        self.assertEqual(task.decision, WorkflowTask.REJECT)

    def test_new_lifecycle_history_choices_are_available(self):
        choices = dict(LifecycleHistory.TRANSITION_CHOICES)
        self.assertIn(LifecycleHistory.REVIEW_CHANGES_REQUESTED, choices)
        self.assertIn(LifecycleHistory.APPROVAL_REJECTED, choices)
        # Existing actions are preserved.
        self.assertIn(LifecycleHistory.REVIEW_SUBMITTED, choices)
        self.assertIn(LifecycleHistory.REVIEW_WITHDRAWN, choices)

        LifecycleHistory.objects.create(
            revision=self.rev,
            previous_status=DocumentRevision.IN_REVIEW,
            new_status=DocumentRevision.DRAFT,
            action=LifecycleHistory.REVIEW_CHANGES_REQUESTED,
            acted_by=self.reviewer,
            reason="Fix section 3.",
        )
        LifecycleHistory.objects.create(
            revision=self.rev,
            previous_status=DocumentRevision.IN_REVIEW,
            new_status=DocumentRevision.DRAFT,
            action=LifecycleHistory.APPROVAL_REJECTED,
            acted_by=self.approver,
            reason="Wrong limits.",
        )
        self.assertEqual(self.rev.lifecycle_history.count(), 2)


# ---------------------------------------------------------------------------
# Submission and cycle management
# ---------------------------------------------------------------------------


class SubmissionCycleTests(WorkflowTestCase):
    def test_first_submission_increments_cycle_from_zero_to_one(self):
        self.submit()
        self.rev.refresh_from_db()
        self.assertEqual(self.rev.status, DocumentRevision.IN_REVIEW)
        self.assertEqual(self.rev.current_workflow_cycle, 1)
        history = self.rev.lifecycle_history.get()
        self.assertEqual(history.action, LifecycleHistory.REVIEW_SUBMITTED)
        self.assertEqual(history.acted_by, self.author)
        self.assertEqual(history.previous_status, DocumentRevision.DRAFT)
        self.assertEqual(history.new_status, DocumentRevision.IN_REVIEW)

    def test_submission_with_reviewer_creates_task_for_new_cycle(self):
        task = services.submit_revision_for_review(
            revision=self.rev,
            user=self.controller,
            reviewer=self.reviewer,
            assignment_reason="Assigned at submission",
        )
        self.rev.refresh_from_db()
        self.assertEqual(self.rev.current_workflow_cycle, 1)
        self.assertEqual(task.cycle_sequence, 1)
        self.assertEqual(task.status, WorkflowTask.PENDING)
        self.assertEqual(task.assigning_user, self.controller)
        self.assertEqual(task.assigned_to, self.reviewer)

    def test_submission_without_reviewer_is_rejected_without_side_effects(self):
        with self.assertRaises(services.WorkflowValidationError):
            services.submit_for_review(
                revision=self.rev, user=self.author, reviewer=None
            )
        self.rev.refresh_from_db()
        self.assertEqual(self.rev.status, DocumentRevision.DRAFT)
        self.assertEqual(self.rev.current_workflow_cycle, 0)
        self.assertEqual(WorkflowTask.objects.count(), 0)
        self.assertEqual(self.rev.lifecycle_history.count(), 0)

    def test_submit_revision_for_review_requires_a_reviewer(self):
        with self.assertRaises(services.WorkflowValidationError):
            services.submit_revision_for_review(
                revision=self.rev, user=self.controller, reviewer=None
            )
        self.rev.refresh_from_db()
        self.assertEqual(self.rev.status, DocumentRevision.DRAFT)
        self.assertEqual(self.rev.current_workflow_cycle, 0)

    def test_author_submits_with_selected_reviewer(self):
        task = self.submit(reviewer=self.reviewer)
        self.rev.refresh_from_db()
        self.assertEqual(self.rev.status, DocumentRevision.IN_REVIEW)
        self.assertEqual(self.rev.current_workflow_cycle, 1)
        self.assertEqual(task.task_type, WorkflowTask.REVIEW)
        self.assertEqual(task.assigned_to, self.reviewer)
        self.assertEqual(task.assigning_user, self.author)
        self.assertEqual(task.cycle_sequence, 1)
        self.assertEqual(task.status, WorkflowTask.PENDING)

    def test_failed_task_creation_rolls_back_the_whole_submission(self):
        # ``member`` has no Document Reviewer role, so assignment fails after
        # the revision has already been transitioned inside the transaction.
        with self.assertRaises(services.WorkflowValidationError):
            services.submit_revision_for_review(
                revision=self.rev,
                user=self.controller,
                reviewer=self.member,
            )
        self.rev.refresh_from_db()
        self.assertEqual(self.rev.status, DocumentRevision.DRAFT)
        self.assertEqual(self.rev.current_workflow_cycle, 0)
        self.assertEqual(self.rev.lifecycle_history.count(), 0)
        self.assertEqual(WorkflowTask.objects.count(), 0)

    def test_invalid_state_submission_fails_without_changing_cycle(self):
        self.submit()
        with self.assertRaises(services.WorkflowStateError):
            self.submit()
        self.rev.refresh_from_db()
        self.assertEqual(self.rev.current_workflow_cycle, 1)
        self.assertEqual(self.rev.lifecycle_history.count(), 1)

    def test_duplicate_submission_does_not_create_duplicate_tasks(self):
        task = self.submitted_with_review()
        with self.assertRaises(services.WorkflowStateError):
            services.submit_revision_for_review(
                revision=self.rev,
                user=self.controller,
                reviewer=self.reviewer_two,
            )
        self.assertEqual(
            WorkflowTask.objects.filter(
                revision=self.rev, status=WorkflowTask.PENDING
            ).count(),
            1,
        )
        self.assertEqual(WorkflowTask.objects.get(pk=task.pk).status,
                         WorkflowTask.PENDING)

    def test_resubmission_after_request_changes_increments_cycle(self):
        task = self.submitted_with_review()
        services.complete_review_task(
            task=task,
            user=self.reviewer,
            decision=WorkflowTask.REQUEST_CHANGES,
            comments="Please correct section 3.",
        )
        self.rev.refresh_from_db()
        self.assertEqual(self.rev.status, DocumentRevision.DRAFT)
        self.assertEqual(self.rev.current_workflow_cycle, 1)

        self.submit()
        self.rev.refresh_from_db()
        self.assertEqual(self.rev.status, DocumentRevision.IN_REVIEW)
        self.assertEqual(self.rev.current_workflow_cycle, 2)

    def test_resubmission_after_withdrawal_increments_cycle_once(self):
        self.submit()
        services.withdraw_from_review(
            revision=self.rev, user=self.author, reason="Scope changed."
        )
        self.rev.refresh_from_db()
        self.assertEqual(self.rev.status, DocumentRevision.DRAFT)
        self.assertEqual(self.rev.current_workflow_cycle, 1)

        self.submit()
        self.rev.refresh_from_db()
        self.assertEqual(self.rev.current_workflow_cycle, 2)

    def test_resubmission_after_approval_rejection_increments_cycle(self):
        self.accepted_review()
        approval = self.assign_approver()
        services.complete_approval_task(
            task=approval,
            user=self.approver,
            decision=WorkflowTask.REJECT,
            comments="Limits are wrong.",
        )
        self.rev.refresh_from_db()
        self.assertEqual(self.rev.status, DocumentRevision.DRAFT)
        self.assertEqual(self.rev.current_workflow_cycle, 1)

        self.submit()
        self.rev.refresh_from_db()
        self.assertEqual(self.rev.current_workflow_cycle, 2)

    def test_inactive_user_cannot_submit(self):
        with self.assertRaises(services.WorkflowPermissionDenied):
            self.submit(user=self.inactive_reviewer)
        self.rev.refresh_from_db()
        self.assertEqual(self.rev.current_workflow_cycle, 0)

    def test_new_revision_starts_its_own_cycle(self):
        services.add_revision(
            document=self.document,
            uploaded_file=uploaded_file("second.pdf", b"second"),
            revision_label="2.0",
            change_summary="Second revision.",
            uploaded_by=self.author,
        )
        second = DocumentRevision.objects.get(
            document=self.document, sequence=2
        )
        self.assertEqual(second.current_workflow_cycle, 0)
        services.submit_for_review(
            revision=second, user=self.author, reviewer=self.reviewer
        )
        second.refresh_from_db()
        self.assertEqual(second.current_workflow_cycle, 1)
        self.rev.refresh_from_db()
        self.assertEqual(self.rev.current_workflow_cycle, 0)

    def test_author_cannot_submit_cross_department_reviewer(self):
        with self.assertRaises(services.WorkflowValidationError):
            services.submit_revision_for_review(
                revision=self.rev,
                user=self.author,
                reviewer=self.reviewer_qc,
            )
        self.rev.refresh_from_db()
        self.assertEqual(self.rev.status, DocumentRevision.DRAFT)
        self.assertEqual(self.rev.current_workflow_cycle, 0)
        self.assertEqual(self.rev.lifecycle_history.count(), 0)
        self.assertEqual(WorkflowTask.objects.count(), 0)

    def test_manager_can_submit_cross_department_reviewer(self):
        # Document managers intentionally retain cross-department assignment.
        task = services.submit_revision_for_review(
            revision=self.rev,
            user=self.controller,
            reviewer=self.reviewer_qc,
        )
        self.assertEqual(task.assigned_to, self.reviewer_qc)
        self.assertEqual(task.assigning_user, self.controller)
        self.assertEqual(task.cycle_sequence, 1)
        self.assertEqual(task.status, WorkflowTask.PENDING)
        self.assertFalse(
            policies.can_view_document(self.reviewer_qc, self.rev.document)
        )
        self.assertTrue(
            policies.can_start_workflow_task(self.reviewer_qc, task)
        )


# ---------------------------------------------------------------------------
# Review decisions
# ---------------------------------------------------------------------------


class ReviewDecisionTests(WorkflowTestCase):
    def test_assigned_reviewer_can_start_and_complete_review(self):
        task = self.submitted_with_review()
        services.start_workflow_task(task=task, user=self.reviewer)
        task.refresh_from_db()
        self.assertEqual(task.status, WorkflowTask.IN_PROGRESS)
        self.assertIsNotNone(task.started_at)

        services.complete_review_task(
            task=task,
            user=self.reviewer,
            decision=WorkflowTask.ACCEPT,
            comments="Approved.",
        )
        task.refresh_from_db()
        self.assertEqual(task.status, WorkflowTask.COMPLETED)
        self.assertEqual(task.decision, WorkflowTask.ACCEPT)
        self.assertEqual(task.acted_by, self.reviewer)
        self.assertEqual(task.comments, "Approved.")
        self.assertIsNotNone(task.completed_at)

    def test_another_user_cannot_start_the_task(self):
        task = self.submitted_with_review()
        with self.assertRaises(services.WorkflowPermissionDenied):
            services.start_workflow_task(task=task, user=self.reviewer_two)

    def test_unassigned_reviewer_cannot_complete_the_task(self):
        task = self.submitted_with_review()
        with self.assertRaises(services.WorkflowPermissionDenied):
            services.complete_review_task(
                task=task,
                user=self.reviewer_two,
                decision=WorkflowTask.ACCEPT,
            )
        task.refresh_from_db()
        self.assertEqual(task.status, WorkflowTask.PENDING)

    def test_ordinary_user_cannot_complete_the_task(self):
        task = self.submitted_with_review()
        with self.assertRaises(services.WorkflowPermissionDenied):
            services.complete_review_task(
                task=task, user=self.member, decision=WorkflowTask.ACCEPT
            )

    def test_administrator_cannot_complete_someone_elses_task(self):
        task = self.submitted_with_review()
        with self.assertRaises(services.WorkflowPermissionDenied):
            services.complete_review_task(
                task=task, user=self.controller, decision=WorkflowTask.ACCEPT
            )

    def test_author_cannot_complete_a_task_on_their_own_revision(self):
        # Bypass assignment validation to prove the completion check stands on
        # its own.
        task = WorkflowTask.objects.create(
            revision=self.rev,
            task_type=WorkflowTask.REVIEW,
            assigned_to=self.author,
            assigning_user=self.controller,
            cycle_sequence=1,
            status=WorkflowTask.PENDING,
        )
        self.rev.status = DocumentRevision.IN_REVIEW
        self.rev.current_workflow_cycle = 1
        self.rev.save(update_fields=["status", "current_workflow_cycle"])

        with self.assertRaises(services.WorkflowPermissionDenied):
            services.complete_review_task(
                task=task, user=self.author, decision=WorkflowTask.ACCEPT
            )

    def test_accepting_review_leaves_revision_in_review(self):
        self.accepted_review()
        self.rev.refresh_from_db()
        self.assertEqual(self.rev.status, DocumentRevision.IN_REVIEW)
        self.assertEqual(self.rev.current_workflow_cycle, 1)
        self.assertEqual(self.rev.lifecycle_history.count(), 1)

    def test_requesting_changes_returns_revision_to_draft(self):
        task = self.submitted_with_review()
        services.complete_review_task(
            task=task,
            user=self.reviewer,
            decision=WorkflowTask.REQUEST_CHANGES,
            comments="Correct the validation section.",
        )
        self.rev.refresh_from_db()
        self.assertEqual(self.rev.status, DocumentRevision.DRAFT)
        self.assertEqual(self.rev.current_workflow_cycle, 1)

    def test_requesting_changes_writes_the_dedicated_history_event(self):
        task = self.submitted_with_review()
        services.complete_review_task(
            task=task,
            user=self.reviewer,
            decision=WorkflowTask.REQUEST_CHANGES,
            comments="Correct the validation section.",
        )
        history = self.rev.lifecycle_history.order_by("-pk").first()
        self.assertEqual(
            history.action, LifecycleHistory.REVIEW_CHANGES_REQUESTED
        )
        self.assertEqual(history.previous_status, DocumentRevision.IN_REVIEW)
        self.assertEqual(history.new_status, DocumentRevision.DRAFT)
        self.assertEqual(history.acted_by, self.reviewer)
        self.assertEqual(history.reason, "Correct the validation section.")
        self.assertNotEqual(history.action, LifecycleHistory.REVIEW_WITHDRAWN)

    def test_requesting_changes_requires_comments(self):
        task = self.submitted_with_review()
        with self.assertRaises(services.WorkflowValidationError):
            services.complete_review_task(
                task=task,
                user=self.reviewer,
                decision=WorkflowTask.REQUEST_CHANGES,
                comments="   ",
            )
        task.refresh_from_db()
        self.assertEqual(task.status, WorkflowTask.PENDING)
        self.rev.refresh_from_db()
        self.assertEqual(self.rev.status, DocumentRevision.IN_REVIEW)

    def test_invalid_review_decision_is_rejected(self):
        task = self.submitted_with_review()
        with self.assertRaises(services.WorkflowValidationError):
            services.complete_review_task(
                task=task,
                user=self.reviewer,
                decision=WorkflowTask.REJECT,
            )

    def test_completed_review_cannot_be_completed_again(self):
        task = self.accepted_review()
        with self.assertRaises(services.WorkflowStateError):
            services.complete_review_task(
                task=task,
                user=self.reviewer,
                decision=WorkflowTask.ACCEPT,
            )
        self.assertEqual(
            self.rev.lifecycle_history.filter(
                action=LifecycleHistory.REVIEW_CHANGES_REQUESTED
            ).count(),
            0,
        )

    def test_starting_a_completed_task_fails(self):
        task = self.accepted_review()
        with self.assertRaises(services.WorkflowStateError):
            services.start_workflow_task(task=task, user=self.reviewer)

    def test_request_changes_does_not_create_another_review_task(self):
        task = self.submitted_with_review()
        services.complete_review_task(
            task=task,
            user=self.reviewer,
            decision=WorkflowTask.REQUEST_CHANGES,
            comments="Rework.",
        )
        self.assertEqual(
            WorkflowTask.objects.filter(revision=self.rev).count(), 1
        )

    # -- H1/L3 under-lock revalidation ----------------------------------
    def test_start_requires_current_reviewer_role(self):
        task = self.submitted_with_review()
        self.reviewer.groups.remove(
            Group.objects.get(name="Document Reviewer")
        )
        with self.assertRaises(services.WorkflowPermissionDenied):
            services.start_workflow_task(task=task, user=self.reviewer)
        task.refresh_from_db()
        self.assertEqual(task.status, WorkflowTask.PENDING)

    def test_completion_requires_current_reviewer_role(self):
        task = self.submitted_with_review()
        self.reviewer.groups.remove(
            Group.objects.get(name="Document Reviewer")
        )
        with self.assertRaises(services.WorkflowPermissionDenied):
            services.complete_review_task(
                task=task,
                user=self.reviewer,
                decision=WorkflowTask.ACCEPT,
            )
        task.refresh_from_db()
        self.assertEqual(task.status, WorkflowTask.PENDING)
        self.rev.refresh_from_db()
        self.assertEqual(self.rev.status, DocumentRevision.IN_REVIEW)

    def test_start_rejects_inactive_user(self):
        task = self.submitted_with_review()
        User.objects.filter(pk=self.reviewer.pk).update(is_active=False)
        self.reviewer.refresh_from_db()
        with self.assertRaises(services.WorkflowPermissionDenied):
            services.start_workflow_task(task=task, user=self.reviewer)
        task.refresh_from_db()
        self.assertEqual(task.status, WorkflowTask.PENDING)

    def test_completion_rejects_inactive_user(self):
        task = self.submitted_with_review()
        User.objects.filter(pk=self.reviewer.pk).update(is_active=False)
        self.reviewer.refresh_from_db()
        with self.assertRaises(services.WorkflowPermissionDenied):
            services.complete_review_task(
                task=task,
                user=self.reviewer,
                decision=WorkflowTask.ACCEPT,
            )
        task.refresh_from_db()
        self.assertEqual(task.status, WorkflowTask.PENDING)

    def test_start_and_completion_reject_stale_cycle(self):
        task = self.submitted_with_review()
        DocumentRevision.objects.filter(pk=self.rev.pk).update(
            current_workflow_cycle=2
        )
        with self.assertRaises(services.WorkflowStateError):
            services.start_workflow_task(task=task, user=self.reviewer)
        with self.assertRaises(services.WorkflowStateError):
            services.complete_review_task(
                task=task,
                user=self.reviewer,
                decision=WorkflowTask.ACCEPT,
            )
        task.refresh_from_db()
        self.assertEqual(task.status, WorkflowTask.PENDING)

    def test_start_and_completion_reject_draft_revision(self):
        task = self.submitted_with_review()
        DocumentRevision.objects.filter(pk=self.rev.pk).update(
            status=DocumentRevision.DRAFT
        )
        with self.assertRaises(services.WorkflowStateError):
            services.start_workflow_task(task=task, user=self.reviewer)
        with self.assertRaises(services.WorkflowStateError):
            services.complete_review_task(
                task=task,
                user=self.reviewer,
                decision=WorkflowTask.ACCEPT,
            )
        task.refresh_from_db()
        self.assertEqual(task.status, WorkflowTask.PENDING)

    def test_start_and_completion_require_current_assignment(self):
        task = self.submitted_with_review()
        WorkflowTask.objects.filter(pk=task.pk).update(
            assigned_to=self.reviewer_two
        )
        with self.assertRaises(services.WorkflowPermissionDenied):
            services.start_workflow_task(task=task, user=self.reviewer)
        with self.assertRaises(services.WorkflowPermissionDenied):
            services.complete_review_task(
                task=task,
                user=self.reviewer,
                decision=WorkflowTask.ACCEPT,
            )
        task.refresh_from_db()
        self.assertEqual(task.status, WorkflowTask.PENDING)

    def test_already_in_progress_start_still_validates_current_role(self):
        task = self.submitted_with_review()
        services.start_workflow_task(task=task, user=self.reviewer)
        self.reviewer.groups.remove(
            Group.objects.get(name="Document Reviewer")
        )
        with self.assertRaises(services.WorkflowPermissionDenied):
            services.start_workflow_task(task=task, user=self.reviewer)
        task.refresh_from_db()
        self.assertEqual(task.status, WorkflowTask.IN_PROGRESS)

    def test_already_in_progress_start_rejects_stale_cycle(self):
        task = self.submitted_with_review()
        services.start_workflow_task(task=task, user=self.reviewer)
        DocumentRevision.objects.filter(pk=self.rev.pk).update(
            current_workflow_cycle=2
        )
        with self.assertRaises(services.WorkflowStateError):
            services.start_workflow_task(task=task, user=self.reviewer)
        task.refresh_from_db()
        self.assertEqual(task.status, WorkflowTask.IN_PROGRESS)

    def test_already_in_progress_start_rejects_reassignment(self):
        task = self.submitted_with_review()
        services.start_workflow_task(task=task, user=self.reviewer)
        WorkflowTask.objects.filter(pk=task.pk).update(
            assigned_to=self.reviewer_two
        )
        with self.assertRaises(services.WorkflowPermissionDenied):
            services.start_workflow_task(task=task, user=self.reviewer)
        task.refresh_from_db()
        self.assertEqual(task.status, WorkflowTask.IN_PROGRESS)

    def test_already_in_progress_start_rejects_inactive_membership(self):
        task = self.submitted_with_review()
        services.start_workflow_task(task=task, user=self.reviewer)
        DepartmentMembership.objects.filter(
            user=self.reviewer, department=self.qa
        ).update(is_active=False, is_primary=False)
        with self.assertRaises(services.WorkflowPermissionDenied):
            services.start_workflow_task(task=task, user=self.reviewer)
        task.refresh_from_db()
        self.assertEqual(task.status, WorkflowTask.IN_PROGRESS)

    # -- M2 task-scoped cross-department access -------------------------
    def test_cross_department_assignee_can_act_without_document_view(self):
        rev = self.in_review_without_task()
        task = services.assign_reviewer(
            revision=rev,
            reviewer=self.reviewer_qc,
            actor=self.controller,
            reason="Cross-department review.",
        )
        self.assertFalse(
            policies.can_view_document(self.reviewer_qc, rev.document)
        )
        self.assertTrue(policies.can_view_workflow_task(self.reviewer_qc, task))
        self.assertTrue(policies.can_start_workflow_task(self.reviewer_qc, task))
        self.assertTrue(
            policies.can_complete_workflow_task(self.reviewer_qc, task)
        )
        self.assertTrue(
            policies.can_download_revision(self.reviewer_qc, rev)
        )
        self.assertIn(
            task.pk,
            list(
                policies.visible_workflow_tasks(self.reviewer_qc).values_list(
                    "pk", flat=True
                )
            ),
        )

        services.start_workflow_task(task=task, user=self.reviewer_qc)
        services.complete_review_task(
            task=task,
            user=self.reviewer_qc,
            decision=WorkflowTask.ACCEPT,
            comments="Accepted across departments.",
        )
        task.refresh_from_db()
        self.assertEqual(task.status, WorkflowTask.COMPLETED)
        self.assertFalse(
            policies.can_view_workflow_task(self.reviewer_qc, task)
        )
        self.assertFalse(
            policies.can_download_revision(self.reviewer_qc, rev)
        )
        self.assertFalse(
            policies.visible_workflow_tasks(self.reviewer_qc).exists()
        )
        # Revocation is task-scoped; the revision itself remains in review.
        rev.refresh_from_db()
        self.assertEqual(rev.status, DocumentRevision.IN_REVIEW)

    # -- L1 cancellation on request changes ------------------------------
    def test_request_changes_cancels_remaining_active_tasks(self):
        task = self.submitted_with_review()
        extra_approval = WorkflowTask.objects.create(
            revision=self.rev,
            task_type=WorkflowTask.APPROVAL,
            assigned_to=self.approver,
            assigning_user=self.controller,
            cycle_sequence=1,
            status=WorkflowTask.PENDING,
        )
        extra_next_cycle = WorkflowTask.objects.create(
            revision=self.rev,
            task_type=WorkflowTask.REVIEW,
            assigned_to=self.reviewer_two,
            assigning_user=self.controller,
            cycle_sequence=2,
            status=WorkflowTask.PENDING,
        )
        services.complete_review_task(
            task=task,
            user=self.reviewer,
            decision=WorkflowTask.REQUEST_CHANGES,
            comments="Cancel the remaining work.",
        )
        task.refresh_from_db()
        self.assertEqual(task.status, WorkflowTask.COMPLETED)
        self.assertEqual(task.decision, WorkflowTask.REQUEST_CHANGES)
        for other in (extra_approval, extra_next_cycle):
            other.refresh_from_db()
            self.assertEqual(other.status, WorkflowTask.CANCELLED)
            self.assertIsNotNone(other.cancelled_at)
        self.rev.refresh_from_db()
        self.assertEqual(self.rev.status, DocumentRevision.DRAFT)
        self.assertEqual(
            self.rev.lifecycle_history.filter(
                action=LifecycleHistory.REVIEW_CHANGES_REQUESTED
            ).count(),
            1,
        )


# ---------------------------------------------------------------------------
# Approval decisions
# ---------------------------------------------------------------------------


class ApprovalDecisionTests(WorkflowTestCase):
    def test_approval_cannot_be_assigned_before_review_acceptance(self):
        self.submitted_with_review()
        with self.assertRaises(services.WorkflowStateError):
            self.assign_approver()
        self.assertFalse(
            WorkflowTask.objects.filter(
                revision=self.rev, task_type=WorkflowTask.APPROVAL
            ).exists()
        )

    def test_approval_can_be_assigned_after_review_acceptance(self):
        self.accepted_review()
        task = self.assign_approver()
        self.assertEqual(task.task_type, WorkflowTask.APPROVAL)
        self.assertEqual(task.cycle_sequence, 1)
        self.assertEqual(task.assigned_to, self.approver)

    def test_reviewer_cannot_be_the_approver_of_the_same_cycle(self):
        # ``both_roles`` holds both roles and completed the review.
        task = self.submitted_with_review(reviewer=self.both_roles)
        services.complete_review_task(
            task=task,
            user=self.both_roles,
            decision=WorkflowTask.ACCEPT,
        )
        with self.assertRaises(services.WorkflowValidationError):
            self.assign_approver(approver=self.both_roles)
        self.assertFalse(
            WorkflowTask.objects.filter(
                revision=self.rev, task_type=WorkflowTask.APPROVAL
            ).exists()
        )

    def test_author_cannot_be_assigned_as_approver(self):
        self.accepted_review()
        with self.assertRaises(services.WorkflowValidationError):
            self.assign_approver(approver=self.author)

    def test_reviewer_cannot_complete_approval_of_their_own_review(self):
        self.accepted_review()
        # Force an approval task onto the reviewer to prove the completion
        # check is independent of assignment validation.
        task = WorkflowTask.objects.create(
            revision=self.rev,
            task_type=WorkflowTask.APPROVAL,
            assigned_to=self.reviewer,
            assigning_user=self.controller,
            cycle_sequence=1,
            status=WorkflowTask.PENDING,
        )
        with self.assertRaises(services.WorkflowPermissionDenied):
            services.complete_approval_task(
                task=task,
                user=self.reviewer,
                decision=WorkflowTask.ACCEPT,
            )

    def test_unassigned_approver_cannot_complete(self):
        self.accepted_review()
        task = self.assign_approver()
        with self.assertRaises(services.WorkflowPermissionDenied):
            services.complete_approval_task(
                task=task,
                user=self.approver_two,
                decision=WorkflowTask.ACCEPT,
            )

    def test_approval_acceptance_leaves_revision_in_review(self):
        self.accepted_review()
        task = self.assign_approver()
        services.complete_approval_task(
            task=task,
            user=self.approver,
            decision=WorkflowTask.ACCEPT,
            comments="Approved.",
        )
        self.rev.refresh_from_db()
        self.assertEqual(self.rev.status, DocumentRevision.IN_REVIEW)
        self.assertEqual(self.rev.current_workflow_cycle, 1)
        task.refresh_from_db()
        self.assertEqual(task.status, WorkflowTask.COMPLETED)
        self.assertEqual(task.decision, WorkflowTask.ACCEPT)
        self.assertEqual(task.acted_by, self.approver)

    def test_approval_rejection_returns_revision_to_draft(self):
        self.accepted_review()
        task = self.assign_approver()
        services.complete_approval_task(
            task=task,
            user=self.approver,
            decision=WorkflowTask.REJECT,
            comments="Limits are wrong.",
        )
        self.rev.refresh_from_db()
        self.assertEqual(self.rev.status, DocumentRevision.DRAFT)
        self.assertEqual(self.rev.current_workflow_cycle, 1)

        history = self.rev.lifecycle_history.order_by("-pk").first()
        self.assertEqual(history.action, LifecycleHistory.APPROVAL_REJECTED)
        self.assertEqual(history.previous_status, DocumentRevision.IN_REVIEW)
        self.assertEqual(history.new_status, DocumentRevision.DRAFT)
        self.assertEqual(history.acted_by, self.approver)
        self.assertEqual(history.reason, "Limits are wrong.")

    def test_rejection_requires_comments(self):
        self.accepted_review()
        task = self.assign_approver()
        with self.assertRaises(services.WorkflowValidationError):
            services.complete_approval_task(
                task=task,
                user=self.approver,
                decision=WorkflowTask.REJECT,
                comments="",
            )
        task.refresh_from_db()
        self.assertEqual(task.status, WorkflowTask.PENDING)

    def test_completed_approval_cannot_be_completed_again(self):
        self.accepted_review()
        task = self.assign_approver()
        services.complete_approval_task(
            task=task,
            user=self.approver,
            decision=WorkflowTask.ACCEPT,
        )
        with self.assertRaises(services.WorkflowStateError):
            services.complete_approval_task(
                task=task,
                user=self.approver,
                decision=WorkflowTask.REJECT,
                comments="Changed my mind.",
            )

    def test_approval_cannot_complete_without_an_accepted_review(self):
        self.submit()
        task = WorkflowTask.objects.create(
            revision=self.rev,
            task_type=WorkflowTask.APPROVAL,
            assigned_to=self.approver,
            assigning_user=self.controller,
            cycle_sequence=1,
            status=WorkflowTask.PENDING,
        )
        with self.assertRaises(services.WorkflowStateError):
            services.complete_approval_task(
                task=task,
                user=self.approver,
                decision=WorkflowTask.ACCEPT,
            )

    def test_approval_completion_requires_current_approver_role(self):
        self.accepted_review()
        task = self.assign_approver()
        self.approver.groups.remove(
            Group.objects.get(name="Document Approver")
        )
        with self.assertRaises(services.WorkflowPermissionDenied):
            services.complete_approval_task(
                task=task,
                user=self.approver,
                decision=WorkflowTask.ACCEPT,
            )
        task.refresh_from_db()
        self.assertEqual(task.status, WorkflowTask.PENDING)

    def test_approval_completion_rejects_stale_cycle(self):
        self.accepted_review()
        task = self.assign_approver()
        DocumentRevision.objects.filter(pk=self.rev.pk).update(
            current_workflow_cycle=2
        )
        with self.assertRaises(services.WorkflowStateError):
            services.complete_approval_task(
                task=task,
                user=self.approver,
                decision=WorkflowTask.ACCEPT,
            )
        task.refresh_from_db()
        self.assertEqual(task.status, WorkflowTask.PENDING)

    def test_approval_rejection_cancels_remaining_active_tasks(self):
        self.accepted_review()
        task = self.assign_approver()
        extra_review = WorkflowTask.objects.create(
            revision=self.rev,
            task_type=WorkflowTask.REVIEW,
            assigned_to=self.reviewer_two,
            assigning_user=self.controller,
            cycle_sequence=1,
            status=WorkflowTask.PENDING,
        )
        extra_next_cycle = WorkflowTask.objects.create(
            revision=self.rev,
            task_type=WorkflowTask.APPROVAL,
            assigned_to=self.approver_two,
            assigning_user=self.controller,
            cycle_sequence=2,
            status=WorkflowTask.PENDING,
        )
        services.complete_approval_task(
            task=task,
            user=self.approver,
            decision=WorkflowTask.REJECT,
            comments="Reject and cancel remaining work.",
        )
        task.refresh_from_db()
        self.assertEqual(task.status, WorkflowTask.COMPLETED)
        self.assertEqual(task.decision, WorkflowTask.REJECT)
        for other in (extra_review, extra_next_cycle):
            other.refresh_from_db()
            self.assertEqual(other.status, WorkflowTask.CANCELLED)
            self.assertIsNotNone(other.cancelled_at)
        self.rev.refresh_from_db()
        self.assertEqual(self.rev.status, DocumentRevision.DRAFT)
        self.assertEqual(
            self.rev.lifecycle_history.filter(
                action=LifecycleHistory.APPROVAL_REJECTED
            ).count(),
            1,
        )


# ---------------------------------------------------------------------------
# Assignment and reassignment
# ---------------------------------------------------------------------------


class AssignmentTests(WorkflowTestCase):
    def test_controller_can_assign_a_reviewer(self):
        self.in_review_without_task()
        task = self.assign_reviewer(actor=self.controller)
        self.assertEqual(task.assigned_to, self.reviewer)
        self.assertEqual(task.assigning_user, self.controller)
        self.assertEqual(task.cycle_sequence, 1)

    def test_dms_administrator_can_assign_a_reviewer(self):
        self.in_review_without_task()
        task = self.assign_reviewer(actor=self.dms_admin)
        self.assertEqual(task.assigned_to, self.reviewer)

    def test_document_author_cannot_assign_a_reviewer_separately(self):
        self.in_review_without_task()
        with self.assertRaises(services.WorkflowPermissionDenied):
            self.assign_reviewer(actor=self.author)
        self.assertFalse(WorkflowTask.objects.exists())

    def test_ordinary_user_cannot_assign_a_reviewer(self):
        self.in_review_without_task()
        with self.assertRaises(services.WorkflowPermissionDenied):
            self.assign_reviewer(actor=self.member)
        self.assertFalse(WorkflowTask.objects.exists())

    def test_department_head_can_assign_inside_their_department(self):
        self.in_review_without_task()
        task = self.assign_reviewer(actor=self.head_qa)
        self.assertEqual(task.assigning_user, self.head_qa)

    def test_department_head_cannot_assign_outside_their_department(self):
        self.in_review_without_task()
        with self.assertRaises(services.WorkflowPermissionDenied):
            self.assign_reviewer(actor=self.head_qc)

    def test_inactive_user_cannot_be_assigned(self):
        self.in_review_without_task()
        with self.assertRaises(services.WorkflowValidationError):
            self.assign_reviewer(reviewer=self.inactive_reviewer)

    def test_user_without_the_role_cannot_be_assigned(self):
        self.in_review_without_task()
        with self.assertRaises(services.WorkflowValidationError):
            self.assign_reviewer(reviewer=self.member)

    def test_author_cannot_be_assigned_as_reviewer(self):
        self.in_review_without_task()
        with self.assertRaises(services.WorkflowValidationError):
            self.assign_reviewer(reviewer=self.author)

    def test_task_cannot_be_assigned_while_revision_is_draft(self):
        with self.assertRaises(services.WorkflowStateError):
            self.assign_reviewer()

    def test_second_active_assignment_is_rejected(self):
        self.in_review_without_task()
        self.assign_reviewer(reviewer=self.reviewer)
        with self.assertRaises(services.WorkflowStateError):
            self.assign_reviewer(reviewer=self.reviewer_two)
        self.assertEqual(
            WorkflowTask.objects.filter(status=WorkflowTask.PENDING).count(), 1
        )

    def test_reassignment_supersedes_and_creates_a_new_task(self):
        self.in_review_without_task()
        original = self.assign_reviewer(reviewer=self.reviewer)
        replacement = services.reassign_workflow_task(
            task=original,
            assignee=self.reviewer_two,
            actor=self.controller,
            reason="Reviewer on leave.",
        )
        original.refresh_from_db()
        self.assertEqual(original.status, WorkflowTask.SUPERSEDED)
        self.assertIsNotNone(original.superseded_at)
        # Original assignment identity is preserved unchanged.
        self.assertEqual(original.assigned_to, self.reviewer)
        self.assertEqual(original.assigning_user, self.controller)
        self.assertEqual(original.cycle_sequence, 1)

        self.assertEqual(replacement.status, WorkflowTask.PENDING)
        self.assertEqual(replacement.assigned_to, self.reviewer_two)
        self.assertEqual(replacement.assigning_user, self.controller)
        self.assertEqual(replacement.cycle_sequence, 1)
        self.assertEqual(replacement.assignment_reason, "Reviewer on leave.")

    def test_reassignment_cannot_leave_two_active_tasks(self):
        self.in_review_without_task()
        original = self.assign_reviewer(reviewer=self.reviewer)
        services.reassign_workflow_task(
            task=original, assignee=self.reviewer_two, actor=self.controller
        )
        self.assertEqual(
            WorkflowTask.objects.filter(
                revision=self.rev,
                task_type=WorkflowTask.REVIEW,
                cycle_sequence=1,
                status__in=WorkflowTask.ACTIVE_STATUSES,
            ).count(),
            1,
        )

    def test_completed_task_cannot_be_reassigned(self):
        task = self.accepted_review()
        with self.assertRaises(services.WorkflowStateError):
            services.reassign_workflow_task(
                task=task, assignee=self.reviewer_two, actor=self.controller
            )
        task.refresh_from_db()
        self.assertEqual(task.status, WorkflowTask.COMPLETED)
        self.assertEqual(task.assigned_to, self.reviewer)

    def test_ordinary_user_cannot_reassign(self):
        self.in_review_without_task()
        original = self.assign_reviewer()
        with self.assertRaises(services.WorkflowPermissionDenied):
            services.reassign_workflow_task(
                task=original, assignee=self.reviewer_two, actor=self.member
            )
        original.refresh_from_db()
        self.assertEqual(original.status, WorkflowTask.PENDING)

    def test_reassignment_to_the_same_user_is_allowed_but_creates_history(self):
        self.in_review_without_task()
        original = self.assign_reviewer()
        replacement = services.reassign_workflow_task(
            task=original, assignee=self.reviewer, actor=self.controller
        )
        self.assertNotEqual(original.pk, replacement.pk)
        self.assertEqual(
            WorkflowTask.objects.filter(revision=self.rev).count(), 2
        )

    def test_approver_reassignment_preserves_separation_of_duties(self):
        task = self.submitted_with_review(reviewer=self.both_roles)
        services.complete_review_task(
            task=task,
            user=self.both_roles,
            decision=WorkflowTask.ACCEPT,
        )
        approval = self.assign_approver(approver=self.approver)
        with self.assertRaises(services.WorkflowValidationError):
            services.reassign_workflow_task(
                task=approval,
                assignee=self.both_roles,
                actor=self.controller,
            )
        approval.refresh_from_db()
        self.assertEqual(approval.status, WorkflowTask.PENDING)
        self.assertEqual(approval.assigned_to, self.approver)

    # -- H2 actor-scoped assignee eligibility ---------------------------
    def test_department_head_cannot_assign_cross_department_reviewer(self):
        rev = self.in_review_without_task()
        with self.assertRaises(services.WorkflowValidationError):
            services.assign_reviewer(
                revision=rev,
                reviewer=self.reviewer_qc,
                actor=self.head_qa,
                reason="Out of department.",
            )
        self.assertFalse(WorkflowTask.objects.exists())

    def test_controller_can_assign_cross_department_reviewer(self):
        rev = self.in_review_without_task()
        task = services.assign_reviewer(
            revision=rev,
            reviewer=self.reviewer_qc,
            actor=self.controller,
            reason="Cross-department assignment.",
        )
        self.assertEqual(task.assigned_to, self.reviewer_qc)
        self.assertEqual(task.assigning_user, self.controller)
        self.assertEqual(task.cycle_sequence, 1)

    def test_active_reviewer_without_membership_cannot_be_assigned(self):
        no_membership = User.objects.create_user(
            username="workflow.no.membership", password=PASSWORD
        )
        no_membership.groups.add(
            Group.objects.get(name="Document Reviewer")
        )
        rev = self.in_review_without_task()
        with self.assertRaises(services.WorkflowValidationError):
            services.assign_reviewer(
                revision=rev,
                reviewer=no_membership,
                actor=self.controller,
                reason="No active membership.",
            )
        self.assertFalse(WorkflowTask.objects.exists())

    def test_department_head_validation_rejects_inactive_assignee(self):
        rev = self.in_review_without_task()
        with self.assertRaises(services.WorkflowValidationError):
            services.assign_reviewer(
                revision=rev,
                reviewer=self.inactive_reviewer,
                actor=self.head_qa,
                reason="Inactive assignee.",
            )
        self.assertFalse(WorkflowTask.objects.exists())

    # -- H3 completed phases and M3 stale-cycle reassignment ------------
    def test_completed_review_blocks_another_review_in_same_cycle(self):
        self.accepted_review()
        with self.assertRaises(services.WorkflowStateError):
            self.assign_reviewer(
                reviewer=self.reviewer_two, actor=self.controller
            )
        self.assertEqual(
            WorkflowTask.objects.filter(
                revision=self.rev,
                task_type=WorkflowTask.REVIEW,
                cycle_sequence=1,
            ).count(),
            1,
        )
        completed = WorkflowTask.objects.get(
            revision=self.rev, task_type=WorkflowTask.REVIEW
        )
        self.assertEqual(completed.status, WorkflowTask.COMPLETED)
        self.assertEqual(completed.decision, WorkflowTask.ACCEPT)

    def test_completed_approval_blocks_further_phase_tasks(self):
        self.accepted_review()
        approval = self.assign_approver()
        services.complete_approval_task(
            task=approval,
            user=self.approver,
            decision=WorkflowTask.ACCEPT,
        )
        with self.assertRaises(services.WorkflowStateError):
            self.assign_approver(
                approver=self.approver_two, actor=self.controller
            )
        with self.assertRaises(services.WorkflowStateError):
            self.assign_reviewer(
                reviewer=self.reviewer_two, actor=self.controller
            )
        self.assertEqual(
            WorkflowTask.objects.filter(revision=self.rev).count(), 2
        )
        approval.refresh_from_db()
        self.assertEqual(approval.status, WorkflowTask.COMPLETED)
        self.assertEqual(approval.decision, WorkflowTask.ACCEPT)

    def test_new_cycle_can_create_review_and_preserves_completed_row(self):
        old_task = self.submitted_with_review()
        services.complete_review_task(
            task=old_task,
            user=self.reviewer,
            decision=WorkflowTask.REQUEST_CHANGES,
            comments="Rework in the next cycle.",
        )
        old_task.refresh_from_db()
        new_task = self.submit(reviewer=self.reviewer_two)
        old_task.refresh_from_db()
        new_task.refresh_from_db()
        self.assertEqual(old_task.status, WorkflowTask.COMPLETED)
        self.assertEqual(old_task.decision, WorkflowTask.REQUEST_CHANGES)
        self.assertEqual(old_task.cycle_sequence, 1)
        self.assertEqual(new_task.status, WorkflowTask.PENDING)
        self.assertEqual(new_task.cycle_sequence, 2)
        self.assertEqual(new_task.assigned_to, self.reviewer_two)

    def test_reassign_rejects_active_task_when_cycle_has_completed_task(self):
        self.accepted_review()
        stale_active = WorkflowTask.objects.create(
            revision=self.rev,
            task_type=WorkflowTask.REVIEW,
            assigned_to=self.reviewer_two,
            assigning_user=self.controller,
            cycle_sequence=1,
            status=WorkflowTask.PENDING,
        )
        with self.assertRaises(services.WorkflowStateError):
            services.reassign_workflow_task(
                task=stale_active,
                assignee=self.reviewer,
                actor=self.controller,
                reason="Must not duplicate completed phase.",
            )
        stale_active.refresh_from_db()
        self.assertEqual(stale_active.status, WorkflowTask.PENDING)
        self.assertEqual(stale_active.assigned_to, self.reviewer_two)

    def test_reassign_rejects_stale_cycle_task_under_lock(self):
        task = self.submitted_with_review()
        DocumentRevision.objects.filter(pk=self.rev.pk).update(
            current_workflow_cycle=2
        )
        with self.assertRaises(services.WorkflowStateError):
            services.reassign_workflow_task(
                task=task,
                assignee=self.reviewer_two,
                actor=self.controller,
                reason="Stale cycle.",
            )
        task.refresh_from_db()
        self.assertEqual(task.status, WorkflowTask.PENDING)
        self.assertEqual(task.assigned_to, self.reviewer)
        self.assertEqual(
            WorkflowTask.objects.filter(revision=self.rev).count(), 1
        )


# ---------------------------------------------------------------------------
# Withdrawal
# ---------------------------------------------------------------------------


class WithdrawalTests(WorkflowTestCase):
    def test_author_can_withdraw_and_cycle_is_unchanged(self):
        self.submit()
        services.withdraw_from_review(
            revision=self.rev, user=self.author, reason="Scope changed."
        )
        self.rev.refresh_from_db()
        self.assertEqual(self.rev.status, DocumentRevision.DRAFT)
        self.assertEqual(self.rev.current_workflow_cycle, 1)
        history = self.rev.lifecycle_history.order_by("-pk").first()
        self.assertEqual(history.action, LifecycleHistory.REVIEW_WITHDRAWN)
        self.assertEqual(history.reason, "Scope changed.")

    def test_withdrawal_cancels_the_active_task(self):
        task = self.submitted_with_review()
        services.withdraw_from_review(
            revision=self.rev, user=self.author, reason="Scope changed."
        )
        task.refresh_from_db()
        self.assertEqual(task.status, WorkflowTask.CANCELLED)
        self.assertIsNotNone(task.cancelled_at)
        self.assertEqual(task.assigned_to, self.reviewer)

    def test_cancelled_task_cannot_be_completed_after_withdrawal(self):
        task = self.submitted_with_review()
        services.withdraw_from_review(
            revision=self.rev, user=self.author, reason="Scope changed."
        )
        with self.assertRaises(services.WorkflowStateError):
            services.complete_review_task(
                task=task, user=self.reviewer, decision=WorkflowTask.ACCEPT
            )

    def test_another_user_cannot_withdraw(self):
        self.submit()
        with self.assertRaises(services.WorkflowPermissionDenied):
            services.withdraw_from_review(
                revision=self.rev, user=self.member, reason="Not mine."
            )
        self.rev.refresh_from_db()
        self.assertEqual(self.rev.status, DocumentRevision.IN_REVIEW)

    def test_withdrawal_requires_a_reason(self):
        self.submit()
        with self.assertRaises(services.WorkflowValidationError):
            services.withdraw_from_review(
                revision=self.rev, user=self.author, reason="  "
            )
        self.rev.refresh_from_db()
        self.assertEqual(self.rev.status, DocumentRevision.IN_REVIEW)

    def test_duplicate_withdrawal_fails_without_duplicate_history(self):
        self.submit()
        services.withdraw_from_review(
            revision=self.rev, user=self.author, reason="Scope changed."
        )
        with self.assertRaises(services.WorkflowStateError):
            services.withdraw_from_review(
                revision=self.rev, user=self.author, reason="Again."
            )
        self.rev.refresh_from_db()
        self.assertEqual(self.rev.lifecycle_history.count(), 2)
        self.assertEqual(
            self.rev.lifecycle_history.filter(
                action=LifecycleHistory.REVIEW_WITHDRAWN
            ).count(),
            1,
        )


# ---------------------------------------------------------------------------
# Concurrency (PostgreSQL row locks)
# ---------------------------------------------------------------------------


class WorkflowConcurrencyTestCase(TransactionTestCase):
    """Deterministic concurrency tests using real PostgreSQL row locks."""

    # A TransactionTestCase flushes all tables after each test. Restoring the
    # serialized post-migration state preserves the categories seeded by
    # migration 0002 for the rest of the suite.
    serialized_rollback = True

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        if connections["default"].vendor != "postgresql":
            raise unittest.SkipTest("Row-lock tests require PostgreSQL.")

    @classmethod
    def tearDownClass(cls):
        super().tearDownClass()
        # The final TransactionTestCase teardown flushes every table. Reload
        # the serialized post-migration state so repeated --keepdb runs still
        # see migration-seeded reference data (such as document categories).
        connection = connections["default"]
        contents = getattr(connection, "_test_serialized_contents", None)
        if contents:
            connection.creation.deserialize_db_from_string(contents)

    def setUp(self):
        call_command("provision_roles")
        self.department = Department.objects.create(
            name="Concurrency QA", code="CQA"
        )
        category, _ = DocumentCategory.objects.get_or_create(name="SOP")

        self.author = User.objects.create_user(
            username="conc.author", password=PASSWORD
        )
        self.controller = User.objects.create_user(
            username="conc.controller", password=PASSWORD
        )
        self.reviewer = User.objects.create_user(
            username="conc.reviewer", password=PASSWORD
        )
        self.reviewer_two = User.objects.create_user(
            username="conc.reviewer2", password=PASSWORD
        )
        for user, group in (
            (self.author, "Document Author"),
            (self.controller, "Document Controller"),
            (self.reviewer, "Document Reviewer"),
            (self.reviewer_two, "Document Reviewer"),
        ):
            user.groups.add(Group.objects.get(name=group))
            DepartmentMembership.objects.create(
                user=user, department=self.department, is_primary=True
            )

        self.document = Document.objects.create(
            document_number="CONC-001",
            title="Concurrency document",
            category=category,
            department=self.department,
            owner=self.author,
            created_by=self.author,
        )
        self.revision = DocumentRevision.objects.create(
            document=self.document,
            sequence=1,
            revision_label="1.0",
            file=uploaded_file("conc.pdf"),
            change_summary="Initial.",
            uploaded_by=self.author,
        )

    def run_concurrently(self, worker, count=2, timeout=30):
        barrier = threading.Barrier(count)
        results: list[str] = []
        results_lock = threading.Lock()

        def wrapped(index):
            barrier.wait()
            outcome = "ok"
            try:
                worker(index)
            except Exception as exc:  # noqa: BLE001 - outcome is asserted
                outcome = type(exc).__name__
            finally:
                connections.close_all()
            with results_lock:
                results.append(outcome)

        threads = [
            threading.Thread(target=wrapped, args=(index,), daemon=True)
            for index in range(count)
        ]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join(timeout=timeout)

        self.assertFalse(
            any(thread.is_alive() for thread in threads),
            "Concurrent workers did not finish; possible deadlock.",
        )
        return results

    def test_two_simultaneous_submissions_produce_one_cycle(self):
        def worker(index):
            revision = DocumentRevision.objects.get(pk=self.revision.pk)
            services.submit_for_review(
                revision=revision, user=self.author, reviewer=self.reviewer
            )

        results = self.run_concurrently(worker)

        self.assertEqual(results.count("ok"), 1)
        revision = DocumentRevision.objects.get(pk=self.revision.pk)
        self.assertEqual(revision.current_workflow_cycle, 1)
        self.assertEqual(
            revision.lifecycle_history.filter(
                action=LifecycleHistory.REVIEW_SUBMITTED
            ).count(),
            1,
        )

    def test_two_simultaneous_completions_produce_one_decision(self):
        task = services.submit_for_review(
            revision=self.revision, user=self.author, reviewer=self.reviewer
        )

        def worker(index):
            local_task = WorkflowTask.objects.get(pk=task.pk)
            services.complete_review_task(
                task=local_task,
                user=self.reviewer,
                decision=WorkflowTask.ACCEPT,
                comments="Concurrent accept.",
            )

        results = self.run_concurrently(worker)

        self.assertEqual(results.count("ok"), 1)
        task.refresh_from_db()
        self.assertEqual(task.status, WorkflowTask.COMPLETED)
        self.assertEqual(
            WorkflowTask.objects.filter(
                revision=self.revision,
                status=WorkflowTask.COMPLETED,
            ).count(),
            1,
        )

    def test_competing_reassignments_produce_one_active_task(self):
        task = services.submit_for_review(
            revision=self.revision, user=self.author, reviewer=self.reviewer
        )

        def worker(index):
            local_task = WorkflowTask.objects.get(pk=task.pk)
            services.reassign_workflow_task(
                task=local_task,
                assignee=self.reviewer_two if index else self.reviewer,
                actor=self.controller,
                reason=f"Competing reassignment {index}",
            )

        results = self.run_concurrently(worker)

        self.assertEqual(results.count("ok"), 1)
        self.assertEqual(
            WorkflowTask.objects.filter(
                revision=self.revision,
                status__in=WorkflowTask.ACTIVE_STATUSES,
            ).count(),
            1,
        )
        self.assertEqual(
            WorkflowTask.objects.filter(
                revision=self.revision,
                status=WorkflowTask.SUPERSEDED,
            ).count(),
            1,
        )
