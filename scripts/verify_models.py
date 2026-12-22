#!/usr/bin/env python
import os
import sys

sys.path.insert(0, r'C:\Local Disk D\Document Management System')
os.environ['DJANGO_SETTINGS_MODULE'] = 'config.settings.dev'

import django
django.setup()

from apps.documents.models import Document, DocumentRevision, DocumentRelease
print("Document model has current_effective_revision:", hasattr(Document, 'current_effective_revision'))
print("DocumentRelease model fields:", [f.name for f in DocumentRelease._meta.get_fields()])
print("SUCCESS: Models loaded correctly")
