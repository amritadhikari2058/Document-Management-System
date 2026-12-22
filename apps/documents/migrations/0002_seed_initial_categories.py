"""Seed the initial, sensible document categories.

Categories are reference data: they are created by migration so every
environment starts with the standard set, and operators can add more later
through the Django admin or the Document categories page without any code
change. The migration is idempotent and reversible.
"""

from django.db import migrations

INITIAL_CATEGORIES = [
    ("SOP", "Standard operating procedure describing a controlled process."),
    ("Work Instruction", "Step-by-step instruction for a specific task."),
    ("Form / Format", "Controlled form or format used to record data."),
    ("Policy", "Governing policy statement."),
    ("Protocol", "Test, validation or verification protocol."),
    ("Manual", "System or equipment manual."),
    ("Specification", "Product or process specification."),
    ("Other", "Documents that do not fit another category."),
]


def seed_initial_categories(apps, schema_editor):
    DocumentCategory = apps.get_model("documents", "DocumentCategory")
    for name, description in INITIAL_CATEGORIES:
        DocumentCategory.objects.get_or_create(
            name=name,
            defaults={"description": description},
        )


def remove_initial_categories(apps, schema_editor):
    DocumentCategory = apps.get_model("documents", "DocumentCategory")
    DocumentCategory.objects.filter(name__in=[name for name, _ in INITIAL_CATEGORIES]).delete()


class Migration(migrations.Migration):

    dependencies = [
        ("documents", "0001_initial"),
    ]

    operations = [
        migrations.RunPython(seed_initial_categories, remove_initial_categories),
    ]
