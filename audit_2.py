#!/usr/bin/env python
import os
import sys

sys.path.insert(0, r'C:\Local Disk D\Document Management System')
os.environ['DJANGO_SETTINGS_MODULE'] = 'config.settings.dev'

import django
django.setup()

from apps.documents.policies import can_release_revision, is_document_manager, DEPARTMENT_HEAD, SYSTEM_ADMINISTRATOR, DMS_ADMINISTRATOR, DOCUMENT_CONTROLLER
from apps.documents import services
from apps.documents.models import Document, DocumentRevision, DocumentRelease, WorkflowTask
from django.contrib.auth import get_user_model

User = get_user_model()
print('=== POLICY AUDIT ===')
print('can_release_revision signature: user, document -> bool')

print()
print('=== SERVICE AUDIT ===')
print('release_revision function exists:', hasattr(services, 'release_revision'))
if hasattr(services, 'release_revision'):
    # Get the source to check key properties
    import inspect
    try:
        sig = inspect.signature(services.release_revision)
        print(f'  signature: {sig}')
    except:
        print('  could not get signature')

print()
print('=== URL AUDIT ===')
from apps.documents import urls
print('urlpatterns include release_revision:', any('release' in str(p) for p in urls.urlpatterns))

print()
print('=== CHECK FOR RELEASE IN URLS ===')
for pattern in urls.urlpatterns:
    pattern_str = str(pattern)
    if 'release' in pattern_str.lower():
        print(f'  URL pattern: {pattern_str}')

print()
print('=== CHECK TESTS FOR RELEASE ===')
import os
test_dir = 'apps/documents/tests.py'
if os.path.exists(test_dir):
    with open(test_dir, 'r') as f:
        content = f.read()
        release_tests = [line for line in content.split(chr(10)) if 'release' in line.lower()]
        print(f'Lines mentioning "release" in tests.py: {len(release_tests)}')
        for line in release_tests[:15]:
            print(f'  {line[:120]}')

print()
print('=== MIGRATION SQL ===')
# Run sqlmigrate
from django.db import connection
with connection.schema_editor() as schema_editor:
    # Try to get the migration SQL
    from django.core.management.sql import sqlmigrate
    output = sqlmigrate('documents', '0006_document_release_and_effective')
    print(output[:500] if output else 'No output')
