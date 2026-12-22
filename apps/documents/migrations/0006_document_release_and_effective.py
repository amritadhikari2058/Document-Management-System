# Manually created migration for Task 6.2 - Effective Document Release
# This migration adds:
# 1. Document.current_effective_revision FK field
# 2. DocumentRelease model (immutable release history)
# 3. Unique constraint on DocumentRelease.revision

from django.conf import settings
from django.db import migrations, models


class Migration(migrations.Migration):

    name = '0006_document_release_and_effective'
    app_label = 'documents'
    dependencies = [
        ('documents', '0005_remove_workflowtask_workflow_task_decision_matches_status_and_more'),
    ]

    operations = [
        migrations.AddField(
            model_name='document',
            name='current_effective_revision',
            field=models.ForeignKey(
                blank=True,
                null=True,
                on_delete=models.PROTECT,
                related_name='effective_for',
                to='documents.DocumentRevision',
                help_text='The currently effective revision for this document (set on release).',
            ),
        ),
        migrations.CreateModel(
            name='DocumentRelease',
            fields=[
                ('id', models.BigAutoField(
                    auto_created=True,
                    primary_key=True,
                    serialize=False,
                    verbose_name='ID',
                )),
                ('released_at', models.DateTimeField(auto_now_add=True)),
                ('reason', models.TextField(blank=True)),
                ('document', models.ForeignKey(
                    on_delete=models.PROTECT,
                    related_name='releases',
                    to='documents.Document',
                )),
                ('revision', models.ForeignKey(
                    on_delete=models.PROTECT,
                    related_name='releases',
                    to='documents.DocumentRevision',
                )),
                ('released_by', models.ForeignKey(
                    on_delete=models.PROTECT,
                    to=settings.AUTH_USER_MODEL,
                )),
                ('previous_effective_revision', models.ForeignKey(
                    blank=True,
                    null=True,
                    on_delete=models.PROTECT,
                    related_name='superseded_by',
                    to='documents.DocumentRevision',
                )),
            ],
            options={
                'ordering': ['-released_at'],
                'constraints': [
                    models.UniqueConstraint(
                        fields=['revision'],
                        name='one_revision_released_per_document',
                    ),
                ],
            },
        ),
    ]
