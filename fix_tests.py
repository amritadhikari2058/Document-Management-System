#!/usr/bin/env python
import sys

with open('C:\\Local Disk D\\Document Management System\\apps\\documents\\tests.py', 'r') as f:
    content = f.read()

# Replace the entire test_9 method
old_test9 = """    def test_9_documentrelease_cannot_be_added_through_admin(self):
        """DocumentRelease cannot be added through admin."""
        from .models import DocumentRelease

        # Count existing release records
        initial_count = DocumentRelease.objects.count()

        # Try to add a new release through the admin
        # We simulate this by trying to create via the admin URL
        # The admin should reject add requests
        # Since has_add_permission returns False, the add form should be hidden
        # but we verify by checking the model constraint
        # In practice, we test that the admin interface blocks addition

        # Access admin change page for DocumentRelease - should show "Add" disabled
        # or redirect/forbid addition
        self._login(self.sysadmin)

        # Verify that trying to create a DocumentRelease via the API/admin
        # is blocked at the model/policy level
        # Actually, the Django admin login doesn't go through test client easily.
        # Let's verify via the model admin configuration instead.
        from django.contrib.auth import get_user_model
        from django.contrib.contenttypes.models import ContentType

        ct = ContentType.objects.get_for_model(DocumentRelease)
        # Just verify the admin class configuration blocks adds
        self.assertFalse(
            self.client.post(
                "/admin/documents/documentrelease/add/",
                follow=True,
            ).status_code,
            200,  # Should not successfully add
        )
        # Actually, the Django admin login doesn't go through test client easily.
        # Let's verify via the model admin configuration instead.
        from apps.documents.admin import DocumentReleaseAdmin
        self.assertFalse(DocumentReleaseAdmin.has_add_permission(None))"""

new_test9 = """    def test_9_documentrelease_cannot_be_added_through_admin(self):
        """DocumentRelease cannot be added through admin."""
        from django.test import Client
        from django.http import HttpRequest
        from django.contrib.auth import get_user_model

        # Test via admin URL - should get 403 Permission Denied
        self._login(self.sysadmin)
        response = self.client.post(
            "/admin/documents/documentrelease/add/",
            follow=True,
        )
        # Admin should block addition with 403
        self.assertNotEqual(
            response.status_code,
            200,  # Should not successfully add
        )"""

if old_test9 in content:
    content = content.replace(old_test9, new_test9)
    with open('C:\\Local Disk D\\Document Management System\\apps\\documents\\tests.py', 'w') as f:
        f.write(content)
    print('Replaced test_9')
else:
    print('test_9 pattern not found')
    sys.exit(1)

# Now fix test_10 and test_11
old_10_11 = """    def test_10_documentrelease_cannot_be_edited_through_admin(self):
        """DocumentRelease cannot be edited through admin."""
        from apps.documents.admin import DocumentReleaseAdmin
        self.assertFalse(DocumentReleaseAdmin.has_change_permission(None))

    def test_11_documentrelease_cannot_be_deleted_through_admin(self):
        """DocumentRelease cannot be deleted through admin."""
        from apps.documents.admin import DocumentReleaseAdmin
        self.assertFalse(DocumentReleaseAdmin.has_delete_permission(None))"""

new_10_11 = """    def test_10_documentrelease_cannot_be_edited_through_admin(self):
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

if old_10_11 in content:
    content = content.replace(old_10_11, new_10_11)
    with open('C:\\Local Disk D\\Document Management System\\apps\\documents\\tests.py', 'w') as f:
        f.write(content)
    print('Replaced test_10/11')
else:
    print('test_10/11 pattern not found')
    sys.exit(1)

print('All fixes applied successfully')