"""Task 6.3.2 - release endpoint, detail-UI and admin pointer regression tests.

Coverage produced here (phases B, C and D of Task 6.3.2):

* HTTP release endpoint matrix: success, method/CSRF semantics, per-role
  authorization (server side *and* rendered UI), invalid targets and safe
  failure responses.
* Document-detail release UI: form structure, scoped visibility, eligibility
  hint and ``DocumentRelease`` provenance rendering.
* Admin effective-revision pointer protection: read-only presentation,
  crafted POSTs, absence of any alternative mutation path.

All eligible states are produced by the genuine workflow services and all
releases go through the real HTTP endpoint calling the real
``services.release_revision``.  Nothing is mocked, no approval state is
fabricated by direct field writes and authorization is never weakened.
"""

from __future__ import annotations

import re

from django.contrib import messages
from django.contrib.admin.sites import site
from django.contrib.auth.models import Group
from django.test import Client, RequestFactory, override_settings
from django.urls import reverse
from django.utils import timezone

from . import policies, services
from .models import (
    Document,
    DocumentCategory,
    DocumentRelease,
    DocumentRevision,
    LifecycleHistory,
    WorkflowTask,
)
from .tests import DocumentRegistryTestCase, TEST_STORAGE_ROOT


class ReleaseFixtureMixin:
    """Helpers building genuine release state through the real services."""

    # --- fixture construction -------------------------------------------

    def make_plain_document(self, number: str, *, owner=None, department=None):
        """A document with a single DRAFT revision (no workflow yet)."""
        owner = owner or self.author_qa
        department = department or self.qa
        document = Document.objects.create(
            document_number=number,
            title=f"Release target {number}",
            description="Release regression document.",
            category=self.sop,
            department=department,
            owner=owner,
            created_by=self.author_qa,
        )
        DocumentRevision.objects.create(
            document=document,
            sequence=1,
            revision_label="1.0",
            file=self.uploaded_file(f"{number}-1.0.pdf", b"initial content"),
            change_summary="Initial issue.",
            uploaded_by=self.author_qa,
        )
        return document

    def new_revision(self, document, label: str, *, uploaded_by=None):
        return services.add_revision(
            document=document,
            uploaded_file=self.uploaded_file(
                f"{document.document_number}-{label}.pdf",
                b"release regression content",
            ),
            revision_label=label,
            change_summary=f"Change {label}",
            uploaded_by=uploaded_by or self.author_qa,
        )

    def submit(self, revision, *, user=None, reviewer=None):
        return services.submit_revision_for_review(
            revision=revision,
            user=user or self.author_qa,
            reviewer=reviewer or self.reviewer_qa,
        )

    def accept_review(self, revision, *, reviewer=None):
        reviewer = reviewer or self.reviewer_qa
        task = revision.workflow_tasks.get(
            task_type=WorkflowTask.REVIEW,
            cycle_sequence=revision.current_workflow_cycle,
        )
        return services.complete_review_task(
            task=task, user=reviewer, decision=WorkflowTask.ACCEPT
        )

    def accept_approval(self, revision, *, approver=None, actor=None):
        approver = approver or self.approver_qa
        task = services.assign_approver(
            revision=revision,
            approver=approver,
            actor=actor or self.controller,
        )
        return services.complete_approval_task(
            task=task, user=approver, decision=WorkflowTask.ACCEPT
        )

    def approve_revision(
        self,
        document,
        label: str,
        *,
        uploaded_by=None,
        submit_user=None,
        reviewer=None,
        approver=None,
        actor=None,
    ) -> DocumentRevision:
        """Drive a brand-new revision through the real workflow to approval."""
        revision = self.new_revision(document, label, uploaded_by=uploaded_by)
        self.submit(revision, user=submit_user, reviewer=reviewer)
        revision.refresh_from_db()
        self.accept_review(revision, reviewer=reviewer)
        self.accept_approval(revision, approver=approver, actor=actor)
        revision.refresh_from_db()
        return revision

    def make_releasable_document(
        self,
        number: str,
        *,
        owner=None,
        department=None,
        uploaded_by=None,
        submit_user=None,
    ):
        """A document whose revision "2.0" is fully approved and releasable."""
        document = self.make_plain_document(
            number, owner=owner, department=department
        )
        revision = self.approve_revision(
            document, "2.0", uploaded_by=uploaded_by, submit_user=submit_user
        )
        return document, revision

    def release_url(self, document, revision) -> str:
        return reverse(
            "documents:release_revision", args=[document.pk, revision.pk]
        )

    def withdraw_url(self, document, revision) -> str:
        return reverse(
            "documents:revision_withdraw_from_review",
            args=[document.pk, revision.pk],
        )

    # --- assertion helpers ----------------------------------------------

    def assert_no_release_state(self, document, revision=None):
        document.refresh_from_db()
        self.assertIsNone(
            document.current_effective_revision_id,
            "The effective pointer must not change.",
        )
        releases = DocumentRelease.objects.filter(document=document)
        self.assertEqual(releases.count(), 0)
        if revision is not None:
            revision.refresh_from_db()


# ---------------------------------------------------------------------------
# Phase B - HTTP release endpoint regression matrix
# ---------------------------------------------------------------------------


@override_settings(DOCUMENT_STORAGE_ROOT=TEST_STORAGE_ROOT)
class ReleaseEndpointMatrixTests(DocumentRegistryTestCase, ReleaseFixtureMixin):
    """B1-B5: real HTTP requests against the real release service."""

    def messages_of(self, response):
        return [(m.level, m.message) for m in response.context["messages"]]

    # --- B1: successful release ------------------------------------------

    def test_b1_valid_release_redirects_and_records_single_event(self):
        document, revision = self.make_releasable_document("REL-B1")
        self.login(self.controller)

        response = self.client.post(
            self.release_url(document, revision),
            {"reason": "B1 reason"},
            follow=True,
        )
        self.assertEqual(response.status_code, 200)
        self.assertEqual(
            response.redirect_chain,
            [(reverse("documents:detail", args=[document.pk]), 302)],
        )

        document.refresh_from_db()
        self.assertEqual(document.current_effective_revision_id, revision.pk)

        # Exactly one event, bound to the correct document/revision/actor.
        self.assertEqual(
            DocumentRelease.objects.filter(document=document).count(), 1
        )
        event = DocumentRelease.objects.get(document=document)
        self.assertEqual(event.document_id, document.pk)
        self.assertEqual(event.revision_id, revision.pk)
        self.assertEqual(event.released_by_id, self.controller.pk)
        self.assertEqual(event.reason, "B1 reason")
        self.assertIsNotNone(event.released_at)
        self.assertIsNone(event.previous_effective_revision_id)

        # Exactly one, correct success message rendered after commit.
        rendered = self.messages_of(response)
        self.assertEqual(len(rendered), 1)
        self.assertEqual(rendered[0][0], messages.SUCCESS)
        self.assertIn("Revision 2.0 released as effective", rendered[0][1])
        self.assertIn("Previous effective: none", rendered[0][1])

    def test_b1_release_post_without_reason_succeeds_cleanly(self):
        document, revision = self.make_releasable_document("REL-B1B")
        self.login(self.controller)

        response = self.client.post(
            self.release_url(document, revision), {}, follow=True
        )
        self.assertEqual(response.status_code, 200)
        event = DocumentRelease.objects.get(document=document)
        self.assertEqual(event.reason, "")
        rendered = self.messages_of(response)
        self.assertEqual(len(rendered), 1)
        self.assertEqual(rendered[0][0], messages.SUCCESS)

    # --- B2: methods and CSRF --------------------------------------------

    def test_b2_get_and_query_parameter_cannot_release(self):
        document, revision = self.make_releasable_document("REL-B2")
        self.login(self.controller)
        url = self.release_url(document, revision)

        for target in (url, f"{url}?revision={revision.pk}"):
            response = self.client.get(target)
            self.assertEqual(response.status_code, 405)

        self.assert_no_release_state(document)

    def test_b2_csrf_enforced_client_succeeds_with_page_token(self):
        document, revision = self.make_releasable_document("REL-B2C")
        detail = reverse("documents:detail", args=[document.pk])
        url = self.release_url(document, revision)

        client = Client(enforce_csrf_checks=True)
        client.force_login(self.controller)
        page = client.get(detail)
        self.assertEqual(page.status_code, 200)

        form_match = re.search(
            r'<form[^>]*action="' + re.escape(url) + r'"[^>]*>.*?</form>',
            page.content.decode(),
            re.S,
        )
        self.assertIsNotNone(form_match, "Release form must be rendered.")
        token_match = re.search(
            r'name="csrfmiddlewaretoken" value="([^"]+)"',
            form_match.group(0),
        )
        self.assertIsNotNone(
            token_match, "Release form must carry a CSRF token."
        )

        response = client.post(
            url,
            {
                "reason": "valid csrf",
                "csrfmiddlewaretoken": token_match.group(1),
            },
        )
        self.assertEqual(response.status_code, 302)
        document.refresh_from_db()
        self.assertEqual(document.current_effective_revision_id, revision.pk)
        self.assertEqual(
            DocumentRelease.objects.filter(document=document).count(), 1
        )

    def test_b2_no_alternate_release_route_exists(self):
        # Scope the walk to the documents app's own URLconf: Django admin's
        # auto-generated names (e.g. "documents_documentrelease_add") are
        # permission-denied by the read-only ModelAdmins and are not release
        # routes (see D3 / DocumentReleaseAdminProtectionTests).
        import apps.documents.urls as documents_urls

        names: set[str] = set()

        def walk(patterns):
            for pattern in patterns:
                if hasattr(pattern, "url_patterns"):
                    walk(pattern.url_patterns)
                elif pattern.name:
                    names.add(pattern.name)

        walk(documents_urls.urlpatterns)
        release_routes = {n for n in names if "release" in n}
        self.assertEqual(
            release_routes,
            {"release_revision"},
            "The release POST endpoint must remain the single release route.",
        )

    # --- B3: authorization matrix (server side + UI) ----------------------

    def test_b3_authorization_matrix_server_side_and_ui(self):
        # Authorized roles each release their own document end to end.
        for user, number in (
            (self.sysadmin, "REL-SYS"),
            (self.dms_admin, "REL-DMS"),
            (self.controller, "REL-CTL"),
            (self.head_qa, "REL-HEAD"),
        ):
            document, revision = self.make_releasable_document(number)
            url = self.release_url(document, revision)
            self.login(user)

            page = self.client.get(
                reverse("documents:detail", args=[document.pk])
            )
            self.assertEqual(page.status_code, 200, number)
            self.assertContains(page, url, msg_prefix=number)

            response = self.client.post(url, {"reason": number})
            self.assertEqual(response.status_code, 302, number)
            document.refresh_from_db()
            self.assertEqual(
                document.current_effective_revision_id, revision.pk, number
            )
            self.assertEqual(
                DocumentRelease.objects.filter(document=document).count(),
                1,
                number,
            )

        # Denied roles on one shared, still-unreleased document.
        document, revision = self.make_releasable_document("REL-DENY")
        url = self.release_url(document, revision)
        detail = reverse("documents:detail", args=[document.pk])

        # Ordinary department member: can view, sees no control, POST 403.
        self.login(self.member_qa)
        page = self.client.get(detail)
        self.assertEqual(page.status_code, 200)
        self.assertNotContains(page, url)
        response = self.client.post(url, {"reason": "sneaky"})
        self.assertEqual(response.status_code, 403)

        # Department head outside the document's department: no view, no POST.
        self.login(self.head_qc)
        self.assertEqual(self.client.get(detail).status_code, 404)
        response = self.client.post(url, {"reason": "sneaky"})
        self.assertEqual(response.status_code, 404)

        # Anonymous: redirected to login for GET and POST alike.
        anonymous = Client()
        for response in (
            anonymous.get(url),
            anonymous.post(url, {"reason": "sneaky"}),
        ):
            self.assertEqual(response.status_code, 302)
            self.assertIn("login", response.url)

        # Inactive account: the project's session backend drops it to
        # anonymous, so it is redirected to login and can never release.
        inactive = Client()
        inactive.force_login(self.inactive_user)
        response = inactive.post(url, {"reason": "sneaky"})
        self.assertEqual(response.status_code, 302)
        self.assertIn("login", response.url)

        self.assert_no_release_state(document, revision)
        revision.refresh_from_db()
        self.assertEqual(revision.status, DocumentRevision.IN_REVIEW)

    # --- B4: invalid targets ---------------------------------------------

    def test_b4_non_integer_revision_segment_returns_404(self):
        document, revision = self.make_releasable_document("REL-B4I")
        self.login(self.controller)
        base = self.release_url(document, revision).rsplit("/", 1)[0]
        response = self.client.post(f"{base}/not-an-int/", {"reason": "bad"})
        self.assertEqual(response.status_code, 404)
        self.assert_no_release_state(document, revision)

    def test_b4_draft_revision_rejected_with_error_message(self):
        self.login(self.controller)
        response = self.client.post(
            self.release_url(self.doc_qa, self.rev_qa_1),
            {"reason": "draft"},
            follow=True,
        )
        self.assertEqual(response.status_code, 200)
        rendered = self.messages_of(response)
        self.assertEqual(len(rendered), 1)
        self.assertEqual(rendered[0][0], messages.ERROR)
        self.assertIn("not IN_REVIEW", rendered[0][1])
        self.assertNotIn("released as effective", rendered[0][1])
        self.assert_no_release_state(self.doc_qa, self.rev_qa_1)

    def test_b4_revision_without_accepted_review_rejected(self):
        document = self.make_plain_document("REL-B4R")
        revision = self.new_revision(document, "2.0")
        self.submit(revision)
        revision.refresh_from_db()
        self.assertEqual(revision.status, DocumentRevision.IN_REVIEW)

        self.login(self.controller)
        response = self.client.post(
            self.release_url(document, revision),
            {"reason": "no accepted review"},
            follow=True,
        )
        self.assertEqual(response.status_code, 200)
        rendered = self.messages_of(response)
        self.assertEqual(len(rendered), 1)
        self.assertEqual(rendered[0][0], messages.ERROR)
        self.assertIn("no accepted review task", rendered[0][1])
        self.assert_no_release_state(document, revision)

    def test_b4_revision_without_accepted_approval_rejected(self):
        document = self.make_plain_document("REL-B4A")
        revision = self.new_revision(document, "2.0")
        self.submit(revision)
        revision.refresh_from_db()
        self.accept_review(revision)
        # Approval assigned but not decided yet.
        services.assign_approver(
            revision=revision, approver=self.approver_qa, actor=self.controller
        )

        self.login(self.controller)
        response = self.client.post(
            self.release_url(document, revision),
            {"reason": "no accepted approval"},
            follow=True,
        )
        self.assertEqual(response.status_code, 200)
        rendered = self.messages_of(response)
        self.assertEqual(len(rendered), 1)
        self.assertEqual(rendered[0][0], messages.ERROR)
        self.assertIn("no accepted approval task", rendered[0][1])
        self.assert_no_release_state(document, revision)

    def test_b4_already_released_revision_rejected_without_second_event(self):
        document, revision = self.make_releasable_document("REL-B4E")
        self.login(self.controller)
        first = self.client.post(
            self.release_url(document, revision),
            {"reason": "first"},
            follow=True,
        )
        self.assertEqual(first.status_code, 200)

        second = self.client.post(
            self.release_url(document, revision),
            {"reason": "again"},
            follow=True,
        )
        self.assertEqual(second.status_code, 200)
        rendered = self.messages_of(second)
        self.assertEqual(len(rendered), 1)
        self.assertEqual(rendered[0][0], messages.ERROR)
        self.assertIn("already been released", rendered[0][1])

        document.refresh_from_db()
        self.assertEqual(document.current_effective_revision_id, revision.pk)
        self.assertEqual(
            DocumentRelease.objects.filter(document=document).count(), 1
        )

    def test_b4_revision_not_newer_than_effective_rejected(self):
        document, revision_2 = self.make_releasable_document("REL-B4S")
        revision_3 = self.approve_revision(document, "3.0")
        self.login(self.controller)

        first = self.client.post(
            self.release_url(document, revision_3),
            {"reason": "newest"},
            follow=True,
        )
        self.assertEqual(first.status_code, 200)

        # The older revision is still fully approved and IN_REVIEW, but its
        # sequence is no longer strictly greater than the effective one.
        response = self.client.post(
            self.release_url(document, revision_2),
            {"reason": "older"},
            follow=True,
        )
        self.assertEqual(response.status_code, 200)
        rendered = self.messages_of(response)
        self.assertEqual(len(rendered), 1)
        self.assertEqual(rendered[0][0], messages.ERROR)
        self.assertIn("strictly greater", rendered[0][1])

        document.refresh_from_db()
        self.assertEqual(
            document.current_effective_revision_id, revision_3.pk
        )
        self.assertEqual(
            DocumentRelease.objects.filter(document=document).count(), 1
        )

    # --- B5: failure after validation + service-level separation of duties -

    def test_b5_owner_cannot_release_even_when_policy_permits(self):
        document, revision = self.make_releasable_document(
            "REL-SOD-O", owner=self.controller
        )
        self.login(self.controller)
        response = self.client.post(
            self.release_url(document, revision), {"reason": "owner sod"}
        )
        self.assertEqual(response.status_code, 403)
        # The rejection text comes from the service, proving the view-level
        # policy check passed and the service re-checked separation of duties.
        self.assertContains(
            response,
            "owner cannot release",
            status_code=403,
        )
        self.assert_no_release_state(document, revision)

    def test_b5_uploader_cannot_release_even_when_policy_permits(self):
        document, revision = self.make_releasable_document(
            "REL-SOD-U",
            uploaded_by=self.controller,
            submit_user=self.controller,
        )
        self.login(self.controller)
        response = self.client.post(
            self.release_url(document, revision), {"reason": "uploader sod"}
        )
        self.assertEqual(response.status_code, 403)
        self.assertContains(
            response,
            "uploader cannot release",
            status_code=403,
        )
        self.assert_no_release_state(document, revision)

    def test_b5_final_approver_cannot_release_even_when_policy_permits(self):
        # Give the approval actor manager rights so the view-level policy
        # check passes and the service-level SoD check is the one rejecting.
        self.approver_qa.groups.add(
            Group.objects.get(name=policies.DOCUMENT_CONTROLLER)
        )
        document, revision = self.make_releasable_document("REL-SOD-A")
        self.login(self.approver_qa)
        response = self.client.post(
            self.release_url(document, revision), {"reason": "approver sod"}
        )
        self.assertEqual(response.status_code, 403)
        self.assertContains(
            response,
            "approval decision actor cannot release",
            status_code=403,
        )
        self.assert_no_release_state(document, revision)

    def test_b5_service_failure_shows_error_never_success(self):
        document = self.make_plain_document("REL-B5")
        revision = self.new_revision(document, "2.0")
        self.submit(revision)
        revision.refresh_from_db()
        self.accept_review(revision)
        services.assign_approver(
            revision=revision, approver=self.approver_qa, actor=self.controller
        )

        self.login(self.controller)
        response = self.client.post(
            self.release_url(document, revision),
            {"reason": "premature"},
            follow=True,
        )
        self.assertEqual(response.status_code, 200)
        rendered = self.messages_of(response)
        self.assertEqual(len(rendered), 1)
        self.assertEqual(rendered[0][0], messages.ERROR)
        self.assertNotIn("released as effective", rendered[0][1])
        self.assert_no_release_state(document, revision)


# ---------------------------------------------------------------------------
# Phase C - document-detail release UI regression
# ---------------------------------------------------------------------------


@override_settings(DOCUMENT_STORAGE_ROOT=TEST_STORAGE_ROOT)
class ReleaseDetailUITests(DocumentRegistryTestCase, ReleaseFixtureMixin):
    """C1-C14: the rendered document-detail release controls and card."""

    def release_form_html(self, page, action: str) -> str:
        match = re.search(
            r'<form[^>]*action="' + re.escape(action) + r'"[^>]*>.*?</form>',
            page.content.decode(),
            re.S,
        )
        self.assertIsNotNone(
            match, f"Release form targeting {action} was not rendered."
        )
        return match.group(0)

    def detail(self, document):
        return self.client.get(
            reverse("documents:detail", args=[document.pk])
        )

    # --- C1/C5/C6/C7/C8: form structure ----------------------------------

    def test_c1_release_form_structure_for_authorized_manager(self):
        document, revision = self.make_releasable_document("UI-C1")
        action = self.release_url(document, revision)
        self.login(self.controller)

        page = self.detail(document)
        self.assertEqual(page.status_code, 200)
        form_html = self.release_form_html(page, action)

        # POST method, not a GET link; exact document and revision ids.
        self.assertIn('method="post"', form_html)
        self.assertNotIn('method="get"', form_html)
        self.assertIn(f"/{document.pk}/", action)
        self.assertIn(f"/{revision.pk}", action)
        # CSRF token and the optional reason input inside the form.
        self.assertIn("csrfmiddlewaretoken", form_html)
        self.assertIn('name="reason"', form_html)
        self.assertIn('id="release-reason"', form_html)
        self.assertIn(f"Release revision {revision.revision_label}", form_html)

    # --- C2/C3: visibility -----------------------------------------------

    def test_c2_unauthorized_user_sees_no_form_or_reason_input(self):
        document, revision = self.make_releasable_document("UI-C2")
        action = self.release_url(document, revision)

        # Release first so the page also renders the explanatory message
        # shown next to an existing effective revision.
        self.login(self.controller)
        released = self.client.post(action, {"reason": "c2"})
        self.assertEqual(released.status_code, 302)

        self.login(self.member_qa)
        page = self.detail(document)
        self.assertEqual(page.status_code, 200)
        self.assertNotContains(page, action)
        self.assertNotContains(page, 'id="release-reason"')
        self.assertNotContains(page, "Release revision 2.0")
        self.assertContains(
            page, "Only authorized release managers can release revisions"
        )

    def test_c3_department_head_scoped_visibility(self):
        document, revision = self.make_releasable_document("UI-C3")
        action = self.release_url(document, revision)

        # Head of the document's department sees the control.
        self.login(self.head_qa)
        page = self.detail(document)
        self.assertEqual(page.status_code, 200)
        self.assertContains(page, action)

        # Head of another department cannot even render the document.
        self.login(self.head_qc)
        self.assertEqual(self.detail(document).status_code, 404)

    # --- C4: no eligible revision ----------------------------------------

    def test_c4_no_release_form_when_no_eligible_revision_exists(self):
        self.login(self.controller)

        # (a) Document whose only revision is still a draft.
        page = self.detail(self.doc_qa)
        self.assertEqual(page.status_code, 200)
        self.assertNotContains(
            page,
            self.release_url(self.doc_qa, self.rev_qa_1),
        )
        self.assertContains(
            page, "No revision is currently eligible for release"
        )

        # (b) Revision in review whose approval has not been accepted.
        document = self.make_plain_document("UI-C4B")
        revision = self.new_revision(document, "2.0")
        self.submit(revision)
        revision.refresh_from_db()
        self.accept_review(revision)

        page = self.detail(document)
        self.assertEqual(page.status_code, 200)
        self.assertNotContains(page, self.release_url(document, revision))
        self.assertContains(
            page, "No revision is currently eligible for release"
        )

    # --- C9-C13: provenance card from DocumentRelease ---------------------

    def test_c9_to_c13_card_renders_release_event_provenance(self):
        document, revision = self.make_releasable_document("UI-C9")
        self.dms_admin.first_name = "Dana"
        self.dms_admin.last_name = "Manager"
        self.dms_admin.save(update_fields=["first_name", "last_name"])

        self.login(self.dms_admin)
        response = self.client.post(
            self.release_url(document, revision),
            {"reason": "UI provenance token"},
            follow=True,
        )
        self.assertEqual(response.status_code, 200)

        event = DocumentRelease.objects.get(document=document)
        current = response.context["current_release"]
        self.assertEqual(current.pk, event.pk)

        # C9/C10: release actor (full name) and timestamp are rendered.
        self.assertContains(response, "by Dana Manager")
        expected_date = timezone.localtime(event.released_at).strftime(
            "%d %b %Y"
        )
        self.assertContains(response, expected_date)

        # C11: reason rendered when populated.
        self.assertContains(response, "UI provenance token")

        # C13: first release has no previous effective revision.
        self.assertIsNone(current.previous_effective_revision_id)
        self.assertContains(response, "first effective revision")

        # C12: a subsequent release replaces the placeholder with the label.
        revision_3 = self.approve_revision(document, "3.0")
        second = self.client.post(
            self.release_url(document, revision_3),
            {"reason": "second"},
            follow=True,
        )
        self.assertEqual(second.status_code, 200)
        next_current = second.context["current_release"]
        self.assertEqual(next_current.revision_id, revision_3.pk)
        self.assertEqual(
            next_current.previous_effective_revision_id, revision.pk
        )
        self.assertNotContains(second, "first effective revision")

    # --- C14: no effective revision --------------------------------------

    def test_c14_document_without_effective_revision_has_no_provenance(self):
        document = self.make_plain_document("UI-C14")
        self.login(self.controller)

        page = self.detail(document)
        self.assertEqual(page.status_code, 200)
        self.assertIsNone(page.context["current_release"])
        self.assertNotContains(page, "Previous effective")
        self.assertNotContains(page, "first effective revision")
        self.assertContains(
            page, "No revision is currently eligible for release"
        )


# ---------------------------------------------------------------------------
# Phase D - Django admin effective-pointer protection
# ---------------------------------------------------------------------------


@override_settings(DOCUMENT_STORAGE_ROOT=TEST_STORAGE_ROOT)
class ReleaseAdminPointerTests(DocumentRegistryTestCase, ReleaseFixtureMixin):
    """D1-D3 via real admin HTTP requests (D4 is covered by
    ``DocumentReleaseAdminProtectionTests`` tests 9-12)."""

    INLINE_MANAGEMENT = {
        "revisions-TOTAL_FORMS": "0",
        "revisions-INITIAL_FORMS": "0",
        "revisions-MIN_NUM_FORMS": "0",
        "revisions-MAX_NUM_FORMS": "",
    }

    def change_url(self, document) -> str:
        return f"/admin/documents/document/{document.pk}/change/"

    # --- D1: admin form ---------------------------------------------------

    def test_d1_pointer_is_read_only_and_normal_fields_stay_editable(self):
        document, revision = self.make_releasable_document("ADM-D1")
        self.login(self.controller)
        self.client.post(
            self.release_url(document, revision), {"reason": "d1"}
        )

        self.login(self.sysadmin)
        page = self.client.get(self.change_url(document))
        self.assertEqual(page.status_code, 200)

        # No writable control of any kind for the pointer (no select, no
        # hidden input, no alternate field name).
        self.assertNotContains(page, 'name="current_effective_revision"')

        # The current value is displayed read-only (str(DocumentRevision)).
        self.assertContains(
            page,
            f"{document.document_number} rev {revision.revision_label}",
        )

        # Normal safe document fields remain editable.
        self.assertContains(page, 'name="title"')
        self.assertContains(page, 'name="description"')
        self.assertContains(page, 'name="is_active"')

    # --- D2: crafted POST -------------------------------------------------

    def test_d2_crafted_post_cannot_repoint_existing_pointer(self):
        document, revision_2 = self.make_releasable_document("ADM-D2")
        revision_3 = self.approve_revision(document, "3.0")
        self.login(self.controller)
        first = self.client.post(
            self.release_url(document, revision_2), {"reason": "first"}
        )
        self.assertEqual(first.status_code, 302)

        self.login(self.sysadmin)
        payload = {
            "document_number": document.document_number,
            "title": document.title,
            "description": document.description,
            "category": str(document.category_id),
            "department": str(document.department_id),
            "owner": str(document.owner_id),
            "is_active": "on" if document.is_active else "",
            # Crafted attempt to move the pointer to another revision.
            "current_effective_revision": str(revision_3.pk),
            "_save": "Save",
            **self.INLINE_MANAGEMENT,
        }
        response = self.client.post(self.change_url(document), payload)
        self.assertEqual(response.status_code, 302)

        document.refresh_from_db()
        self.assertEqual(
            document.current_effective_revision_id,
            revision_2.pk,
            "Admin POST must not repoint the effective revision.",
        )
        self.assertEqual(
            DocumentRelease.objects.filter(document=document).count(), 1
        )

    # --- D3: no alternate admin mutation path -----------------------------

    def test_d3_no_admin_action_or_form_can_mutate_the_pointer(self):
        document, revision = self.make_releasable_document("ADM-D3")
        self.login(self.controller)
        self.client.post(
            self.release_url(document, revision), {"reason": "d3"}
        )

        self.login(self.sysadmin)
        request = RequestFactory().get("/admin/documents/document/change/")
        request.user = self.sysadmin

        # No registered admin actions on any documents-app model admin.
        for model in (Document, DocumentCategory, DocumentRevision,
                      DocumentRelease):
            model_admin = site._registry[model]
            self.assertFalse(
                getattr(model_admin, "actions", None),
                f"{model.__name__} must not register admin actions.",
            )

        # The generated change form never exposes the pointer as a field.
        document_admin = site._registry[Document]
        form_class = document_admin.get_form(request)
        self.assertNotIn("current_effective_revision", form_class.base_fields)
        self.assertIn("title", form_class.base_fields)

        # The revision inline is fully read-only and cannot add or delete.
        inline = document_admin.inlines[0](Document, site)
        self.assertEqual(set(inline.fields), set(inline.readonly_fields))
        self.assertFalse(inline.can_delete)
        self.assertFalse(inline.has_add_permission(request))

        # DocumentRevisionAdmin is fully read-only: GET renders the
        # view-only page, POST is denied outright.
        revision_url = (
            f"/admin/documents/documentrevision/{revision.pk}/change/"
        )
        page = self.client.get(revision_url)
        self.assertEqual(page.status_code, 200)
        self.assertNotContains(page, 'name="revision_label"')
        response = self.client.post(revision_url, {"revision_label": "9.9"})
        self.assertEqual(response.status_code, 403)

        # DocumentRelease change stays denied over HTTP (add/change/delete
        # are also asserted by DocumentReleaseAdminProtectionTests 9-12).
        release = DocumentRelease.objects.get(document=document)
        response = self.client.post(
            f"/admin/documents/documentrelease/{release.pk}/change/",
            {"reason": "tampered"},
        )
        self.assertEqual(response.status_code, 403)

        # The release row itself is untouched by all of the above.
        release.refresh_from_db()
        self.assertEqual(release.revision_id, revision.pk)


# ---------------------------------------------------------------------------
# Effective-revision withdrawal guard (defect found while investigating the
# Task 6.3.1 limitations: the current effective revision could be withdrawn
# back to DRAFT, leaving Document.current_effective_revision pointing at a
# DRAFT row outside the release history).
# ---------------------------------------------------------------------------


@override_settings(DOCUMENT_STORAGE_ROOT=TEST_STORAGE_ROOT)
class EffectiveRevisionWithdrawalGuardTests(
    DocumentRegistryTestCase, ReleaseFixtureMixin
):
    """The current effective revision is controlled by release only."""

    def test_service_refuses_to_withdraw_current_effective_revision(self):
        document, revision = self.make_releasable_document("WD-G1")
        self.login(self.controller)
        released = self.client.post(
            self.release_url(document, revision), {"reason": "released"}
        )
        self.assertEqual(released.status_code, 302)

        with self.assertRaises(services.WorkflowStateError) as ctx:
            services.withdraw_from_review(
                revision=revision,
                user=self.controller,
                reason="attempted rollback",
            )
        self.assertIn("current effective revision", str(ctx.exception))

        revision.refresh_from_db()
        self.assertEqual(revision.status, DocumentRevision.IN_REVIEW)
        document.refresh_from_db()
        self.assertEqual(document.current_effective_revision_id, revision.pk)
        self.assertFalse(
            revision.lifecycle_history.filter(
                action=LifecycleHistory.REVIEW_WITHDRAWN
            ).exists()
        )

    def test_http_withdraw_of_effective_revision_is_rejected(self):
        document, revision = self.make_releasable_document("WD-G2")
        self.login(self.controller)
        self.client.post(
            self.release_url(document, revision), {"reason": "released"}
        )

        response = self.client.post(
            self.withdraw_url(document, revision),
            {"reason": "rollback attempt"},
        )
        self.assertEqual(response.status_code, 400)

        revision.refresh_from_db()
        self.assertEqual(revision.status, DocumentRevision.IN_REVIEW)
        document.refresh_from_db()
        self.assertEqual(document.current_effective_revision_id, revision.pk)
        self.assertEqual(
            DocumentRelease.objects.filter(document=document).count(), 1
        )

    def test_withdraw_control_hidden_for_effective_revision_only(self):
        document, effective = self.make_releasable_document("WD-G3")
        self.login(self.controller)
        released = self.client.post(
            self.release_url(document, effective), {"reason": "released"}
        )
        self.assertEqual(released.status_code, 302)

        pending = self.new_revision(document, "3.0")
        self.submit(pending)
        pending.refresh_from_db()

        page = self.client.get(
            reverse("documents:detail", args=[document.pk])
        )
        self.assertEqual(page.status_code, 200)
        # The effective revision offers no withdraw control...
        self.assertNotContains(page, self.withdraw_url(document, effective))
        # ...while a genuinely pending revision still does.
        self.assertContains(page, self.withdraw_url(document, pending))

    def test_non_effective_in_review_revision_can_still_be_withdrawn(self):
        document, _ = self.make_releasable_document("WD-G4")
        pending = self.new_revision(document, "3.0")
        self.submit(pending)
        pending.refresh_from_db()

        self.login(self.controller)
        response = self.client.post(
            self.withdraw_url(document, pending),
            {"reason": "no longer needed"},
            follow=True,
        )
        self.assertEqual(response.status_code, 200)
        pending.refresh_from_db()
        self.assertEqual(pending.status, DocumentRevision.DRAFT)
        document.refresh_from_db()
        self.assertIsNone(document.current_effective_revision_id)
