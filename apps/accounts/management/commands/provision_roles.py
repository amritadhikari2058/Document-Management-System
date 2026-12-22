"""Provision the initial DMS role groups.

Idempotent: running the command repeatedly creates missing groups and adds
missing permissions, but never removes an existing permission or deletes a
group. Extra permissions added by an administrator are preserved, so ad-hoc
grants survive a re-run.

Roles are ordinary Django groups. Assigning a role grants permissions only;
document review/approval assignment is tracked per document and is not implied
by group membership.
"""

from __future__ import annotations

from django.contrib.auth.models import Group, Permission
from django.core.management.base import BaseCommand

SYSTEM_ADMINISTRATOR = "System Administrator"

# ``None`` means "all permissions that exist", which is re-evaluated on every
# run so future models are covered after migrations.
ROLE_PERMISSIONS: dict[str, list[str] | None] = {
    SYSTEM_ADMINISTRATOR: None,
    # Manages users and departments, but is deliberately not a superuser and
    # does not receive delete permissions.
    "DMS Administrator": [
        "accounts.view_user",
        "accounts.add_user",
        "accounts.change_user",
        "auth.view_group",
        "departments.view_department",
        "departments.add_department",
        "departments.change_department",
        "departments.view_departmentmembership",
        "departments.add_departmentmembership",
        "departments.change_departmentmembership",
    ],
    # Document roles receive only the read access that exists today. Document
    # permissions will be added when the document models are implemented.
    "Document Controller": [
        "departments.view_department",
        "accounts.view_user",
    ],
    "Department Head": [
        "departments.view_department",
        "accounts.view_user",
    ],
    "Document Author": [
        "departments.view_department",
    ],
    "Document Reviewer": [
        "departments.view_department",
    ],
    "Document Approver": [
        "departments.view_department",
    ],
    "Read Only": [
        "departments.view_department",
    ],
}


class Command(BaseCommand):
    help = (
        "Create the initial DMS role groups and grant their baseline "
        "permissions. Safe to run multiple times."
    )

    def handle(self, *args, **options):
        permissions = Permission.objects.select_related("content_type")
        by_key = {
            f"{permission.content_type.app_label}.{permission.codename}": permission
            for permission in permissions
        }
        all_permissions = list(by_key.values())

        missing_permissions: list[tuple[str, str]] = []

        for role_name, permission_keys in ROLE_PERMISSIONS.items():
            group, created = Group.objects.get_or_create(name=role_name)

            if permission_keys is None:
                wanted = set(all_permissions)
            else:
                wanted = set()
                for key in permission_keys:
                    permission = by_key.get(key)
                    if permission is None:
                        missing_permissions.append((role_name, key))
                    else:
                        wanted.add(permission)

            existing = set(group.permissions.all())
            added = wanted - existing
            if added:
                group.permissions.add(*added)

            self.stdout.write(
                "{} role '{}': +{} permission(s), {} total".format(
                    "Created" if created else "Updated",
                    role_name,
                    len(added),
                    group.permissions.count(),
                )
            )

        if missing_permissions:
            self.stderr.write(
                self.style.WARNING(
                    "Some permissions did not exist and were skipped "
                    "(run migrate first?):"
                )
            )
            for role_name, key in missing_permissions:
                self.stderr.write(f"  - {role_name}: {key}")

        self.stdout.write(
            self.style.SUCCESS(
                f"Role provisioning complete: {len(ROLE_PERMISSIONS)} roles "
                "ensured; existing grants were not removed."
            )
        )
