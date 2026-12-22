"""User model for the Pharmaceutical Document Management System.

A custom user model is in place from the very first migration: swapping
``AUTH_USER_MODEL`` after data exists is a painful, error-prone operation.
Role-based authorisation intentionally uses Django's built-in Groups and
Permissions for now rather than a bespoke permission system.
"""

from django.contrib.auth.models import AbstractUser
from django.db import models


class User(AbstractUser):
    """System user representing an employee of the company."""

    employee_id = models.CharField(
        max_length=32,
        unique=True,
        null=True,
        blank=True,
        help_text=(
            "Company employee identifier. Optional, but unique when provided."
        ),
    )
    job_title = models.CharField(
        max_length=120,
        blank=True,
        help_text="Position held by the employee, e.g. 'QA Officer'.",
    )

    class Meta:
        verbose_name = "user"
        verbose_name_plural = "users"
        ordering = ["username"]

    def __str__(self) -> str:
        return self.get_full_name() or self.username

    def save(self, *args, **kwargs):
        # Store a blank employee_id as NULL so the unique constraint does not
        # treat every employee without an ID as a duplicate.
        if not self.employee_id:
            self.employee_id = None
        super().save(*args, **kwargs)

    def clean(self):
        super().clean()
        if not self.employee_id:
            self.employee_id = None
