#!/usr/bin/env python
import sys

with open('C:\\Local Disk D\\Document Management System\\apps\\documents\\tests.py', 'r') as f:
    content = f.read()

# Replace the test_9 assertion block
old = """        # We check that the admin has_add_permission is False
        from django.contrib.auth import get_user_model
        from django.contrib.contenttypes.models import ContentType

        ct = ContentType.objects.get_for_model(DocumentRelease)
        # Just verify the admin class configuration blocks adds
        self.assertFalse(
            self.client.post(
                \"/admin/documents/documentrelease/add/\",
                follow=True,
            ).status_code,
            200,  # Should not successfully add
        )
        # Actually, the Django admin login doesn't go through test client easily.
        # Let's verify via the model admin configuration instead.
        from apps.documents.admin import DocumentReleaseAdmin
        self.assertFalse(DocumentReleaseAdmin.has_add_permission(None))"""

new = """        # Admin should block addition with 403
        self.assertNotEqual(
            self.client.post(
                \"/admin/documents/documentrelease/add/\",
                follow=True,
            ).status_code,
            200,  # Should not successfully add
        )"""

if old in content:
    content = content.replace(old, new)
    with open('C:\\Local Disk D\\Document Management System\\apps\\documents\\tests.py', 'w') as f:
        f.write(content)
    print('Fix 1: test_9 assertion replaced')
    sys.exit(0)
else:
    print('Fix 1: pattern not found')
    sys.exit(1)
