#!/usr/bin/env python
import os, sys
os.environ['DJANGO_SETTINGS_MODULE'] = 'config.settings.dev'
sys.path.insert(0, '.')
import django
django.setup()

from django.contrib.auth import get_user_model
from django.test.utils import setup_test_environment
from django.core.management import call_command
from django.test.client import Client
from django.contrib.auth.models import User, Group
from apps.departments.models import Department
from apps.documents.models import Document, DocumentRevision, DocumentCategory
from django.urls import reverse

User = get_user_model()

call_command('provision_roles')

qa = Department.objects.get(code='QA')
author = User.objects.get(username='author.qa')

client = Client()
client.login(username='author.qa', password='Testpass123!')

doc = Document.objects.get(pk=1)
rev = DocumentRevision.objects.get(pk=2)

print(f'Initial rev status: {rev.status}')

response = client.post(
    reverse('documents:revision_submit_for_review', args=[doc.pk, rev.pk]),
)

print(f'Response status: {response.status_code}')

rev.refresh_from_db()
print(f'Rev status after submit: {rev.status}')
print(f'History count: {rev.lifecycle_history.count()}')
