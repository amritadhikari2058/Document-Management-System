#!/usr/bin/env python
import os
import sys

os.environ['DJANGO_SETTINGS_MODULE'] = 'config.settings.dev'
sys.path.insert(0, '.')

import django
django.setup()

from apps.departments.models import Department
from apps.documents.models import Document, DocumentRevision, DocumentCategory
from django.contrib.auth.models import User, Group
from apps.departments.models import DepartmentMembership
from django.test.client import Client
from django.urls import reverse

# Setup
qa = Department.objects.create(name='Quality Assurance', code='QA')
sop, _ = DocumentCategory.objects.get_or_create(name='SOP', defaults={'description': 'Procedures'})

author = User.objects.create_user(username='test.author', password='Testpass123!', is_active=True)
author.groups.add(Group.objects.get(name='Document Author'))

DepartmentMembership.objects.create(user=author, department=qa, is_primary=True)

doc = Document.objects.create(
    document_number='SOP-001',
    title='Test SOP',
    description='Test',
    category=sop,
    department=qa,
    owner=author,
    created_by=author,
)

rev = DocumentRevision.objects.create(
    document=doc,
    sequence=2,
    revision_label='2.0',
    change_summary='Draft revision.',
    uploaded_by=author,
    status=DocumentRevision.DRAFT,
)

print(f'Initial rev status: {rev.status}')
print(f'Rev pk: {rev.pk}')
print(f'Doc pk: {doc.pk}')

client = Client()
client.login(username='test.author', password='Testpass123!')

response = client.post(
    reverse('documents:revision_submit_for_review', args=[doc.pk, rev.pk]),
)

print(f'Response status: {response.status_code}')
print(f'Redirect location: {response.headers.get("Location", "N/A")}')

rev.refresh_from_db()
print(f'Rev status after submit: {rev.status}')
print(f'Lifecycle history count: {rev.lifecycle_history.count()}')
print(f'History action: {rev.lifecycle_history.first().action if rev.lifecycle_history.exists() else "N/A"}')
