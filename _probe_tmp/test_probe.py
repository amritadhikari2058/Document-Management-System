from __future__ import annotations

import traceback

from django.contrib.auth import get_user_model
from django.contrib.auth.models import Group
from django.core.files.uploadedfile import SimpleUploadedFile
from django.core.management import call_command
from django.test import Client, TestCase
from django.urls import reverse

from apps.departments.models import Department, DepartmentMembership
from apps.documents.models import Document, DocumentCategory, DocumentRevision


class LifecycleProbeTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        call_command("provision_roles", verbosity=0)
        cls.qa = Department.objects.create(name="QA Probe", code="QA-PROBE")
        cls.qc = Department.objects.create(name="QC Probe", code="QC-PROBE")
        cls.cat = DocumentCategory.objects.get_or_create(name="SOP Probe")[0]

        User = get_user_model()

        def user(u, groups=(), is_active=True):
            us = User.objects.create_user(
                username=u, password="x", is_active=is_active
            )
            for g in groups:
                us.groups.add(Group.objects.get(name=g))
            return us

        cls.author = user("p.author", ["Document Author"])
        cls.member = user("p.member")
        cls.outsider = user("p.outsider")
        cls.inactive = user("p.inactive", is_active=False)
        cls.ghost = user("p.ghost")
        DepartmentMembership.objects.create(user=cls.author, department=cls.qa)
        DepartmentMembership.objects.create(user=cls.member, department=cls.qa)
        DepartmentMembership.objects.create(user=cls.inactive, department=cls.qa)
        m = DepartmentMembership.objects.create(user=cls.ghost, department=cls.qc)
        m.is_active = False
        m.save()

        cls.doc = Document.objects.create(
            document_number="PROBE-1", title="Probe doc", category=cls.cat,
            department=cls.qa, owner=cls.author, created_by=cls.author,
        )
        cls.rev = DocumentRevision.objects.create(
            document=cls.doc, sequence=1, revision_label="1.0",
            file=SimpleUploadedFile("f.pdf", b"data"), uploaded_by=cls.author,
        )
        cls.doc2 = Document.objects.create(
            document_number="PROBE-2", title="Probe2", category=cls.cat,
            department=cls.qc, owner=cls.author, created_by=cls.author,
        )
        cls.rev2 = DocumentRevision.objects.create(
            document=cls.doc2, sequence=1, revision_label="1.0",
            file=SimpleUploadedFile("g.pdf", b"data"), uploaded_by=cls.author,
        )

    def _step(self, label, fn, expected=None):
        try:
            r = fn()
            got = r.status_code
            loc = r.get("Location", "")
            verdict = "PASS" if expected is None or got == expected else "*** MISMATCH ***"
            print(f"\n{label}\n   -> {got} expected={expected if expected else '?'} {verdict}")
            if loc:
                print(f"   Location: {loc}")
        except Exception as e:
            print(f"\n{label}\n   -> RAISED: {type(e).__name__}: {e}")
            traceback.print_exc(limit=4)

    def test_probe(self):
        # 1. ordinary member submits draft (view-only access)
        c = Client(); c.force_login(self.member)
        self._step("1. member submits draft (view-only)", lambda c=c: c.post(reverse("documents:revision_submit_for_review", args=[self.doc.pk, self.rev.pk])), 403)

        # 2. outsider submits
        c = Client(); c.force_login(self.outsider)
        self._step("2. outsider submits", lambda c=c: c.post(reverse("documents:revision_submit_for_review", args=[self.doc.pk, self.rev.pk])), 404)

        # 3. inactive user submits
        c = Client(); c.force_login(self.inactive)
        self._step("3. inactive user submits", lambda c=c: c.post(reverse("documents:revision_submit_for_review", args=[self.doc.pk, self.rev.pk])), 403)

        # 4. inactive membership submits
        c = Client(); c.force_login(self.ghost)
        self._step("4. inactive-membership user submits", lambda c=c: c.post(reverse("documents:revision_submit_for_review", args=[self.doc.pk, self.rev.pk])), 404)

        # 5. cross-document revision id forged by member
        c = Client(); c.force_login(self.member)
        self._step("5. member forges cross-doc revision id", lambda c=c: c.post(reverse("documents:revision_submit_for_review", args=[self.doc.pk, self.rev2.pk])), 404)

        # 6. GET changes state?
        before = DocumentRevision.objects.get(pk=self.rev.pk).status
        c = Client(); c.force_login(self.author)
        self._step("6. GET submit page", lambda c=c: c.get(reverse("documents:revision_submit_for_review", args=[self.doc.pk, self.rev.pk])), 200)
        after = DocumentRevision.objects.get(pk=self.rev.pk).status
        print(f"   GET changed state? {before != after} ({before}->{after})")

        # 7. withdraw with whitespace-only reason (NameError?)
        DocumentRevision.objects.filter(pk=self.rev.pk).update(status=DocumentRevision.IN_REVIEW)
        self.rev.refresh_from_db()
        c = Client(); c.force_login(self.author)
        self._step("7. withdraw whitespace reason", lambda c=c: c.post(reverse("documents:revision_withdraw_from_review", args=[self.doc.pk, self.rev.pk]), {"reason": "   "}))
        fresh = DocumentRevision.objects.get(pk=self.rev.pk)
        print(f"   status after: {fresh.status}, history: {fresh.lifecycle_history.count()}")

        # 8. submit success (must 500 on NoReverseMatch currently)
        DocumentRevision.objects.filter(pk=self.rev.pk).update(status=DocumentRevision.DRAFT)
        self.rev.refresh_from_db()
        c = Client(); c.force_login(self.author)
        self._step("8. author submits draft (valid)", lambda c=c: c.post(reverse("documents:revision_submit_for_review", args=[self.doc.pk, self.rev.pk])), 302)
        fresh = DocumentRevision.objects.get(pk=self.rev.pk)
        print(f"   status after submit: {fresh.status}, history: {fresh.lifecycle_history.count()}")

        # 9. withdraw valid reason
        self._step("9. withdraw IN_REVIEW revision (valid)", lambda c=c: c.post(reverse("documents:revision_withdraw_from_review", args=[self.doc.pk, self.rev.pk]), {"reason": "Changed scope"}), 302)
        fresh = DocumentRevision.objects.get(pk=self.rev.pk)
        print(f"   status after withdraw: {fresh.status}, history: {fresh.lifecycle_history.count()}")
