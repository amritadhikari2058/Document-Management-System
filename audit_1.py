#!/usr/bin/env python
import os
import sys

sys.path.insert(0, r'C:\Local Disk D\Document Management System')
os.environ['DJANGO_SETTINGS_MODULE'] = 'config.settings.dev'

import django
django.setup()

from apps.documents.models import Document, DocumentRevision, DocumentRelease
print('=== MODEL AUDIT ===')

# Check Document.current_effective_revision
f = Document._meta.get_field('current_effective_revision')
print('Document.current_effective_revision field type:', type(f))
print('  attname:', f.attname)
print('  null:', f.null)
print('  blank:', f.blank)
print('  related_name:', f.remote_field.related_name)
print('  on_delete:', f.remote_field.on_delete)

print()
print('DocumentRelease fields:')
for field in DocumentRelease._meta.get_fields():
    if field.name not in ('id',):
        print(f'  {field.name}: {field.__class__.__name__}')
        if hasattr(field, 'null'):
            print(f'    null={field.null} blank={field.blank}')
        if hasattr(field, 'related_name'):
            print(f'    related_name={field.related_name}')
        if hasattr(field, 'on_delete'):
            print(f'    on_delete={field.on_delete}')

print()
print('DocumentRelease constraints:')
for c in DocumentRelease._meta.constraints:
    print(f'  {c.name}: ')
    print(f'    type: {type(c).__name__}')
    if hasattr(c, 'fields'):
        print(f'    fields: {c.fields}')
    if hasattr(c, 'condition'):
        print(f'    condition: {c.condition}')

print()
print('Migration file check:')
with open('apps/documents/migrations/0006_document_release_and_effective.py', 'r') as f:
    content = f.read()
    print('Migration contains CreateModel:', 'CreateModel' in content)
    print('Migration contains DocumentRelease:', 'DocumentRelease' in content)
    print('Migration has UniqueConstraint:', 'UniqueConstraint' in content)
    print('Migration has PROTECT:', 'PROTECT' in content)

print()
print('Migration dependency:')
# Check first few lines for imports and dependencies
lines = content.split('\n')
for i, line in enumerate(lines[:10]):
    print(f'  {i+1}: {line}')
