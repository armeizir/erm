from django.contrib.auth import get_user_model
from django.contrib.auth.models import Group, Permission
from django.test import TestCase
from django.urls import reverse

from masterdata.models import (
    OrganizationUnit,
    OrganizationUnitAccessGroup,
    OrganizationUnitUserAssignment,
)


class AssignmentAdminScopeTests(TestCase):
    def test_assignment_admin_scoped(self):
        User = get_user_model()
        alpha = Group.objects.create(name="BID ALPHA")
        beta = Group.objects.create(name="BID BETA")
        unit_a = OrganizationUnit.objects.create(code="ZZA", name="Alpha")
        unit_b = OrganizationUnit.objects.create(code="ZZB", name="Beta")
        OrganizationUnitAccessGroup.objects.create(organization_unit=unit_a, group=alpha)
        OrganizationUnitAccessGroup.objects.create(organization_unit=unit_b, group=beta)
        OrganizationUnitUserAssignment.objects.create(
            user=User.objects.create_user("a"), organization_unit=unit_a
        )
        OrganizationUnitUserAssignment.objects.create(
            user=User.objects.create_user("b"), organization_unit=unit_b
        )
        perms = Permission.objects.filter(
            content_type__app_label="masterdata",
            codename__in=("view_organizationunituserassignment", "view_organizationunit"),
        )
        reader = User.objects.create_user("reader", is_staff=True)
        reader.groups.add(alpha)
        reader.user_permissions.add(*perms)
        unscoped = User.objects.create_user("unscoped", is_staff=True)
        unscoped.user_permissions.add(*perms)
        root = User.objects.create_superuser("root", "r@example.invalid", "x")

        changelist = reverse("risk_admin:masterdata_organizationunituserassignment_changelist")

        def listed(user):
            self.client.force_login(user)
            response = self.client.get(changelist)
            self.assertEqual(response.status_code, 200)
            return {a.organization_unit_id for a in response.context["cl"].result_list}

        def inline_rows(user, unit):
            self.client.force_login(user)
            response = self.client.get(
                reverse("risk_admin:masterdata_organizationunit_change", args=[unit.pk])
            )
            self.assertEqual(response.status_code, 200)
            return [
                f.instance
                for ifs in response.context["inline_admin_formsets"]
                if ifs.formset.model is OrganizationUnitUserAssignment
                for f in ifs.formset.forms
                if f.instance.pk
            ]

        self.assertEqual(listed(reader), {unit_a.pk})
        self.assertEqual(len(inline_rows(reader, unit_a)), 1)
        self.assertEqual(inline_rows(reader, unit_b), [])
        self.assertEqual(listed(root), {unit_a.pk, unit_b.pk})
        self.assertEqual(len(inline_rows(root, unit_b)), 1)
        self.assertEqual(listed(unscoped), {unit_a.pk, unit_b.pk})


class RiskAdminAssignmentScopeTests(TestCase):
    def test_risk_admin_in_bid_group_sees_full_list(self):
        User = get_user_model()
        alpha = Group.objects.create(name="BID ALPHA")
        beta = Group.objects.create(name="BID BETA")
        unit_a = OrganizationUnit.objects.create(code="ZZA", name="Alpha")
        unit_b = OrganizationUnit.objects.create(code="ZZB", name="Beta")
        OrganizationUnitAccessGroup.objects.create(organization_unit=unit_a, group=alpha)
        OrganizationUnitAccessGroup.objects.create(organization_unit=unit_b, group=beta)
        for name, unit in (("a", unit_a), ("b", unit_b)):
            OrganizationUnitUserAssignment.objects.create(
                user=User.objects.create_user(name), organization_unit=unit
            )
        perms = Permission.objects.filter(
            content_type__app_label="masterdata",
            codename__in=("view_organizationunituserassignment", "view_organizationunit"),
        )
        admin = User.objects.create_user("riskadmin", is_staff=True)
        admin.groups.add(alpha, Group.objects.create(name="Risk Admin"))
        admin.user_permissions.add(*perms)
        self.client.force_login(admin)
        response = self.client.get(
            reverse("risk_admin:masterdata_organizationunituserassignment_changelist")
        )
        self.assertEqual(response.status_code, 200)
        self.assertEqual(
            {a.organization_unit_id for a in response.context["cl"].result_list},
            {unit_a.pk, unit_b.pk},
        )
