#!/usr/bin/env python
import os, sys
os.environ['DJANGO_SETTINGS_MODULE'] = 'config.settings.dev'
sys.path.insert(0, '.')
import django
django.setup()

from django.test.utils import setup_test_environment
from django.core.management import call_command
from django.test.client import Client
from django.contrib.auth import get_user_model
from django.contrib.auth.models import Group
from apps.departments.models import Department
from apps.documents.models import Document, DocumentRevision, DocumentCategory
from django.urls import reverse

User = get_user_model()

call_command('provision_roles')

qa = Department.objects.get(code='QA')
author_qa = User.objects.get(username='author.qa')

client = Client()
client.login(username='author.qa', password='Testpass123!')

doc = Document.objects.get(pk=1)  # doc_qa
rev = DocumentRevision.objects.get(pk=2)  # draft_rev

print(f'Initial rev status: {rev.status}')
print(f'Rev pk: {rev.pk}')
print(f'Doc pk: {doc.pk}')
print(f'Doc owner: {doc.owner.username}')
print(f'Author groups: {[g.name for g in author_qa.groups.all()]}')

response = client.post(
    reverse('documents:revision_submit_for_review', args=[doc.pk, rev.pk]),
)

print(f'Response status: {response.status_code}')
print(f'Response location: {response.headers.get("Location", "N/A")}')

# Check rev status after submit
rev.refresh_from_db()
print(f'Rev status after submit: {rev.status}')
print(f'Lifecycle history count: {rev.lifecycle_history.count()}')
if rev.lifecycle_history.exists():
    print(f'History action: {rev.lifecycle_history.first().action}')
