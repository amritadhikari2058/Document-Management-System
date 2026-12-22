#!/usr/bin/env python
import os
import sys

# Set up Django
os.environ['DJANGO_SETTINGS_MODULE'] = 'config.settings.dev'

import django
django.setup()

from django.test.utils import setup_test_environment
from django.core.management import call_command
from django.test.client import Client
from django.contrib.auth.models import User, Group
from django.urls import reverse
from apps.departments.models import Department
from apps.documents.models import Document, DocumentRevision, DocumentCategory
from apps.documents import services
from apps.documents.models import DocumentRevision as DR

# Setup
call_command('provision_roles')

qa = Department.objects.create(name="Quality Assurance", code="QC")  # Using QC to avoid duplicate
# Actually let me use the existing setup

# Get or create users
# Actually, let me just use the test database approach

print("Setup complete")
