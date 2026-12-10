from datetime import timedelta

from django.contrib.auth.models import Group, Permission, User
from django.db import IntegrityError, transaction
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from masterdata.models import MasterBUMN, OrganizationUnit, OrganizationUnitAccessGroup
from risk.models import KategoriRisiko, ProfilRisikoKorporatItem, ProfilRisikoKorporatRelasiUnit, ProfilRisikoKorporatSummary
from smt.models import Document
from .models import RiskAppetiteVersion


class PolicyWorkflowTests(TestCase):
    def setUp(self):
        self.group = Group.objects.create(name="RAF unit")
        self.users = []
        for name, roles in [("penulis", ["add_riskappetitestatement", "change_riskappetiteversion", "delete_riskappetiteversion"]),
                            ("reviewer", ["review_policy"]), ("pengesah", ["approve_policy"])]:
            user = User.objects.create_user(name, is_staff=True)
            user.groups.add(self.group)
            user.user_permissions.add(*Permission.objects.filter(content_type__app_label="risk_appetite",
                codename__in=["view_riskappetiteversion", *roles]))
            self.users.append(user)
        self.client.force_login(self.users[0])
        unit = OrganizationUnit.objects.create(code="RAF", name="Unit RAF")
        OrganizationUnitAccessGroup.objects.create(group=self.group, organization_unit=unit)
        document = Document.objects.create(jenis="PI", judul="Test", nomor="RAF", unit_pemilik=unit)
        category = KategoriRisiko.objects.create(kode="RAF", nama="Test")
        today = timezone.localdate()
        summary = ProfilRisikoKorporatSummary.objects.create(tahun=today.year)
        risk = ProfilRisikoKorporatItem.objects.create(summary=summary, no_item=1,
            bumn=MasterBUMN.objects.create(nama="RAF", kode="RAF"))
        ProfilRisikoKorporatRelasiUnit.objects.create(risiko_korporat=risk, unit_bisnis=self.group, role="leader")
        self.data = dict(code="RAS-01", owner=self.group.pk, year=today.year, start=today, end=today,
                         objective="Sasaran", category=category.pk, policy="Kebijakan", classification="Rendah",
                         rationale="Keputusan", document=document.pk, document_revision="00")
        self.data.update({"boundaries-TOTAL_FORMS": 4, "boundaries-INITIAL_FORMS": 0,
                          "mappings-TOTAL_FORMS": 1, "mappings-INITIAL_FORMS": 0, "mappings-0-risk": risk.pk})
        for i, kind in enumerate(("Capacity", "Appetite", "Tolerance", "Limit")):
            fields = dict(kind=kind, measure="Operasional", value=0, unit="jam", horizon="Bulanan",
                          direction="Naik", operator="<=", source="Data uji")
            self.data.update({f"boundaries-{i}-{key}": value for key, value in fields.items()})

    def create(self):
        # Isolated workflow fixture: approvals now require dated, active evidence.
        Document.objects.filter(pk=self.data['document']).update(
            status='active', tanggal_berlaku=timezone.localdate().replace(month=1, day=1))
        response = self.client.post(reverse("raf-new"), self.data)
        self.assertEqual(response.status_code, 302)
        return RiskAppetiteVersion.objects.get(number=1)

    def action(self, item, step):
        return self.client.post(reverse("raf-action", args=[item.pk, step])).status_code

    def test_pages_and_scope(self):
        item = self.create()
        for slug in ("dashboard", "statements", "boundaries", "mapping", "breaches", "audit"):
            self.assertEqual(self.client.get(reverse("raf-section", args=[slug])).status_code, 200)
        self.assertEqual(self.client.get(reverse("raf-detail", args=[item.pk])).status_code, 200)
        self.users[0].groups.clear()
        self.assertEqual(self.client.get(reverse("raf-detail", args=[item.pk])).status_code, 404)
        self.assertNotContains(self.client.get(reverse("raf-section", args=["statements"])), "RAS-01")
        self.assertEqual(self.action(item, "Review"), 404)

    def test_workflow_clone_and_lock(self):
        item = self.create()
        self.assertEqual(item.boundaries.count(), 4)
        self.assertTrue(item.boundaries.filter(value=0).exists())
        self.assertEqual(self.action(item, "Effective"), 400)
        self.assertEqual(self.action(item, "Review"), 302)
        self.assertEqual(self.action(item, "Approval"), 403)
        self.client.force_login(self.users[1])
        self.assertEqual(self.action(item, "Approval"), 302)
        self.client.force_login(self.users[2])
        self.assertEqual(self.action(item, "Effective"), 302)
        self.client.force_login(self.users[0])
        self.assertEqual(self.client.post(reverse("raf-detail", args=[item.pk]), self.data).status_code, 403)
        with self.assertRaises(IntegrityError), transaction.atomic():
            item.boundaries.update(value=1)
        self.assertEqual(self.action(item, "revise"), 302)
        revision = RiskAppetiteVersion.objects.get(number=2)
        self.assertEqual(revision.boundaries.count(), 4)
        self.assertEqual(self.action(item, "revise"), 400)
        self.assertEqual(self.action(revision, "withdraw"), 302)
        self.assertEqual(item.events.count(), 4)

    def test_edit_and_stale_post(self):
        item = self.create()
        data = {**self.data, "policy": "Revisi draf", "revision": item.events.latest("pk").pk,
                "boundaries-INITIAL_FORMS": 4, "mappings-INITIAL_FORMS": 1,
                "mappings-0-id": item.mappings.get().pk}
        for i, bound in enumerate(item.boundaries.order_by("pk")):
            data[f"boundaries-{i}-id"] = bound.pk
        url = reverse("raf-detail", args=[item.pk])
        self.assertEqual(self.client.post(url, data).status_code, 302)
        item.refresh_from_db()
        self.assertEqual(item.policy, "Revisi draf")
        self.assertEqual(self.client.post(url, data).status_code, 400)

    def test_invalid_inputs(self):
        for change in [{"boundaries-0-value": ""}, {"boundaries-0-unit": " "},
                       {"boundaries-0-measure": "Probabilitas"}, {"end": timezone.localdate()-timedelta(days=1)},
                       {"owner": Group.objects.create(name="Lain").pk}]:
            with self.subTest(change=change):
                self.assertEqual(self.client.post(reverse("raf-new"), {**self.data, **change}).status_code, 200)
                self.assertFalse(RiskAppetiteVersion.objects.exists())

    def test_expired_draft_cannot_be_activated(self):
        today = timezone.localdate()
        end = today - timedelta(days=1)
        self.data.update(start=end, end=end, year=end.year)
        item = self.create()
        self.assertEqual(self.action(item, "Review"), 302)
        self.client.force_login(self.users[1])
        self.assertEqual(self.action(item, "Approval"), 302)
        self.client.force_login(self.users[2])
        self.assertEqual(self.action(item, "Effective"), 400)
        item.refresh_from_db()
        self.assertEqual(item.status, "Approval")

    def test_separation_of_duties_and_supersession(self):
        item = self.create()
        author, reviewer, approver = self.users
        author.user_permissions.add(Permission.objects.get(codename="review_policy"))
        reviewer.user_permissions.add(Permission.objects.get(codename="approve_policy"))
        for cycle in (1, 2):
            self.client.force_login(author)
            if cycle == 2:
                self.assertEqual(self.action(item, "revise"), 302)
                item = RiskAppetiteVersion.objects.get(number=2)
            self.assertEqual(self.action(item, "Review"), 302)
            self.assertEqual(self.action(item, "Approval"), 403)
            self.client.force_login(reviewer)
            self.assertEqual(self.action(item, "Approval"), 302)
            self.assertEqual(self.action(item, "Effective"), 403)
            self.client.force_login(approver)
            self.assertEqual(self.action(item, "Effective"), 302)
        self.assertEqual(RiskAppetiteVersion.objects.get(number=1).status, "Superseded")
        self.assertEqual(RiskAppetiteVersion.objects.filter(status="Effective").count(), 1)
