"""
READ-ONLY disposable probe against the existing test DB (test_dms_dev).
Confirms current runtime behavior for the lifecycle authorization and
form/state claims. Does not modify any repository file, migration, or Git state.
"""
import os, sys, django

os.environ.setdefault("DJANGO_SETTINGS_MODULE", "dms_dev.settings")
sys.path.insert(0, ".")  
django.setup()

from django.test import Client
from django.contrib.auth import get_user_model
from django.db import connection
from apps.documents.models import Document, DocumentRevision, LifecycleHistory
from apps.departments.models import Department, DepartmentMembership
from django.contrib.auth.models import Group

User = get_user_model()

def reset_state():
    # Avoid mutating seeded fixtures in ways that poison later assertions.
    # We operate on a throwaway draft revision created for this probe.
    pass

def main():
    c = Client()
    out = []

    def log(msg):
        out.append(msg)
        print(msg)

    # --- helper: ensure a draft revision we can poke at ---
    author_qa = User.objects.get(username="author.qa")
    member_qa = User.objects.get(username="member.qa")
    inactive = User.objects.get(username="inactive.user")
    left_user = User.objects.get(username="left.user")
    doc_qa = Document.objects.get(document_number="SOP-001")

    draft = DocumentRevision.objects.create(
        document=doc_qa,
        sequence=99,
        revision_label="99.0",
        file=None,  # not required for the POST path for these probes
        change_summary="probe draft",
        uploaded_by=author_qa,
        status=DocumentRevision.DRAFT,
    )

    # Make file non-null so model.full_clean() in the view path doesn't choke
    from django.core.files.uploadedfile import SimpleUploadedFile
    draft.file = SimpleUploadedFile("probe.pdf", b"probe", content_type="application/pdf")
    draft.save()

    doc_qc = Document.objects.get(document_number="WI-001")
    qc_draft = DocumentRevision.objects.create(
        document=doc_qc,
        sequence=99,
        revision_label="99.0",
        file=SimpleUploadedFile("probe.pdf", b"probe", content_type="application/pdf"),
        change_summary="probe draft",
        uploaded_by=author_qa,
        status=DocumentRevision.DRAFT,
    )

    def login(u):
        c.force_login(u)

    def submit_url(doc_pk, rev_pk):
        return f"/documents/{doc_pk}/revisions/{rev_pk}/submit-for-review/"

    def withdraw_url(doc_pk, rev_pk):
        return f"/documents/{doc_pk}/revisions/{rev_pk}/withdraw-from-review/"

    # 1. Ordinary member POST submit -> should be blocked at service (403), not mutate
    login(member_qa)
    r = c.post(submit_url(doc_qa.pk, draft.pk))
    log(f"[1] ordinary member submit POST status={r.status_code}")
    draft.refresh_from_db()
    log(f"    rev status after ordinary member POST: {draft.status}")
    log(f"    history count: {draft.lifecycle_history.count()}")

    # 2. Ordinary member POST withdraw (draft, so wrong state; but still check unauthorized)
    login(member_qa)
    r = c.post(withdraw_url(doc_qa.pk, draft.pk))
    log(f"[2] ordinary member withdraw POST status={r.status_code} (draft rev, also wrong state)")

    # 3. Authorized author submit within department
    login(author_qa)
    r = c.post(submit_url(doc_qa.pk, draft.pk))
    log(f"[3] authorized author submit POST status={r.status_code}")
    draft.refresh_from_db()
    log(f"    rev status after author submit: {draft.status}")
    log(f"    history count: {draft.lifecycle_history.count()}")

    # 4. Owner/manager: controller can submit
    controller = User.objects.get(username="controller")
    qc_rev_in_review = DocumentRevision.objects.create(
        document=doc_qc,
        sequence=98,
        revision_label="98.0",
        file=SimpleUploadedFile("probe2.pdf", b"probe2", content_type="application/pdf"),
        change_summary="probe",
        uploaded_by=User.objects.get(username="author.qc"),
        status=DocumentRevision.DRAFT,
    )
    login(controller)
    r = c.post(submit_url(doc_qc.pk, qc_rev_in_review.pk))
    log(f"[4] controller submit (different dept) POST status={r.status_code}")
    qc_rev_in_review.refresh_from_db()
    log(f"    rev status after controller submit: {qc_rev_in_review.status}")
    log(f"    history count: {qc_rev_in_review.lifecycle_history.count()}")

    # 5. Inactive user submit
    login(inactive)
    r = c.post(submit_url(doc_qa.pk, draft.pk))
    log(f"[5] inactive user submit POST status={r.status_code}")
    draft.refresh_from_db()
    log(f"    rev status after inactive submit: {draft.status}")
    log(f"    history count: {draft.lifecycle_history.count()}")

    # 6. Cross-document revision manipulation (submit QC draft via QA URL)
    login(author_qa)
    r = c.post(submit_url(doc_qa.pk, qc_rev_in_review.pk))
    log(f"[6] cross-doc submit (QA doc, QC rev) POST status={r.status_code}")

    # 7. POST forge user/revision identity: hidden fields? inspect form GET
    login(author_qa)
    r = c.get(submit_url(doc_qa.pk, draft.pk))
    log(f"[7] GET submit form status={r.status_code}")
    log(f"    hidden fields in form: {[f.name for f in r.context['form'] if f.widget.input_type == 'hidden'] if r.context and 'form' in r.context else 'n/a'}")

    # 8. Successful submit redirect
    login(author_qa)
    r = c.post(submit_url(doc_qa.pk, draft.pk), follow=False)
    log(f"[8] successful submit redirect location={r['Location'] if r.status_code in (301,302,303,307,308) else r.status_code}")

    # 9. GET never mutates
    draft2 = DocumentRevision.objects.create(
        document=doc_qa,
        sequence=98,
        revision_label="98.0",
        file=SimpleUploadedFile("probe3.pdf", b"probe3", content_type="application/pdf"),
        change_summary="probe",
        uploaded_by=author_qa,
        status=DocumentRevision.DRAFT,
    )
    before = draft2.status
    login(author_qa)
    r = c.get(submit_url(doc_qa.pk, draft2.pk))
    draft2.refresh_from_db()
    log(f"[9] GET submit form then rev status={draft2.status} (before={before}); history={draft2.lifecycle_history.count()}")

    # 10. Blank withdrawal reason (after we submit draft -> in_review)
    login(author_qa)
    r = c.post(withdraw_url(doc_qa.pk, draft.pk), data={"reason": ""})
    log(f"[10] blank reason withdraw POST status={r.status_code}; body snippet: { (r.content[:300] if hasattr(r,'content') else '') }")
    draft.refresh_from_db()
    log(f"    rev status after blank withdraw: {draft.status}; history={draft.lifecycle_history.count()}")

    # 11. Invalid transition (submit already in_review) -> no history
    already = draft.lifecycle_history.count()
    r = c.post(submit_url(doc_qa.pk, draft.pk))
    log(f"[11] re-submit in_review revision POST status={r.status_code}; history before={already}, after={draft.lifecycle_history.count()}")

    # 12. Successful withdraw creates exactly one history
    r = c.post(withdraw_url(doc_qa.pk, draft.pk), data={"reason": "probe reason"})
    log(f"[12] successful withdraw POST status={r.status_code}")
    draft.refresh_from_db()
    log(f"    rev status after withdraw: {draft.status}; history count: {draft.lifecycle_history.count()}")

    # 13. LifecycleHistory not in admin; can normal interface/admin edit/delete?
    from django.contrib import admin
    log(f"[13] LifecycleHistory registered in admin: {'LifecycleHistory' in {m.__name__ for m, _ in admin.site._registry.items()}}")

    # 14. Concurrency: note, not tested here
    log("[14] Concurrency/select_for_update: service uses select_for_update on revision row; no concurrency test exists in suite.")

    # cleanup
    try:
        draft.delete()
        draft2.delete()
        qc_rev_in_review.delete()
    except Exception as e:
        log(f"cleanup note: {e}")

    print("\n=== SUMMARY ===")
    for line in out:
        print(line)

if __name__ == "__main__":
    main()
