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

# Setup - same as test case
from django.core.management import call_command
call_command('provision_roles')

User = get_user_model()

# Get the test users and departments like the test does
qa = Department.objects.get(code='QA')
inactive_user = User.objects.get(username='inactive.user')

print(f'inactive_user.is_authenticated: {inactive_user.is_authenticated}')
print(f'inactive_user.is_active: {inactive_user.is_active}')

# Check department membership
from apps.departments.models import DepartmentMembership
membership = DepartmentMembership.objects.filter(user=inactive_user, department=qa).first()
if membership:
    print(f'membership.is_active: {membership.is_active}')
else:
    print('No membership found for inactive_user + qa')

# Create document like the test does
sop, _ = DocumentCategory.objects.get_or_create(name='SOP')
doc = Document.objects.create(
    document_number='SOP-001',
    title='Quality SOP',
    description='A controlled standard operating procedure.',
    category=sop,
    department=qa,
    owner=User.objects.get(username='author.qa'),
    created_by=User.objects.get(username='author.qa'),
)

rev = DocumentRevision.objects.get(pk=2)  # draft_rev from test setup

print(f'\\nDocument owner: {doc.owner.username}')
print(f'Rev status: {rev.status}')

client = Client()
client.login(username='inactive.user', password='Testpass123!')

print(f'\\nclient.login succeeded')

# Try submitting
response = client.post(
    reverse('documents:revision_submit_for_review', args=[doc.pk, rev.pk]),
)

print(f'\\nResponse status: {response.status_code}')
print(f'Response redirect location: {response.headers.get("Location", "N/A")}')

# Check database state
rev.refresh_from_db()
print(f'Revision status after: {rev.status}')
print(f'Lifecycle history count: {rev.lifecycle_history.count()}')

PYEOF