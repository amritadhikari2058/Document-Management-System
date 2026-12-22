"""Authorisation and consistency helpers for account administration.

These helpers keep the safety rules in one place so both the HTML views and
the forms apply the same checks.
"""

from __future__ import annotations

from django.contrib.auth import get_user_model
from django.contrib.auth.models import Permission
from django.db.models import Q

ACCOUNT_ADMIN_CODENAMES = ("add_user", "change_user")

SYSTEM_ADMINISTRATOR_GROUP = "System Administrator"


def can_manage_system_administrator(user) -> bool:
    """Only Django superusers may assign or remove the protected role."""
    return bool(user and user.is_authenticated and user.is_superuser)


def system_administrator_denial(action: str) -> str:
    """Consistent message for protected-role assignment/removal attempts."""
    return (
        f"Only a Django superuser can {action} the "
        f"“{SYSTEM_ADMINISTRATOR_GROUP}” role."
    )


def active_superuser_count() -> int:
    return get_user_model().objects.filter(
        is_active=True, is_superuser=True
    ).count()


def is_last_active_superuser(user) -> bool:
    """True when ``user`` is the only remaining active superuser."""
    return bool(
        user.is_superuser
        and user.is_active
        and active_superuser_count() <= 1
    )


def user_has_account_admin_permission(user) -> bool:
    """Whether the user can currently administer accounts."""
    return bool(
        user.is_superuser
        or user.has_perm("accounts.add_user")
        or user.has_perm("accounts.change_user")
    )


def would_retain_account_admin_permission(user, groups) -> bool:
    """Predict account-admin rights after replacing ``user``'s groups.

    Direct user permissions are taken into account, because a user could hold
    the permission outside of any group.
    """
    if user.is_superuser:
        return True

    account_permissions = Q(content_type__app_label="accounts") & Q(
        codename__in=ACCOUNT_ADMIN_CODENAMES
    )

    group_permissions = set(
        Permission.objects.filter(account_permissions, group__in=groups)
        .values_list("content_type__app_label", "codename")
    )
    direct_permissions = set(
        user.user_permissions.filter(
            content_type__app_label="accounts",
            codename__in=ACCOUNT_ADMIN_CODENAMES,
        ).values_list("content_type__app_label", "codename")
    )
    return bool(group_permissions or direct_permissions)


def deactivate_memberships_for_user(user) -> None:
    """Deactivate all active department memberships for an inactive user.

    History is preserved: memberships are flagged inactive, never deleted.
    Imported lazily so the accounts app does not depend on departments at
    import time.
    """
    from apps.departments.models import DepartmentMembership

    DepartmentMembership.objects.filter(user=user, is_active=True).update(
        is_active=False, is_primary=False
    )
