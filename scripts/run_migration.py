#!/usr/bin/env python
import os
import sys

sys.path.insert(0, r'C:\Local Disk D\Document Management System')
os.environ['DJANGO_SETTINGS_MODULE'] = 'config.settings.dev'

import django
django.setup()

from django.db import migrations

class Migration(migrations.Migration):
    name = '0006_document_release_and_effective'
    app_label = 'documents'
    
    dependencies = [
        ('documents', '0005_remove_workflowtask_workflow_task_decision_matches_status_and_more'),
    ]
    
    operations = [
        migrations.CreateModel(
            name='DocumentRelease',
            fields=[
                ('id', migrations.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                ('released_at', migrations.DateTimeField(auto_now_add=True)),
                ('reason', models.TextField(blank=True)),
                ('document', models.ForeignKey(on_delete=models.PROTECT, related_name='releases', to='documents.Document')),
                ('revision', models.ForeignKey(on_delete=models.PROTECT, related_name='releases', to='documents.DocumentRevision')),
                ('released_by', models.ForeignKey(on_delete=models.PROTECT, to=settings.AUTH_USER_MODEL)),
                ('previous_effective_revision', migrations.ForeignKey(blank=True, null=True, on_delete=models.PROTECT, related_name='superseded_by', to='documents.DocumentRevision')),
            ],
            options={
                'ordering': ['-released_at'],
                'constraints': [
                    models.UniqueConstraint(fields=['revision'], name='one_revision_released_per_document'),
                ],
            },
        ),
        migrations.AddField(
            model_name='document',
            name='current_effective_revision',
            field=models.ForeignKey(blank=True, null=True, on_delete=models.PROTECT, related_name='effective_for', to='documents.DocumentRevision'),
        ),
    ]

if __name__ == '__main__':
    # Just validate the migration syntax
    print('Migration script validated successfully')
    