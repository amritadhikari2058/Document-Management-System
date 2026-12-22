"""Department management: organisational units and employee membership history."""

from __future__ import annotations

from django.conf import settings
from django.core.exceptions import ValidationError
from django.core.validators import RegexValidator
from django.db import models, transaction
from django.db.models import Q
from django.urls import reverse

DEPARTMENT_CODE_VALIDATOR = RegexValidator(
    regex=r"^[A-Za-z0-9][A-Za-z0-9-]*$",
    message=(
        "Enter a code using letters, digits and hyphens only "
        "(for example QA, QC, PROD-01). It is stored in uppercase."
    ),
)


class Department(models.Model):
    """An organisational department (e.g. Quality Assurance)."""

    name = models.CharField(max_length=150)
    code = models.CharField(
        max_length=20,
        unique=True,
        validators=[DEPARTMENT_CODE_VALIDATOR],
        help_text="Short unique code used in references, e.g. QA or QC.",
    )
    description = models.TextField(
        blank=True,
        help_text="Optional description of the department's remit.",
    )
    is_active = models.BooleanField(default=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["name"]
        verbose_name = "department"
        verbose_name_plural = "departments"

    def __str__(self) -> str:
        return f"{self.name} ({self.code})"

    def save(self, *args, **kwargs):
        # Normalise the code so uniqueness is effectively case-insensitive
        # even if a caller bypasses the form layer.
        if self.code:
            self.code = self.code.strip().upper()
        if self.name:
            self.name = self.name.strip()
        super().save(*args, **kwargs)

    def clean(self):
        super().clean()
        if not self.code:
            return
        self.code = self.code.strip().upper()
        duplicate = Department.objects.filter(code__iexact=self.code)
        if self.pk:
            duplicate = duplicate.exclude(pk=self.pk)
        if duplicate.exists():
            raise ValidationError(
                {"code": "A department with this code already exists."}
            )

    def get_absolute_url(self) -> str:
        return reverse("departments:detail", args=[self.pk])


class DepartmentMembership(models.Model):
    """Links an employee to a department while preserving history.

    Memberships are never deleted when someone leaves a department; the record
    is deactivated so the historical association remains visible.
    """

    user = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        related_name="department_memberships",
    )
    department = models.ForeignKey(
        Department,
        on_delete=models.PROTECT,
        related_name="memberships",
    )
    is_primary = models.BooleanField(
        default=False,
        help_text="Marks the employee's primary department.",
    )
    is_active = models.BooleanField(
        default=True,
        help_text="Uncheck to record that the employee left the department.",
    )
    joined_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-is_primary", "user__username", "department__name"]
        verbose_name = "department membership"
        verbose_name_plural = "department memberships"
        constraints = [
            # A user can be linked to a department only once. Reactivating the
            # existing record is the supported way to return to a department.
            models.UniqueConstraint(
                fields=["user", "department"],
                name="unique_department_membership_per_user",
            ),
            # At most one active primary department per user.
            models.UniqueConstraint(
                fields=["user"],
                condition=Q(is_primary=True, is_active=True),
                name="one_active_primary_department_per_user",
            ),
            # An inactive membership cannot remain a primary department.
            models.CheckConstraint(
                condition=Q(is_primary=False) | Q(is_active=True),
                name="primary_membership_must_be_active",
            ),
        ]

    def __str__(self) -> str:
        return f"{self.user} — {self.department.name}"

    def clean(self):
        super().clean()
        if self.is_primary and not self.is_active:
            raise ValidationError(
                {"is_primary": "An inactive membership cannot be primary."}
            )

        if not self.user_id or not self.department_id:
            return

        duplicate = DepartmentMembership.objects.filter(
            user_id=self.user_id, department_id=self.department_id
        )
        if self.pk:
            duplicate = duplicate.exclude(pk=self.pk)
        if duplicate.exists():
            raise ValidationError(
                "This employee already has a membership record for this "
                "department. Reactivate the existing record instead."
            )

        if self.is_primary and self.is_active:
            other_primary = DepartmentMembership.objects.filter(
                user_id=self.user_id, is_primary=True, is_active=True
            )
            if self.pk:
                other_primary = other_primary.exclude(pk=self.pk)
            if other_primary.exists():
                raise ValidationError(
                    {
                        "is_primary": (
                            "This employee already has a primary department. "
                            "Change the other membership first."
                        )
                    }
                )

    def save(self, *args, **kwargs):
        # Keep the check-constraint invariant even when callers forget.
        if not self.is_active:
            self.is_primary = False
        super().save(*args, **kwargs)


def set_primary_department(membership: DepartmentMembership) -> None:
    """Promote an active membership to primary, demoting any previous one.

    Runs inside a transaction so the partial unique constraint on
    ``(user) WHERE is_primary AND is_active`` is never violated.
    """
    if not membership.is_active:
        raise ValidationError("An inactive membership cannot be primary.")
    if not membership.user.is_active:
        raise ValidationError("An inactive user cannot have a primary department.")
    if not membership.department.is_active:
        raise ValidationError(
            "An inactive department cannot be a primary department."
        )

    with transaction.atomic():
        (
            DepartmentMembership.objects.filter(
                user=membership.user,
                is_primary=True,
                is_active=True,
            )
            .exclude(pk=membership.pk)
            .update(is_primary=False)
        )
        membership.is_primary = True
        membership.save(update_fields=["is_primary"])
