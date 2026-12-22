"""Task 6.3.2 - release concurrency tests on PostgreSQL row locks.

These tests convert the external concurrency probes from the Task 6.3 audit
into reproducible in-repository tests.  They follow the conventions already
established by ``test_workflow.WorkflowConcurrencyTestCase``:

* ``TransactionTestCase`` with ``serialized_rollback`` so every worker runs in
  its own real database transaction (no shared connections, no simulated
  locks);
* one worker thread per attempt, synchronised with a ``threading.Barrier``
  (never a bare sleep);
* bounded waits (barrier timeout + thread join timeout) so a deadlock fails
  the test instead of hanging the suite;
* every worker closes its database connections and its exception (or custom
  outcome marker) is captured and asserted;
* the PostgreSQL vendor guard: these tests are skipped anywhere but
  PostgreSQL, because only PostgreSQL provides the row-lock semantics under
  test.
"""

from __future__ import annotations

import tempfile
import threading
import unittest

from django.contrib.auth import get_user_model
from django.contrib.auth.models import Group
from django.core.files.uploadedfile import SimpleUploadedFile
from django.core.management import call_command
from django.db import connections
from django.test import TransactionTestCase, override_settings

from apps.departments.models import Department, DepartmentMembership

from . import services
from .models import (
    Document,
    DocumentCategory,
    DocumentRelease,
    DocumentRevision,
    WorkflowTask,
)

User = get_user_model()

PASSWORD = "Str0ng-Passphrase-2026"

TEST_STORAGE_ROOT = tempfile.mkdtemp(prefix="dms_release_concurrency_")


def uploaded_file(name="release.pdf", content=b"release concurrency content"):
    return SimpleUploadedFile(name, content, content_type="application/pdf")


@override_settings(DOCUMENT_STORAGE_ROOT=TEST_STORAGE_ROOT)
class ReleaseConcurrencyTestCase(TransactionTestCase):
    """Deterministic release races using real PostgreSQL row locks."""

    # A TransactionTestCase flushes all tables after each test. Restoring the
    # serialized post-migration state preserves migration-seeded reference
    # data (such as document categories) for the rest of the suite.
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
            name="Release Concurrency", code="RCX"
        )
        category, _ = DocumentCategory.objects.get_or_create(name="SOP")

        self.author = User.objects.create_user(
            username="relconc.author", password=PASSWORD
        )
        self.controller = User.objects.create_user(
            username="relconc.controller", password=PASSWORD
        )
        self.reviewer = User.objects.create_user(
            username="relconc.reviewer", password=PASSWORD
        )
        self.approver = User.objects.create_user(
            username="relconc.approver", password=PASSWORD
        )
        for user, group in (
            (self.author, "Document Author"),
            (self.controller, "Document Controller"),
            (self.reviewer, "Document Reviewer"),
            (self.approver, "Document Approver"),
        ):
            user.groups.add(Group.objects.get(name=group))
            DepartmentMembership.objects.create(
                user=user, department=self.department, is_primary=True
            )

        self.document = Document.objects.create(
            document_number="RELCON-001",
            title="Release concurrency document",
            category=category,
            department=self.department,
            owner=self.author,
            created_by=self.author,
        )
        self.rev1 = DocumentRevision.objects.create(
            document=self.document,
            sequence=1,
            revision_label="1.0",
            file=uploaded_file("relcon-1.0.pdf"),
            change_summary="Initial.",
            uploaded_by=self.author,
        )

    # --- helpers ----------------------------------------------------------

    def new_revision(self, label: str) -> DocumentRevision:
        return services.add_revision(
            document=self.document,
            uploaded_file=uploaded_file(f"relcon-{label}.pdf"),
            revision_label=label,
            change_summary=f"Change {label}",
            uploaded_by=self.author,
        )

    def approve(self, revision: DocumentRevision) -> DocumentRevision:
        """Drive a DRAFT revision through the real workflow to approval."""
        services.submit_revision_for_review(
            revision=revision, user=self.author, reviewer=self.reviewer
        )
        revision.refresh_from_db()
        review = revision.workflow_tasks.get(
            task_type=WorkflowTask.REVIEW,
            cycle_sequence=revision.current_workflow_cycle,
        )
        services.complete_review_task(
            task=review, user=self.reviewer, decision=WorkflowTask.ACCEPT
        )
        services.assign_approver(
            revision=revision, approver=self.approver, actor=self.controller
        )
        approval = revision.workflow_tasks.get(
            task_type=WorkflowTask.APPROVAL,
            cycle_sequence=revision.current_workflow_cycle,
        )
        services.complete_approval_task(
            task=approval, user=self.approver, decision=WorkflowTask.ACCEPT
        )
        revision.refresh_from_db()
        return revision

    def release(self, revision: DocumentRevision, reason: str):
        return services.release_revision(
            revision=DocumentRevision.objects.get(pk=revision.pk),
            released_by=self.controller,
            reason=reason,
        )

    def run_concurrently(self, worker, count=2, timeout=30):
        """Run ``worker(index)`` in ``count`` threads behind a barrier.

        Returns ``{index: outcome}`` where outcome is the worker's own marker
        string, "ok", or the exception class name raised by the worker.
        """
        barrier = threading.Barrier(count, timeout=15)
        results: dict[int, str] = {}
        results_lock = threading.Lock()

        def wrapped(index):
            outcome = "ok"
            try:
                barrier.wait()
                returned = worker(index)
                if returned:
                    outcome = returned
            except Exception as exc:  # noqa: BLE001 - outcome is asserted
                outcome = type(exc).__name__
            finally:
                connections.close_all()
            with results_lock:
                results[index] = outcome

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
            f"Concurrent workers did not finish; possible deadlock: {results}",
        )
        self.assertEqual(len(results), count, results)
        return results

    # --- E1: same revision, simultaneous release --------------------------

    def test_e1_simultaneous_release_of_one_revision_yields_single_event(self):
        revision = self.approve(self.new_revision("2.0"))

        def worker(index):
            self.release(revision, f"concurrent release {index}")

        results = self.run_concurrently(worker)

        self.assertEqual(
            sorted(results.values()),
            ["WorkflowStateError", "ok"],
            "Exactly one release may win; the loser must get a domain error.",
        )
        self.document.refresh_from_db()
        self.assertEqual(
            self.document.current_effective_revision_id, revision.pk
        )
        self.assertEqual(
            DocumentRelease.objects.filter(document=self.document).count(), 1
        )
        revision.refresh_from_db()
        self.assertEqual(revision.status, DocumentRevision.IN_REVIEW)

    # --- E2: different revisions of the same document ---------------------

    def test_e2_concurrent_releases_of_two_eligible_revisions_stay_consistent(
        self,
    ):
        # R1 becomes effective first, then R2 and R3 are both eligible.
        self.approve(self.rev1)
        self.release(self.rev1, "first effective")
        revision_2 = self.approve(self.new_revision("2.0"))
        revision_3 = self.approve(self.new_revision("3.0"))

        def worker(index):
            target = revision_2 if index == 0 else revision_3
            self.release(target, f"race {index}")

        results = self.run_concurrently(worker)

        self.assertTrue(
            set(results.values()) <= {"ok", "WorkflowStateError"},
            results,
        )
        # The document lock serialises both releases: R3's sequence is always
        # the highest, so it must end up effective whatever the interleaving.
        self.document.refresh_from_db()
        self.assertEqual(
            self.document.current_effective_revision_id, revision_3.pk
        )

        events = list(
            DocumentRelease.objects.filter(document=self.document).order_by(
                "released_at", "pk"
            )
        )
        by_revision = {event.revision_id: event for event in events}
        revision_1_pk = self.rev1.pk
        self.assertIn(revision_1_pk, by_revision)
        self.assertIn(revision_3.pk, by_revision)

        # No duplicate releases, and every previous-effective link chains
        # exactly onto the preceding event.
        self.assertEqual(len(by_revision), len(events))
        self.assertIsNone(
            by_revision[revision_1_pk].previous_effective_revision_id
        )
        race_successes = sum(
            1 for value in results.values() if value == "ok"
        )
        self.assertEqual(len(events), 1 + race_successes)
        if revision_2.pk in by_revision:
            self.assertEqual(
                by_revision[revision_2.pk].previous_effective_revision_id,
                revision_1_pk,
            )
            self.assertEqual(
                by_revision[revision_3.pk].previous_effective_revision_id,
                revision_2.pk,
            )
        else:
            self.assertEqual(
                by_revision[revision_3.pk].previous_effective_revision_id,
                revision_1_pk,
            )

    # --- E3: release racing other mutations -------------------------------

    def test_e3_release_racing_withdrawal_never_corrupts_effective_state(
        self,
    ):
        revision = self.approve(self.new_revision("2.0"))

        def worker(index):
            if index == 0:
                self.release(revision, "race release")
            else:
                services.withdraw_from_review(
                    revision=DocumentRevision.objects.get(pk=revision.pk),
                    user=self.controller,
                    reason="race withdrawal",
                )

        results = self.run_concurrently(worker)

        # Both services lock the Document row first, so they serialise: the
        # loser observes the winner's committed state and raises.
        self.assertEqual(
            sorted(results.values()),
            ["WorkflowStateError", "ok"],
            results,
        )

        self.document.refresh_from_db()
        revision.refresh_from_db()
        events = DocumentRelease.objects.filter(document=self.document)
        if self.document.current_effective_revision_id == revision.pk:
            # Release won: the revision must still be under release control.
            self.assertEqual(revision.status, DocumentRevision.IN_REVIEW)
            self.assertEqual(events.count(), 1)
        else:
            # Withdrawal won: nothing may have been released at all.
            self.assertIsNone(self.document.current_effective_revision_id)
            self.assertEqual(revision.status, DocumentRevision.DRAFT)
            self.assertEqual(events.count(), 0)

    def test_e3_release_racing_final_approval_never_releases_half_approved(
        self,
    ):
        revision = self.new_revision("2.0")
        services.submit_revision_for_review(
            revision=revision, user=self.author, reviewer=self.reviewer
        )
        revision.refresh_from_db()
        review = revision.workflow_tasks.get(
            task_type=WorkflowTask.REVIEW,
            cycle_sequence=revision.current_workflow_cycle,
        )
        services.complete_review_task(
            task=review, user=self.reviewer, decision=WorkflowTask.ACCEPT
        )
        approval_task = services.assign_approver(
            revision=revision, approver=self.approver, actor=self.controller
        )

        def worker(index):
            if index == 0:
                services.complete_approval_task(
                    task=WorkflowTask.objects.get(pk=approval_task.pk),
                    user=self.approver,
                    decision=WorkflowTask.ACCEPT,
                )
                return "approval-recorded"
            self.release(revision, "release racing approval")
            return "released"

        results = self.run_concurrently(worker)

        # The approval decision always commits; the release either observes
        # the completed approval or is rejected with a domain error.
        self.assertEqual(results[0], "approval-recorded", results)
        self.assertIn(results[1], ("released", "WorkflowStateError"), results)

        approval_task.refresh_from_db()
        self.assertEqual(approval_task.status, WorkflowTask.COMPLETED)
        self.assertEqual(approval_task.acted_by_id, self.approver.pk)

        self.document.refresh_from_db()
        events = DocumentRelease.objects.filter(document=self.document)
        if results[1] == "released":
            self.assertEqual(
                self.document.current_effective_revision_id, revision.pk
            )
            self.assertEqual(events.count(), 1)
        else:
            self.assertIsNone(self.document.current_effective_revision_id)
            self.assertEqual(events.count(), 0)

    def test_e3_release_racing_document_deactivation_stays_consistent(self):
        revision = self.approve(self.new_revision("2.0"))

        def worker(index):
            if index == 0:
                self.release(revision, "release before deactivation")
                return "released"
            Document.objects.filter(pk=self.document.pk).update(
                is_active=False
            )
            return "deactivated"

        results = self.run_concurrently(worker)

        self.assertEqual(results[1], "deactivated", results)
        # The release either committed before the deactivation (document lock
        # serialises the two writes) or observed the inactive document.
        self.assertIn(results[0], ("released", "WorkflowStateError"), results)

        self.document.refresh_from_db()
        self.assertFalse(self.document.is_active)
        events = DocumentRelease.objects.filter(document=self.document)
        if results[0] == "released":
            self.assertEqual(
                self.document.current_effective_revision_id, revision.pk
            )
            self.assertEqual(events.count(), 1)
        else:
            self.assertIsNone(self.document.current_effective_revision_id)
            self.assertEqual(events.count(), 0)
