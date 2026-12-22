#!/usr/bin/env python
import os
import sys

os.environ['DJANGO_SETTINGS_MODULE'] = 'config.settings.dev'
sys.path.insert(0, '.')

import django
django.setup()

from django.test.utils import setup_test_environment
from django.core.management import call_command
from django.contrib.auth import get_user_model
from apps.departments.models import Department
from apps.documents.models import DocumentRevision, Document
from django.test.client import Client
from django.urls import reverse

# Setup
call_command('provision_roles')

User = get_user_model()
qa = Department.objects.get(code='QA')

author = User.objects.get(username='author.qa')

client = Client()
client.login(username='author.qa', password='Testpass123!')

# Get the draft revision
doc = Document.objects.get(pk=1)  # doc_qa
rev = DocumentRevision.objects.get(pk=2)  # draft_rev

print(f'Initial rev status: {rev.status}')

response = client.post(
    reverse('documents:revision_submit_for_review', args=[doc.pk, rev.pk]),
)

print(f'Response status: {response.status_code}')
print(f'Redirect location: {response.headers.get("Location", "N/A")}')

rev.refresh_from_db()
print(f'Rev status after submit: {rev.status}')
print(f'Lifecycle history count: {rev.lifecycle_history.count()}')
print(f'History action: {rev.lifecycle_history.first().action if rev.lifecycle_history.exists() else "N/A"}')
