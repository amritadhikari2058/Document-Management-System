"""Tests for department and membership management."""

from django.contrib.auth import get_user_model
from django.contrib.auth.models import Permission
from django.core.exceptions import ValidationError
from django.db import IntegrityError, transaction
from django.test import TestCase
from django.urls import reverse

from .forms import DepartmentForm, MembershipCreateForm
from .models import Department, DepartmentMembership, set_primary_department

User = get_user_model()

PASSWORD = "Str0ng-Passphrase-2026"


def grant(user, *permission_keys):
    """Grant model permissions by ``app_label.codename`` key."""
    permissions = []
    for key in permission_keys:
        app_label, codename = key.split(".")
        permissions.append(
            Permission.objects.get(
                content_type__app_label=app_label, codename=codename
            )
        )
    user.user_permissions.add(*permissions)
    return user


def make_department(
    name="Quality Assurance", code="QA", description="", is_active=True
):
    return Department.objects.create(
        name=name, code=code, description=description, is_active=is_active
    )


def make_user(username, **extra):
    return User.objects.create_user(username=username, password=PASSWORD, **extra)


class DepartmentModelTests(TestCase):
    def test_code_is_stored_in_uppercase_and_trimmed(self):
        department = make_department(code="  qa-01 ")

        self.assertEqual(department.code, "QA-01")

    def test_duplicate_code_is_rejected_case_insensitively(self):
        make_department(code="QA")

        form = DepartmentForm(data={"name": "Quality", "code": "qa"})

        self.assertFalse(form.is_valid())
        self.assertIn("code", form.errors)
        self.assertIn("already exists", form.errors["code"][0].lower())

    def test_duplicate_code_is_rejected_by_the_database(self):
        make_department(code="QA")

        with self.assertRaises(IntegrityError), transaction.atomic():
            make_department(name="Other", code="QA")

    def test_invalid_code_characters_are_rejected(self):
        form = DepartmentForm(data={"name": "Quality", "code": "QA 01"})

        self.assertFalse(form.is_valid())
        self.assertIn("code", form.errors)

    def test_department_str_includes_name_and_code(self):
        self.assertEqual(str(make_department()), "Quality Assurance (QA)")

    def test_get_absolute_url_points_at_the_detail_page(self):
        department = make_department()

        self.assertEqual(
            department.get_absolute_url(),
            reverse("departments:detail", args=[department.pk]),
        )


class DepartmentMembershipModelTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.qa = make_department()
        cls.qc = make_department(name="Quality Control", code="QC")
        cls.user = make_user("asha")

    def test_duplicate_membership_is_rejected_by_the_database(self):
        DepartmentMembership.objects.create(user=self.user, department=self.qa)

        with self.assertRaises(IntegrityError), transaction.atomic():
            DepartmentMembership.objects.create(
                user=self.user, department=self.qa
            )

    def test_only_one_active_primary_department_per_user(self):
        DepartmentMembership.objects.create(
            user=self.user, department=self.qa, is_primary=True
        )

        with self.assertRaises(IntegrityError), transaction.atomic():
            DepartmentMembership.objects.create(
                user=self.user, department=self.qc, is_primary=True
            )

    def test_non_primary_memberships_in_several_departments_are_allowed(self):
        DepartmentMembership.objects.create(user=self.user, department=self.qa)
        DepartmentMembership.objects.create(user=self.user, department=self.qc)

        self.assertEqual(
            DepartmentMembership.objects.filter(user=self.user).count(), 2
        )

    def test_inactive_membership_cannot_stay_primary(self):
        membership = DepartmentMembership.objects.create(
            user=self.user, department=self.qa, is_primary=True
        )

        membership.is_active = False
        membership.save()

        self.assertFalse(membership.is_primary)

    def test_database_check_constraint_rejects_primary_inactive_membership(self):
        membership = DepartmentMembership.objects.create(
            user=self.user, department=self.qa, is_primary=True
        )

        with self.assertRaises(IntegrityError), transaction.atomic():
            DepartmentMembership.objects.filter(pk=membership.pk).update(
                is_active=False
            )

    def test_full_clean_rejects_duplicate_membership(self):
        DepartmentMembership.objects.create(user=self.user, department=self.qa)
        duplicate = DepartmentMembership(
            user=self.user, department=self.qa
        )

        with self.assertRaises(ValidationError):
            duplicate.full_clean()

    def test_full_clean_rejects_a_second_primary_membership(self):
        DepartmentMembership.objects.create(
            user=self.user, department=self.qa, is_primary=True
        )
        second = DepartmentMembership(
            user=self.user, department=self.qc, is_primary=True
        )

        with self.assertRaises(ValidationError):
            second.full_clean()

    def test_set_primary_demotes_the_previous_primary_membership(self):
        first = DepartmentMembership.objects.create(
            user=self.user, department=self.qa, is_primary=True
        )
        second = DepartmentMembership.objects.create(
            user=self.user, department=self.qc
        )

        set_primary_department(second)
        first.refresh_from_db()
        second.refresh_from_db()

        self.assertFalse(first.is_primary)
        self.assertTrue(second.is_primary)
        self.assertEqual(
            DepartmentMembership.objects.filter(
                user=self.user, is_primary=True, is_active=True
            ).count(),
            1,
        )

    def test_set_primary_rejects_inactive_membership(self):
        membership = DepartmentMembership.objects.create(
            user=self.user, department=self.qa, is_active=False
        )

        with self.assertRaises(ValidationError):
            set_primary_department(membership)

    def test_set_primary_rejects_inactive_user(self):
        membership = DepartmentMembership.objects.create(
            user=self.user, department=self.qa
        )
        User.objects.filter(pk=self.user.pk).update(is_active=False)
        membership.refresh_from_db()
        membership.user.refresh_from_db()

        with self.assertRaises(ValidationError):
            set_primary_department(membership)

    def test_set_primary_rejects_inactive_department(self):
        membership = DepartmentMembership.objects.create(
            user=self.user, department=self.qa
        )
        Department.objects.filter(pk=self.qa.pk).update(is_active=False)
        membership.refresh_from_db()
        membership.department.refresh_from_db()

        with self.assertRaises(ValidationError):
            set_primary_department(membership)


class MembershipFormTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.qa = make_department()
        cls.user = make_user("asha")

    def test_only_active_users_are_offered(self):
        inactive = make_user("left", is_active=False)

        form = MembershipCreateForm(department=self.qa)

        offered = set(form.fields["user"].queryset)
        self.assertIn(self.user, offered)
        self.assertNotIn(inactive, offered)

    def test_users_with_a_membership_record_are_not_offered_again(self):
        DepartmentMembership.objects.create(user=self.user, department=self.qa)

        form = MembershipCreateForm(department=self.qa)

        self.assertNotIn(self.user, form.fields["user"].queryset)

    def test_employee_cannot_be_added_to_an_inactive_department(self):
        inactive = make_department(name="Old", code="OLD", is_active=False)

        form = MembershipCreateForm(
            data={"user": self.user.pk, "is_primary": ""},
            department=inactive,
        )

        self.assertFalse(form.is_valid())
        self.assertIn(
            "inactive department", form.non_field_errors()[0].lower()
        )


class DepartmentViewPermissionTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.employee = make_user("employee")
        cls.reviewer = grant(make_user("reviewer"), "departments.view_department")

    def test_anonymous_user_is_redirected_to_login(self):
        response = self.client.get(reverse("departments:list"))

        expected = (
            f"{reverse('accounts:login')}?next={reverse('departments:list')}"
        )
        self.assertRedirects(response, expected)

    def test_authenticated_user_without_permission_gets_403(self):
        self.client.force_login(self.employee)

        response = self.client.get(reverse("departments:list"))

        self.assertEqual(response.status_code, 403)
        self.assertContains(response, "Access denied", status_code=403)

    def test_user_with_view_permission_can_open_the_list(self):
        self.client.force_login(self.reviewer)

        response = self.client.get(reverse("departments:list"))

        self.assertEqual(response.status_code, 200)
        self.assertTemplateUsed(response, "departments/department_list.html")

    def test_view_only_user_does_not_see_management_actions(self):
        self.client.force_login(self.reviewer)

        response = self.client.get(reverse("departments:list"))

        self.assertFalse(response.context["can_add"])
        self.assertNotContains(response, reverse("departments:create"))


class DepartmentManagementTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.admin = grant(
            make_user("dms.admin"),
            "departments.view_department",
            "departments.add_department",
            "departments.change_department",
            "departments.add_departmentmembership",
            "departments.change_departmentmembership",
            "accounts.view_user",
        )

    def setUp(self):
        self.client.force_login(self.admin)

    def test_department_can_be_created(self):
        response = self.client.post(
            reverse("departments:create"),
            {
                "name": "Quality Assurance",
                "code": "qa",
                "description": "Owns the quality system.",
                "is_active": "on",
            },
        )

        department = Department.objects.get(code="QA")
        self.assertRedirects(response, department.get_absolute_url())
        self.assertEqual(department.name, "Quality Assurance")
        self.assertTrue(department.is_active)

    def test_duplicate_code_is_rejected_by_the_form(self):
        make_department(code="QA")

        response = self.client.post(
            reverse("departments:create"),
            {"name": "Quality", "code": "qa", "is_active": "on"},
        )

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "A department with this code already exists.")
        self.assertEqual(Department.objects.count(), 1)

    def test_department_can_be_edited(self):
        department = make_department()

        response = self.client.post(
            reverse("departments:update", args=[department.pk]),
            {
                "name": "Quality Assurance Unit",
                "code": "QA",
                "description": "",
                "is_active": "on",
            },
        )

        department.refresh_from_db()
        self.assertRedirects(response, department.get_absolute_url())
        self.assertEqual(department.name, "Quality Assurance Unit")

    def test_search_filters_by_name_code_and_description(self):
        make_department()
        make_department(name="Quality Control", code="QC")
        make_department(
            name="Production", code="PROD", description="Tablet manufacturing"
        )

        by_name = self.client.get(reverse("departments:list"), {"q": "control"})
        by_code = self.client.get(reverse("departments:list"), {"q": "prod"})
        by_description = self.client.get(
            reverse("departments:list"), {"q": "tablet"}
        )

        self.assertEqual(len(by_name.context["departments"]), 1)
        self.assertEqual(len(by_code.context["departments"]), 1)
        self.assertEqual(len(by_description.context["departments"]), 1)

    def test_status_filter_separates_active_and_inactive_departments(self):
        make_department()
        make_department(name="Old", code="OLD", is_active=False)

        active = self.client.get(reverse("departments:list"), {"status": "active"})
        inactive = self.client.get(
            reverse("departments:list"), {"status": "inactive"}
        )

        self.assertEqual(
            [department.code for department in active.context["departments"]],
            ["QA"],
        )
        self.assertEqual(
            [department.code for department in inactive.context["departments"]],
            ["OLD"],
        )

    def test_employee_count_only_counts_active_employees(self):
        department = make_department()
        active = make_user("active")
        inactive = make_user("inactive", is_active=False)
        DepartmentMembership.objects.create(user=active, department=department)
        DepartmentMembership.objects.create(user=inactive, department=department)

        response = self.client.get(reverse("departments:detail", args=[department.pk]))

        self.assertEqual(response.context["department"].employee_count, 1)

    def test_detail_page_shows_previous_membership_history(self):
        department = make_department()
        employee = make_user(
            "history.user", first_name="History", last_name="User"
        )
        DepartmentMembership.objects.create(
            user=employee, department=department, is_active=False
        )

        response = self.client.get(department.get_absolute_url())

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Membership history")
        self.assertContains(response, "History User")
        self.assertContains(response, "Left department")

    def test_deactivating_a_department_deactivates_its_memberships(self):
        department = make_department()
        user = make_user("member")
        membership = DepartmentMembership.objects.create(
            user=user, department=department, is_primary=True
        )

        response = self.client.post(
            reverse("departments:toggle_active", args=[department.pk])
        )

        department.refresh_from_db()
        membership.refresh_from_db()
        self.assertRedirects(response, department.get_absolute_url())
        self.assertFalse(department.is_active)
        self.assertFalse(membership.is_active)
        self.assertFalse(membership.is_primary)
        self.assertTrue(
            DepartmentMembership.objects.filter(pk=membership.pk).exists(),
            "Membership history must be preserved.",
        )

    def test_department_can_be_reactivated(self):
        department = make_department(is_active=False)

        self.client.post(reverse("departments:toggle_active", args=[department.pk]))

        department.refresh_from_db()
        self.assertTrue(department.is_active)

    def test_state_changes_require_post(self):
        department = make_department()

        response = self.client.get(
            reverse("departments:toggle_active", args=[department.pk])
        )

        self.assertEqual(response.status_code, 405)

    def test_employee_can_be_added_to_a_department(self):
        department = make_department()
        employee = make_user("employee")

        response = self.client.post(
            reverse("departments:membership_add", args=[department.pk]),
            {"user": employee.pk, "is_primary": "on"},
        )

        self.assertRedirects(response, department.get_absolute_url())
        membership = DepartmentMembership.objects.get(
            user=employee, department=department
        )
        self.assertTrue(membership.is_active)
        self.assertTrue(membership.is_primary)

    def test_employee_cannot_be_added_to_an_inactive_department(self):
        department = make_department(is_active=False)
        employee = make_user("employee")

        self.client.post(
            reverse("departments:membership_add", args=[department.pk]),
            {"user": employee.pk},
        )

        self.assertFalse(
            DepartmentMembership.objects.filter(
                user=employee, department=department
            ).exists()
        )

    def test_adding_an_existing_member_is_rejected(self):
        department = make_department()
        employee = make_user("employee")
        DepartmentMembership.objects.create(user=employee, department=department)

        self.client.post(
            reverse("departments:membership_add", args=[department.pk]),
            {"user": employee.pk},
        )

        self.assertEqual(
            DepartmentMembership.objects.filter(
                user=employee, department=department
            ).count(),
            1,
        )

    def test_membership_can_be_promoted_to_primary(self):
        first = make_department()
        second = make_department(name="Quality Control", code="QC")
        employee = make_user("employee")
        DepartmentMembership.objects.create(
            user=employee, department=first, is_primary=True
        )
        other = DepartmentMembership.objects.create(
            user=employee, department=second
        )

        self.client.post(
            reverse("departments:membership_primary", args=[other.pk])
        )

        other.refresh_from_db()
        self.assertTrue(other.is_primary)
        self.assertEqual(
            DepartmentMembership.objects.filter(
                user=employee, is_primary=True, is_active=True
            ).count(),
            1,
        )

    def test_membership_deactivation_keeps_the_record(self):
        department = make_department()
        employee = make_user("employee")
        membership = DepartmentMembership.objects.create(
            user=employee, department=department, is_primary=True
        )

        self.client.post(
            reverse("departments:membership_deactivate", args=[membership.pk])
        )

        membership.refresh_from_db()
        self.assertFalse(membership.is_active)
        self.assertFalse(membership.is_primary)
        self.assertEqual(DepartmentMembership.objects.count(), 1)

    def test_inactive_membership_can_be_reactivated(self):
        department = make_department()
        employee = make_user("employee")
        membership = DepartmentMembership.objects.create(
            user=employee, department=department, is_active=False
        )

        self.client.post(
            reverse("departments:membership_reactivate", args=[membership.pk])
        )

        membership.refresh_from_db()
        self.assertTrue(membership.is_active)

    def test_membership_of_inactive_user_cannot_be_reactivated(self):
        department = make_department()
        employee = make_user("employee", is_active=False)
        membership = DepartmentMembership.objects.create(
            user=employee, department=department, is_active=False
        )

        self.client.post(
            reverse("departments:membership_reactivate", args=[membership.pk])
        )

        membership.refresh_from_db()
        self.assertFalse(membership.is_active)

    def test_membership_of_inactive_department_cannot_be_reactivated(self):
        department = make_department(is_active=False)
        employee = make_user("employee")
        membership = DepartmentMembership.objects.create(
            user=employee, department=department, is_active=False
        )

        self.client.post(
            reverse("departments:membership_reactivate", args=[membership.pk])
        )

        membership.refresh_from_db()
        self.assertFalse(membership.is_active)

    def test_view_only_user_cannot_create_departments(self):
        viewer = grant(make_user("viewer"), "departments.view_department")
        self.client.force_login(viewer)

        response = self.client.post(
            reverse("departments:create"),
            {"name": "Quality", "code": "QA", "is_active": "on"},
        )

        self.assertEqual(response.status_code, 403)
        self.assertFalse(Department.objects.exists())
