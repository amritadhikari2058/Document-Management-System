import os
import sys
import django

os.environ.setdefault('DJANGO_SETTINGS_MODULE', 'config.settings.base')
django.setup()

from apps.departments.models import Department
from apps.documents.models import Document, DocumentCategory
from apps.documents.forms import DocumentCreateForm
from apps.documents import policies
from django.contrib.auth.models import User, Group

# Get or create groups
Group.objects.get_or_create(name="Document Author")

# Setup test data like the test case
qa = Department.objects.create(name="Quality Assurance", code="QA")
qc = Department.objects.create(name="Quality Control", code="QC")

user = User.objects.create_user(username="testuser", password="Testpass123!", is_active=True)
user.groups.add(Group.objects.get(name="Document Author"))

# Create department membership for user in QA only
from apps.departments.models import DepartmentMembership
DepartmentMembership.objects.create(user=user, department=qa, is_active=True)

# Check what departments are available for Document Author in QA
depts = policies.departments_for_document_creation(user)
print(f"Departments for user: {depts.query}")
print(f"Department IDs: {list(depts.values_list('pk', flat=True))}")

# Now create a form like the view would - with QC department
form = DocumentCreateForm(user=user, data={
    "document_number": "SOP-012",
    "title": "Foreign department document",
    "category": 1,
    "department": qc.pk,  # QC department
    "owner": user.pk,
    "is_active": "on",
    "revision_label": "1.0",
    "file": None,
})
print(f"\nForm with QC dept - is valid: {form.is_valid()}")
print(f"Form errors: {form.errors}")
if form.errors:
    for field, error_list in form.errors.items():
        print(f"  {field}: {error_list}")

# Get cleaned data if valid
if form.is_valid():
    cd = form.cleaned_data
    print(f"Cleaned department: {cd.get('department')}")
    print(f"can_create_document: {policies.can_create_document(user, cd['department'])}")
else:
    # Try checking what the form does with the department field
    print(f"\nDepartment field queryset: {form.fields['department'].queryset}")
    print(f"Department field value from data: {form.data.get('department')}")

# Also test with QA department
form2 = DocumentCreateForm(user=user, data={
    "document_number": "SOP-012",
    "title": "QA document",
    "category": 1,
    "department": qa.pk,  # QA department
    "owner": user.pk,
    "is_active": "on",
    "revision_label": "1.0",
    "file": None,
})
print(f"\nForm with QA dept - is valid: {form2.is_valid()}")
print(f"Form2 errors: {form2.errors}")
if form2.is_valid():
    cd2 = form2.cleaned_data
    print(f"can_create_document: {policies.can_create_document(user, cd2['department'])}")
