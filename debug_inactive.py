#!/usr/bin/env python
import os, sys
os.environ['DJANGO_SETTINGS_MODULE'] = 'config.settings.dev'
sys.path.insert(0, '.')
import django
django.setup()

from django.contrib.auth import get_user_model
from django.test import TestCase
from django.test.client import Client
from django.urls import reverse
from django.core.exceptions import PermissionDenied
from apps.departments.models import Department
from apps.documents.models import Document, DocumentRevision, DocumentCategory

# Setup
from django.test.utils import override_settings

User = get_user_model()

# Create an inactive user WITH department membership
user = User.objects.create_user(username='test.inactive.detail', password='Testpass123!', is_active=False)
dept = Department.objects.create(name='Test Dept', code='TD')
cat, _ = DocumentCategory.objects.get_or_create(name='SOP')

doc = Document.objects.create(
    document_number='SOP-001',
    title='Test SOP',
    description='Test',
    category=cat,
    department=dept,
    owner=user,
    created_by=user,
)

# Create department membership for the inactive user
from apps.departments.models import DepartmentMembership
membership = DepartmentMembership.objects.create(user=user, department=dept, is_active=False)

rev = DocumentRevision.objects.create(
    document=doc,
    sequence=1,
    revision_label='1.0',
    change_summary='Test revision',
    uploaded_by=user,
    status='DRAFT',
)

print(f'user.is_authenticated: {user.is_authenticated}')
print(f'user.is_active: {user.is_active}')
print(f'membership.is_active: {membership.is_active}')

client = Client()
client.login(username='test.inactive.detail', password='Testpass123!')

print(f'client.login succeeded')

# Try submitting
response = client.post(
    reverse('documents:revision_submit_for_review', args=[doc.pk, rev.pk]),
)

print(f'Response status: {response.status_code}')
print(f'Response redirect location: {response.headers.get("Location", "N/A")}')

# Check database state
rev.refresh_from_db()
print(f'Revision status after: {rev.status}')
print(f'Lifecycle history count: {rev.lifecycle_history.count()}')

PYEOF