from django.contrib import admin
from django.contrib.auth import get_user_model
from django.contrib.auth.models import Group, Permission
from django.core.management import call_command
from django.db import IntegrityError, transaction
from django.test import TestCase
from django.urls import reverse

from apps.departments.models import Department, DepartmentMembership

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


class UserModelTests(TestCase):
    def test_str_uses_full_name_when_available(self):
        user = User(username="arai", first_name="Asha", last_name="Rai")
        self.assertEqual(str(user), "Asha Rai")

    def test_str_falls_back_to_username(self):
        user = User(username="arai")
        self.assertEqual(str(user), "arai")

    def test_blank_employee_id_is_stored_as_null(self):
        User.objects.create_user(username="first", password=PASSWORD)
        User.objects.create_user(username="second", password=PASSWORD)

        self.assertEqual(
            User.objects.filter(employee_id__isnull=True).count(),
            2,
            "Multiple users without an employee ID must be allowed.",
        )

    def test_employee_id_must_be_unique_when_provided(self):
        User.objects.create_user(
            username="first", password=PASSWORD, employee_id="EMP-1001"
        )

        with self.assertRaises(IntegrityError), transaction.atomic():
            User.objects.create_user(
                username="second", password=PASSWORD, employee_id="EMP-1001"
            )

    def test_user_is_registered_in_admin(self):
        self.assertIn(User, admin.site._registry)


class AuthenticationTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.user = User.objects.create_user(
            username="qa.officer",
            password=PASSWORD,
            first_name="Asha",
            last_name="Rai",
            employee_id="EMP-1001",
            job_title="QA Officer",
        )

    def test_login_page_is_publicly_reachable(self):
        response = self.client.get(reverse("accounts:login"))

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Sign in")
        self.assertContains(response, "PharmaDMS")
        self.assertContains(response, "Accounts are created by the system administrator")

    def test_login_page_has_no_registration_link(self):
        response = self.client.get(reverse("accounts:login"))

        self.assertNotContains(response, "accounts/register")
        self.assertNotContains(response, "Sign up")
        self.assertNotContains(response, "Create an account")

    def test_invalid_credentials_show_an_error(self):
        response = self.client.post(
            reverse("accounts:login"),
            {"username": "qa.officer", "password": "not-the-password"},
        )

        self.assertEqual(response.status_code, 200)
        self.assertContains(
            response, "Please enter a correct username and password"
        )
        self.assertNotIn("_auth_user_id", self.client.session)

    def test_valid_credentials_sign_the_user_in(self):
        response = self.client.post(
            reverse("accounts:login"),
            {"username": "qa.officer", "password": PASSWORD},
        )

        self.assertRedirects(response, reverse("dashboard:index"))
        self.assertIn("_auth_user_id", self.client.session)

    def test_authenticated_user_is_redirected_away_from_login(self):
        self.client.force_login(self.user)

        response = self.client.get(reverse("accounts:login"))

        self.assertRedirects(response, reverse("dashboard:index"))

    def test_login_returns_to_the_requested_page(self):
        response = self.client.post(
            reverse("accounts:login") + "?next=/documents/",
            {"username": "qa.officer", "password": PASSWORD},
        )

        self.assertRedirects(
            response, "/documents/", fetch_redirect_response=False
        )

    def test_logout_requires_post(self):
        self.client.force_login(self.user)

        response = self.client.get(reverse("accounts:logout"))

        self.assertEqual(response.status_code, 405)

    def test_logout_post_ends_the_session(self):
        self.client.force_login(self.user)

        response = self.client.post(reverse("accounts:logout"))

        self.assertRedirects(response, reverse("accounts:login"))
        self.assertNotIn("_auth_user_id", self.client.session)


class AdminAccessTests(TestCase):
    def test_staff_user_can_open_the_user_admin(self):
        admin_user = User.objects.create_superuser(
            username="admin", email="admin@example.com", password=PASSWORD
        )
        self.client.force_login(admin_user)

        response = self.client.get(reverse("admin:accounts_user_changelist"))

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "admin")

    def test_non_staff_user_cannot_open_admin(self):
        self.client.force_login(
            User.objects.create_user(username="employee", password=PASSWORD)
        )

        response = self.client.get(reverse("admin:index"))

        self.assertEqual(response.status_code, 302)
        self.assertIn(reverse("admin:login"), response["Location"])


class UserManagementAccessTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.employee = User.objects.create_user(
            username="employee", password=PASSWORD
        )
        cls.viewer = User.objects.create_user(
            username="auditor", password=PASSWORD
        )
        cls.viewer = grant(cls.viewer, "accounts.view_user")
        cls.manager = User.objects.create_user(
            username="manager", password=PASSWORD
        )
        cls.manager = grant(
            cls.manager,
            "accounts.view_user",
            "accounts.add_user",
            "accounts.change_user",
            "auth.view_group",
        )

    def test_anonymous_user_is_redirected_to_login(self):
        response = self.client.get(reverse("accounts:user_list"))

        expected = (
            f"{reverse('accounts:login')}?next={reverse('accounts:user_list')}"
        )
        self.assertRedirects(response, expected)

    def test_ordinary_user_cannot_list_accounts(self):
        self.client.force_login(self.employee)

        response = self.client.get(reverse("accounts:user_list"))

        self.assertEqual(response.status_code, 403)

    def test_ordinary_user_cannot_open_the_create_form(self):
        self.client.force_login(self.employee)

        response = self.client.get(reverse("accounts:user_create"))

        self.assertEqual(response.status_code, 403)

    def test_view_only_user_sees_no_management_actions(self):
        self.client.force_login(self.viewer)

        response = self.client.get(reverse("accounts:user_list"))

        self.assertEqual(response.status_code, 200)
        self.assertFalse(response.context["can_add"])
        self.assertNotContains(response, reverse("accounts:user_create"))

    def test_roles_page_requires_the_group_permission(self):
        self.client.force_login(self.employee)
        self.assertEqual(
            self.client.get(reverse("accounts:role_list")).status_code, 403
        )

        self.client.force_login(self.manager)
        response = self.client.get(reverse("accounts:role_list"))
        self.assertEqual(response.status_code, 200)
        self.assertTemplateUsed(response, "accounts/role_list.html")


class UserManagementTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.manager = User.objects.create_user(
            username="manager", password=PASSWORD
        )
        grant(
            cls.manager,
            "accounts.view_user",
            "accounts.add_user",
            "accounts.change_user",
            "auth.view_group",
            "departments.view_department",
        )
        cls.author_group = Group.objects.create(name="Document Author")
        cls.auditor_group = Group.objects.create(name="Read Only")

    def setUp(self):
        self.client.force_login(self.manager)

    def test_user_can_be_created_with_a_hashed_password(self):
        response = self.client.post(
            reverse("accounts:user_create"),
            {
                "username": "asha.rai",
                "first_name": "Asha",
                "last_name": "Rai",
                "email": "asha@example.com",
                "employee_id": "EMP-1001",
                "job_title": "QA Officer",
                "is_active": "on",
                "groups": [self.author_group.pk],
                "password1": PASSWORD,
                "password2": PASSWORD,
            },
        )

        account = User.objects.get(username="asha.rai")
        self.assertRedirects(
            response, reverse("accounts:user_detail", args=[account.pk])
        )
        self.assertTrue(account.check_password(PASSWORD))
        self.assertNotEqual(account.password, PASSWORD)
        self.assertIn(self.author_group, account.groups.all())

    def test_duplicate_username_is_rejected(self):
        User.objects.create_user(username="asha.rai", password=PASSWORD)

        response = self.client.post(
            reverse("accounts:user_create"),
            {
                "username": "asha.rai",
                "is_active": "on",
                "password1": PASSWORD,
                "password2": PASSWORD,
            },
        )

        self.assertEqual(response.status_code, 200)
        self.assertEqual(User.objects.filter(username="asha.rai").count(), 1)

    def test_weak_password_is_rejected(self):
        response = self.client.post(
            reverse("accounts:user_create"),
            {
                "username": "asha.rai",
                "is_active": "on",
                "password1": "password",
                "password2": "password",
            },
        )

        self.assertEqual(response.status_code, 200)
        self.assertFalse(User.objects.filter(username="asha.rai").exists())

    def test_search_matches_username_employee_id_and_name(self):
        User.objects.create_user(
            username="asha.rai",
            password=PASSWORD,
            employee_id="EMP-2002",
            first_name="Asha",
            last_name="Rai",
        )
        User.objects.create_user(username="bikash", password=PASSWORD)

        for term in ("asha", "EMP-2002", "Rai"):
            response = self.client.get(
                reverse("accounts:user_list"), {"q": term}
            )
            self.assertEqual(
                [account.username for account in response.context["users"]],
                ["asha.rai"],
                msg=f"Search term {term!r} did not filter as expected.",
            )

    def test_status_filter_separates_active_and_inactive_accounts(self):
        User.objects.create_user(username="active.user", password=PASSWORD)
        User.objects.create_user(
            username="inactive.user", password=PASSWORD, is_active=False
        )

        active = self.client.get(
            reverse("accounts:user_list"), {"status": "active"}
        )
        inactive = self.client.get(
            reverse("accounts:user_list"), {"status": "inactive"}
        )

        active_names = [account.username for account in active.context["users"]]
        inactive_names = [
            account.username for account in inactive.context["users"]
        ]
        self.assertIn("active.user", active_names)
        self.assertNotIn("inactive.user", active_names)
        self.assertIn("inactive.user", inactive_names)
        self.assertNotIn("active.user", inactive_names)

    def test_detail_page_shows_roles_and_memberships_but_not_password(self):
        account = User.objects.create_user(
            username="asha.rai", password=PASSWORD, first_name="Asha"
        )
        account.groups.add(self.author_group)

        response = self.client.get(
            reverse("accounts:user_detail", args=[account.pk])
        )

        self.assertContains(response, "Document Author")
        self.assertContains(response, "Asha")
        self.assertNotContains(response, PASSWORD)
        self.assertNotContains(response, "pbkdf2")

    def test_edit_form_has_no_password_fields(self):
        account = User.objects.create_user(
            username="asha.rai", password=PASSWORD
        )

        response = self.client.get(
            reverse("accounts:user_update", args=[account.pk])
        )

        self.assertNotContains(response, 'name="password"')
        self.assertNotContains(response, 'name="password1"')

    def test_groups_can_be_assigned_and_removed(self):
        account = User.objects.create_user(
            username="asha.rai", password=PASSWORD
        )

        self.client.post(
            reverse("accounts:user_update", args=[account.pk]),
            {"is_active": "on", "groups": [self.author_group.pk]},
        )
        account.refresh_from_db()
        self.assertIn(self.author_group, account.groups.all())

        self.client.post(
            reverse("accounts:user_update", args=[account.pk]),
            {"is_active": "on", "groups": [self.auditor_group.pk]},
        )
        account.refresh_from_db()
        self.assertIn(self.auditor_group, account.groups.all())
        self.assertNotIn(self.author_group, account.groups.all())

    def test_submitted_group_ids_are_validated(self):
        account = User.objects.create_user(
            username="asha.rai", password=PASSWORD
        )

        response = self.client.post(
            reverse("accounts:user_update", args=[account.pk]),
            {"is_active": "on", "groups": [999999]},
        )

        self.assertEqual(response.status_code, 200)
        self.assertFalse(account.groups.exists())

    def test_manager_cannot_remove_their_own_administrative_access(self):
        account_role = Group.objects.create(name="Account Administrators")
        account_role.permissions.set(
            Permission.objects.filter(
                content_type__app_label="accounts",
                codename__in=("view_user", "add_user", "change_user"),
            )
        )
        account = User.objects.create_user(
            username="group.admin", password=PASSWORD
        )
        account.groups.add(account_role)
        self.client.force_login(account)

        response = self.client.post(
            reverse("accounts:user_update", args=[account.pk]),
            {"is_active": "on", "groups": []},
        )

        self.assertEqual(response.status_code, 200)
        account.refresh_from_db()
        self.assertIn(
            account_role,
            account.groups.all(),
            "The last administrative permission of the signed-in user must remain.",
        )

    def test_manager_cannot_deactivate_their_own_account(self):
        response = self.client.post(
            reverse("accounts:user_update", args=[self.manager.pk]),
            {"groups": [self.author_group.pk]},
        )

        self.assertEqual(response.status_code, 200)
        self.manager.refresh_from_db()
        self.assertTrue(self.manager.is_active)

    def test_account_can_be_deactivated_and_memberships_are_kept(self):
        department = Department.objects.create(name="Quality", code="QA")
        account = User.objects.create_user(
            username="asha.rai", password=PASSWORD
        )
        membership = DepartmentMembership.objects.create(
            user=account, department=department, is_primary=True
        )

        response = self.client.post(
            reverse("accounts:user_toggle_active", args=[account.pk])
        )

        account.refresh_from_db()
        membership.refresh_from_db()
        self.assertRedirects(
            response, reverse("accounts:user_detail", args=[account.pk])
        )
        self.assertFalse(account.is_active)
        self.assertFalse(membership.is_active)
        self.assertTrue(
            DepartmentMembership.objects.filter(pk=membership.pk).exists()
        )

    def test_inactive_account_can_be_reactivated(self):
        account = User.objects.create_user(
            username="asha.rai", password=PASSWORD, is_active=False
        )

        self.client.post(
            reverse("accounts:user_toggle_active", args=[account.pk])
        )

        account.refresh_from_db()
        self.assertTrue(account.is_active)

    def test_manager_cannot_deactivate_themselves_by_toggle(self):
        self.client.post(
            reverse("accounts:user_toggle_active", args=[self.manager.pk])
        )

        self.manager.refresh_from_db()
        self.assertTrue(self.manager.is_active)

    def test_last_active_superuser_cannot_be_deactivated(self):
        superuser = User.objects.create_superuser(
            username="root", email="root@example.com", password=PASSWORD
        )

        self.client.post(
            reverse("accounts:user_toggle_active", args=[superuser.pk])
        )

        superuser.refresh_from_db()
        self.assertTrue(superuser.is_active)

    def test_one_of_several_superusers_can_be_deactivated(self):
        User.objects.create_superuser(
            username="root", email="root@example.com", password=PASSWORD
        )
        second = User.objects.create_superuser(
            username="root.two", email="root2@example.com", password=PASSWORD
        )

        self.client.post(
            reverse("accounts:user_toggle_active", args=[second.pk])
        )

        second.refresh_from_db()
        self.assertFalse(second.is_active)

    def test_roles_page_lists_roles_and_their_permissions(self):
        self.author_group.permissions.add(
            Permission.objects.get(
                content_type__app_label="accounts", codename="view_user"
            )
        )

        response = self.client.get(reverse("accounts:role_list"))

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Document Author")
        self.assertContains(response, "view_user")

    def test_sidebar_exposes_administration_entries(self):
        response = self.client.get(reverse("accounts:user_list"))

        self.assertContains(response, reverse("accounts:user_list"))
        self.assertContains(response, reverse("departments:list"))
        self.assertContains(response, reverse("accounts:role_list"))

    def test_ordinary_user_does_not_see_administration_entries(self):
        ordinary = User.objects.create_user(
            username="ordinary", password=PASSWORD
        )
        self.client.force_login(ordinary)

        response = self.client.get(reverse("dashboard:index"))

        self.assertNotContains(response, reverse("accounts:user_list"))
        self.assertNotContains(response, reverse("departments:list"))

    def test_ordinary_user_cannot_toggle_accounts(self):
        account = User.objects.create_user(
            username="asha.rai", password=PASSWORD
        )
        self.client.force_login(account)

        response = self.client.post(
            reverse("accounts:user_toggle_active", args=[account.pk])
        )

        self.assertEqual(response.status_code, 403)


class SystemAdministratorRoleProtectionTests(TestCase):
    """Only Django superusers may assign or remove the protected role."""

    @classmethod
    def setUpTestData(cls):
        cls.system_admin_group = Group.objects.create(
            name="System Administrator"
        )
        cls.author_group = Group.objects.create(name="Document Author")
        cls.manager = User.objects.create_user(
            username="dms.manager", password=PASSWORD
        )
        grant(
            cls.manager,
            "accounts.view_user",
            "accounts.add_user",
            "accounts.change_user",
            "auth.view_group",
        )
        cls.superuser = User.objects.create_superuser(
            username="root", email="root@example.com", password=PASSWORD
        )
        cls.member = User.objects.create_user(
            username="existing.sa", password=PASSWORD
        )
        cls.member.groups.add(cls.system_admin_group)
        cls.employee = User.objects.create_user(
            username="employee.one", password=PASSWORD
        )

    def _create_payload(self, username="new.user", groups=None):
        return {
            "username": username,
            "first_name": "New",
            "last_name": "User",
            "email": "new@example.com",
            "employee_id": "",
            "job_title": "",
            "is_active": "on",
            "groups": groups or [],
            "password1": PASSWORD,
            "password2": PASSWORD,
        }

    def test_dms_administrator_cannot_assign_on_creation(self):
        self.client.force_login(self.manager)

        response = self.client.post(
            reverse("accounts:user_create"),
            self._create_payload(groups=[self.system_admin_group.pk]),
        )

        self.assertEqual(response.status_code, 200)
        self.assertContains(
            response, "Only a Django superuser can assign"
        )
        self.assertFalse(User.objects.filter(username="new.user").exists())

    def test_dms_administrator_cannot_assign_through_edit(self):
        self.client.force_login(self.manager)

        response = self.client.post(
            reverse("accounts:user_update", args=[self.employee.pk]),
            {"is_active": "on", "groups": [self.system_admin_group.pk]},
        )

        self.assertEqual(response.status_code, 200)
        self.assertContains(
            response, "Only a Django superuser can assign"
        )
        self.assertNotIn(
            self.system_admin_group, self.employee.groups.all()
        )

    def test_dms_administrator_cannot_remove_through_edit(self):
        self.client.force_login(self.manager)

        response = self.client.post(
            reverse("accounts:user_update", args=[self.member.pk]),
            {"is_active": "on", "groups": [self.author_group.pk]},
        )

        self.assertEqual(response.status_code, 200)
        self.assertContains(
            response, "Only a Django superuser can remove"
        )
        self.assertIn(self.system_admin_group, self.member.groups.all())
        self.assertNotIn(self.author_group, self.member.groups.all())

    def test_dms_administrator_can_edit_member_without_touching_role(self):
        self.client.force_login(self.manager)

        response = self.client.post(
            reverse("accounts:user_update", args=[self.member.pk]),
            {
                "is_active": "on",
                "job_title": "QA Lead",
                "groups": [self.system_admin_group.pk],
            },
        )

        self.assertRedirects(
            response,
            reverse("accounts:user_detail", args=[self.member.pk]),
        )
        self.member.refresh_from_db()
        self.assertEqual(self.member.job_title, "QA Lead")
        self.assertIn(self.system_admin_group, self.member.groups.all())

    def test_superuser_can_assign_through_edit(self):
        self.client.force_login(self.superuser)

        response = self.client.post(
            reverse("accounts:user_update", args=[self.employee.pk]),
            {"is_active": "on", "groups": [self.system_admin_group.pk]},
        )

        self.assertRedirects(
            response,
            reverse("accounts:user_detail", args=[self.employee.pk]),
        )
        self.assertIn(self.system_admin_group, self.employee.groups.all())

    def test_superuser_can_remove_through_edit(self):
        self.client.force_login(self.superuser)

        response = self.client.post(
            reverse("accounts:user_update", args=[self.member.pk]),
            {"is_active": "on", "groups": []},
        )

        self.assertRedirects(
            response,
            reverse("accounts:user_detail", args=[self.member.pk]),
        )
        self.assertNotIn(self.system_admin_group, self.member.groups.all())

    def test_superuser_can_assign_on_creation(self):
        self.client.force_login(self.superuser)

        response = self.client.post(
            reverse("accounts:user_create"),
            self._create_payload(
                username="new.superuser", groups=[self.system_admin_group.pk]
            ),
        )

        created = User.objects.get(username="new.superuser")
        self.assertRedirects(
            response,
            reverse("accounts:user_detail", args=[created.pk]),
        )
        self.assertIn(self.system_admin_group, created.groups.all())

    def test_dms_administrator_can_still_manage_ordinary_roles(self):
        self.client.force_login(self.manager)

        response = self.client.post(
            reverse("accounts:user_update", args=[self.employee.pk]),
            {"is_active": "on", "groups": [self.author_group.pk]},
        )

        self.assertRedirects(
            response,
            reverse("accounts:user_detail", args=[self.employee.pk]),
        )
        self.assertIn(self.author_group, self.employee.groups.all())

    def test_role_overview_marks_protected_role_read_only(self):
        self.client.force_login(self.manager)

        response = self.client.get(reverse("accounts:role_list"))

        self.assertEqual(response.status_code, 200)
        self.assertContains(
            response, "Only Django superusers can assign or remove this role."
        )
        self.assertNotContains(
            response, reverse("admin:auth_group_changelist")
        )

    def test_staff_without_group_change_permission_sees_no_admin_link(self):
        staff_viewer = User.objects.create_user(
            username="staff.viewer", password=PASSWORD, is_staff=True
        )
        grant(staff_viewer, "auth.view_group")
        self.client.force_login(staff_viewer)

        response = self.client.get(reverse("accounts:role_list"))

        self.assertEqual(response.status_code, 200)
        self.assertNotContains(
            response, reverse("admin:auth_group_changelist")
        )


class ProvisionRolesCommandTests(TestCase):
    def test_command_creates_the_eight_standard_roles(self):
        call_command("provision_roles")

        self.assertEqual(
            set(Group.objects.values_list("name", flat=True)),
            {
                "System Administrator",
                "DMS Administrator",
                "Document Controller",
                "Department Head",
                "Document Author",
                "Document Reviewer",
                "Document Approver",
                "Read Only",
            },
        )

    def test_command_is_idempotent(self):
        call_command("provision_roles")

        call_command("provision_roles")

        self.assertEqual(Group.objects.count(), 8)

    def test_system_administrator_receives_every_permission(self):
        call_command("provision_roles")

        group = Group.objects.get(name="System Administrator")
        self.assertEqual(
            set(group.permissions.values_list("codename", flat=True)),
            set(Permission.objects.values_list("codename", flat=True)),
        )

    def test_dms_administrator_manages_accounts_without_delete_rights(self):
        call_command("provision_roles")

        group = Group.objects.get(name="DMS Administrator")
        codenames = set(group.permissions.values_list("codename", flat=True))

        self.assertIn("add_user", codenames)
        self.assertIn("change_user", codenames)
        self.assertIn("add_department", codenames)
        self.assertNotIn("delete_user", codenames)
        self.assertNotIn("delete_department", codenames)

    def test_existing_grants_survive_a_second_run(self):
        call_command("provision_roles")
        group = Group.objects.get(name="Read Only")
        extra = Permission.objects.get(
            content_type__app_label="auth", codename="delete_group"
        )
        group.permissions.add(extra)

        call_command("provision_roles")

        self.assertIn(extra, Group.objects.get(name="Read Only").permissions.all())

    def test_running_the_command_does_not_delete_groups(self):
        custom = Group.objects.create(name="Custom Role")

        call_command("provision_roles")

        self.assertTrue(Group.objects.filter(pk=custom.pk).exists())
