#!/usr/bin/env python
import os, sys
os.environ['DJANGO_SETTINGS_MODULE'] = 'config.settings.dev'
import django
django.setup()

from django.test import Client
from django.contrib.auth import get_user_model

User = get_user_model()

# Create inactive user  
user = User.objects.create_user(username='test.inactive.login2', password='Testpass123!', is_active=False)

client = Client()
# Use force_login
client.force_login(user)

# Check session
print(f'auth_user_id in session: {client.session.get("_auth_user_id", "N/A")}')
print(f'user.is_active: {user.is_active}')
print(f'user.is_authenticated: {user.is_authenticated}')

# Now make a request
from django.urls import reverse
from apps.departments.models import Department
from apps.documents.models import Document, DocumentRevision, DocumentCategory

dept = Department.objects.first()
cat, _ = DocumentCategory.objects.get_or_create(name='SOC')
doc = Document.objects.create(
    document_number='TEST-002', title='Test', description='Test',
    category=cat, department=dept, owner=user, created_by=user,
)
rev = DocumentRevision.objects.create(
    document=doc, sequence=1, revision_label='1.0', change_summary='Test',
    uploaded_by=user, status='DRAFT',
)

response = client.post(
    reverse('documents:revision_submit_for_review', args=[doc.pk, rev.pk]),
)
print(f'Response status: {response.status_code}')
print(f'Redirect location: {response.headers.get("Location", "N/A")}')