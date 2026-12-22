"""Debug script to understand form validation for department creation."""
import os
import sys

os.environ.setdefault('DJANGO_SETTINGS_MODULE', 'config.settings.base')

import django
django.setup()

from django.contrib.auth.models import User, Group
from django.core.exceptions import ValidationError
from apps.departments.models import Department, DepartmentMembership
from apps.documents.models import Document, DocumentCategory
from apps.documents.forms import DocumentCreateForm
from apps.documents import policies

# Setup departments
qa = Department.objects.create(name="Quality Assurance", code="QA")
qc = Department.objects.create(name="Quality Control", code="QC")

# Create users
author_qa = User.objects.create_user(username="author.qa", password="Testpass123!", is_active=True)
author_qa.groups.add(Group.objects.get(name="Document Author"))

author_qc = User.objects.create_user(username="author.qc", password="Testpass123!", is_active=True)
author_qc.groups.add(Group.objects.get(name="Document Author"))

# Create department memberships
DepartmentMembership.objects.create(user=author_qa, department=qa, is_active=True)
DepartmentMembership.objects.create(user=author_qc, department=qc, is_active=True)

# Test 1: DocumentCreateForm with author_qa and QA department
form1 = DocumentCreateForm(user=author_qa, data={
    "document_number": "SOP-013",
    "title": "QA document",
    "category": 1,
    "department": qa.pk,
    "owner": author_qa.pk,
    "is_active": "on",
    "revision_label": "1.0",
    "file": None,
})
print(f"Form 1 (author_qa + QA department):")
print(f"  is_valid: {form1.is_valid()}")
if form1.errors:
    for field, error_list in form1.errors.items():
        print(f"  {field}: {error_list}")
if form1.is_valid():
    cd = form1.cleaned_data
    print(f"  cleaned department: {cd.get('department')}")
    print(f"  can_create_document: {policies.can_create_document(author_qa, cd['department'])}")

# Test 2: DocumentCreateForm with author_qa and QC department (foreign)
form2 = DocumentCreateForm(user=author_qa, data={
    "document_number": "SOP-014",
    "title": "QC document - foreign dept",
    "category": 1,
    "department": qc.pk,
    "owner": author_qa.pk,
    "is_active": "on",
    "revision_label": "1.0",
    "file": None,
})
print(f"\nForm 2 (author_qa + QC department - foreign):")
print(f"  is_valid: {form2.is_valid()}")
if form2.errors:
    for field, error_list in form2.errors.items():
        print(f"  {field}: {error_list}")
if form2.is_valid():
    cd = form2.cleaned_data
    print(f"  cleaned department: {cd.get('department')}")
    print(f"  can_create_document: {policies.can_create_document(author_qa, cd['department'])}")

# Test 3: Check what the department queryset looks like
print(f"\nDepartment queryset for author_qa:")
allowed = policies.departments_for_document_creation(author_qa)
print(f"  queryset: {allowed.query}")
print(f"  department IDs: {list(allowed.values_list('pk', flat=True))}")

# Test 4: Check active_department_ids
print(f"\nactive_department_ids(author_qa): {policies.active_department_ids(author_qa)}")
print(f"active_department_ids(author_qc): {policies.active_department_ids(author_qc)}")
