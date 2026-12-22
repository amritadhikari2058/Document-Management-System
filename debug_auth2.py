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
from apps.departments.models import Department
from apps.documents.models import Document, DocumentRevision
from django.urls import reverse

User = get_user_model()

call_command('provision_roles')

qa = Department.objects.get(code='QA')

# Use the test client approach instead
from django.test import TestCase
print("Setup complete, using test case approach")
