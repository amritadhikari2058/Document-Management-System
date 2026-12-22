#!/usr/bin/env python
import sys

with open('C:\\Local Disk D\\Document Management System\\apps\\documents\\tests.py', 'r') as f:
    content = f.read()

# Replace test_10 and test_11
old = """    def test_10_documentrelease_cannot_be_edited_through_admin(self):
        """DocumentRelease cannot be edited through admin."""
        from apps.documents.admin import DocumentReleaseAdmin
        self.assertFalse(DocumentReleaseAdmin.has_change_permission(None))

    def test_11_documentrelease_cannot_be_deleted_through_admin(self):
        """DocumentRelease cannot be deleted through admin."""
        from apps.documents.admin import DocumentReleaseAdmin
        self.assertFalse(DocumentReleaseAdmin.has_delete_permission(None))"""

new = """    def test_10_documentrelease_cannot_be_edited_through_admin(self):
        """DocumentRelease cannot be edited through admin."""
        from django.test import Client
        from django.urls import reverse
        from .models import DocumentRelease

        self._login(self.sysadmin)
        release = DocumentRelease.objects.first()
        if release:
            change_url = reverse(
                "admin:documents_documentrelease_change",
                args=[release.pk],
            )
            response = self.client.get(change_url, follow=True)
            # Admin should block editing with 403
            self.assertEqual(
                response.status_code,
                403,  # Should not successfully edit
            )
        else:
            self.skipTest("No DocumentRelease records exist")

    def test_11_documentrelease_cannot_be_deleted_through_admin(self):
        """DocumentRelease cannot be deleted through admin."""
        from django.test import Client
        from django.urls import reverse
        from .models import DocumentRelease

        self._login(self.sysadmin)
        release = DocumentRelease.objects.first()
        if release:
            delete_url = reverse(
                "admin:documents_documentrelease_delete",
                args=[release.pk],
            )
            response = self.client.post(delete_url, follow=True)
            # Admin should block deletion with 403
            self.assertEqual(
                response.status_code,
                403,  # Should not successfully delete
            )
        else:
            self.skipTest("No DocumentRelease records exist")"""

if old in content:
    content = content.replace(old, new)
    with open('C:\\Local Disk D\\Document Management System\\apps\\documents\\tests.py', 'w') as f:
        f.write(content)
    print('Fix 2: test_10/11 replaced')
    sys.exit(0)
else:
    print('Fix 2: pattern not found')
    sys.exit(1)
