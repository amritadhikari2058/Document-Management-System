#!/usr/bin/env python
import os, sys
os.environ["DJANGO_SETTINGS_MODULE"] = "config.settings.dev"
import django
django.setup()

from django.contrib.auth import get_user_model
from apps.departments.models import Department, DepartmentMembership

User = get_user_model()

# Try to find the test fixture users
try:
    user = User.objects.get(username="inactive.user")
    print(f"inactive.user found: is_active={user.is_active}")
    mem = DepartmentMembership.objects.filter(user=user).first()
    if mem:
        print(f"membership found: is_active={mem.is_active}, department.is_active={mem.department.is_active}")
    else:
        print("No membership for inactive.user")
except User.DoesNotExist:
    print("inactive.user not found")

try:
    user = User.objects.get(username="nonactive.user")
    print(f"nonactive.user found: is_active={user.is_active}")
    mem = DepartmentMembership.objects.filter(user=user).first()
    if mem:
        print(f"membership found: is_active={mem.is_active}, department.is_active={mem.department.is_active}")
    else:
        print("No membership for nonactive.user")
except User.DoesNotExist:
    print("nonactive.user not found")