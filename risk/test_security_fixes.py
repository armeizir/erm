from django.contrib.auth import get_user_model
from django.contrib.auth.models import Group, Permission
from django.test import RequestFactory, TestCase

from risk.admin import KPMRItemAdmin
from risk.models import (
    KontrakManajemen,
    KPMRItem,
    KPMRPeriode,
    KPMRSummary,
    ReAssessmentSummary,
)
from riskproject.admin_site import risk_admin_site

User = get_user_model()


def _grant(user, *models):
    codenames = [f"{a}_{m}" for m in models for a in ("view", "change", "delete")]
    user.user_permissions.add(*Permission.objects.filter(codename__in=codenames))


class KPMRAdminScopeTests(TestCase):
    def setUp(self):
        self.unit_a = Group.objects.create(name="BID ALPHA")
        self.unit_b = Group.objects.create(name="BID BETA")
        self.rows = {}
        for key, unit in (("a", self.unit_a), ("b", self.unit_b)):
            km = KontrakManajemen.objects.create(judul=f"KM {key}", tahun=2026, unit_bisnis=unit)
            ra = ReAssessmentSummary.objects.create(
                judul=f"RA {key}", tahun=2026, unit_bisnis=unit, kontrak_manajemen=km
            )
            summary = KPMRSummary.objects.create(
                judul=f"KPMR {key}", tahun=2026, unit_bisnis=unit, reassessment=ra
            )
            periode = KPMRPeriode.objects.create(tahun=2026, triwulan=1, unit_bisnis=unit)
            self.rows[key] = {"ra": ra, "summary": summary, "periode": periode}
        self.user = User.objects.create_user("u.a", password="x", is_staff=True)
        self.user.groups.add(self.unit_a)
        _grant(self.user, "kpmrsummary", "kpmrperiode", "kpmritem")
        self.su = User.objects.create_superuser("root", "r@example.com", "x")

    def _req(self, user, path="/admin/"):
        request = RequestFactory().get(path)
        request.user = user
        return request

    def test_kpmr_admins_scoped_to_units(self):
        for model, key in ((KPMRSummary, "summary"), (KPMRPeriode, "periode")):
            ma = risk_admin_site._registry[model]
            ids = set(ma.get_queryset(self._req(self.user)).values_list("pk", flat=True))
            self.assertEqual(ids, {self.rows["a"][key].pk})
            self.assertTrue(ma.has_change_permission(self._req(self.user), self.rows["a"][key]))
            self.assertFalse(ma.has_change_permission(self._req(self.user), self.rows["b"][key]))
            self.assertFalse(ma.has_view_permission(self._req(self.user), self.rows["b"][key]))
            self.assertFalse(ma.has_delete_permission(self._req(self.user), self.rows["b"][key]))
            su_ids = set(ma.get_queryset(self._req(self.su)).values_list("pk", flat=True))
            self.assertEqual(su_ids, {self.rows["a"][key].pk, self.rows["b"][key].pk})
        # change views through the real routes
        self.client.force_login(self.user)
        for name, key in (("kpmrsummary", "summary"), ("kpmrperiode", "periode")):
            own = self.client.get(f"/admin/risk/{name}/{self.rows['a'][key].pk}/change/")
            self.assertEqual(own.status_code, 200)
            other = self.client.get(f"/admin/risk/{name}/{self.rows['b'][key].pk}/change/")
            self.assertIn(other.status_code, (302, 403, 404))
            self.assertNotEqual(other.status_code, 200)
        self.client.force_login(self.su)
        for name, key in (("kpmrsummary", "summary"), ("kpmrperiode", "periode")):
            for k in ("a", "b"):
                r = self.client.get(f"/admin/risk/{name}/{self.rows[k][key].pk}/change/")
                self.assertEqual(r.status_code, 200)

        # FK choices
        ma = risk_admin_site._registry[KPMRSummary]
        req = self._req(self.user)
        for fname, expected in (("unit_bisnis", self.unit_a.pk), ("reassessment", self.rows["a"]["ra"].pk)):
            ff = ma.formfield_for_foreignkey(KPMRSummary._meta.get_field(fname), req)
            self.assertEqual(set(ff.queryset.values_list("pk", flat=True)), {expected})
        ma = risk_admin_site._registry[KPMRPeriode]
        ff = ma.formfield_for_foreignkey(KPMRPeriode._meta.get_field("unit_bisnis"), req)
        self.assertEqual(set(ff.queryset.values_list("pk", flat=True)), {self.unit_a.pk})
        ff = risk_admin_site._registry[KPMRSummary].formfield_for_foreignkey(
            KPMRSummary._meta.get_field("unit_bisnis"), self._req(self.su)
        )
        self.assertLessEqual({self.unit_a.pk, self.unit_b.pk}, set(ff.queryset.values_list("pk", flat=True)))


class KPMRAllAdminsScopeTests(TestCase):
    def setUp(self):
        from risk.models import (
            ItemKontrakManajemen,
            KPMRIndikatorResmi,
            KPMRSubIndikatorResmi,
            MasterBagianKM,
            MasterTemplateKM,
            ReAssessmentItem,
        )

        template = MasterTemplateKM.objects.create(tahun=2026, nama="T")
        master = MasterBagianKM.objects.create(template=template, kode_bagian="A", nama_bagian="K", urutan=1)
        self.unit_a = Group.objects.create(name="BID ALPHA")
        self.unit_b = Group.objects.create(name="BID BETA")
        self.rows = {}
        for key, unit in (("a", self.unit_a), ("b", self.unit_b)):
            km = KontrakManajemen.objects.create(judul=f"KM {key}", tahun=2026, unit_bisnis=unit)
            km_item = ItemKontrakManajemen.objects.create(
                kontrak=km, master_bagian=master, no_urut=1, indikator_kinerja_kunci="K"
            )
            ra = ReAssessmentSummary.objects.create(
                judul=f"RA {key}", tahun=2026, unit_bisnis=unit, kontrak_manajemen=km
            )
            ra_item = ReAssessmentItem.objects.create(
                summary=ra, no_item=1, km_item=km_item, no_risiko=1,
                peristiwa_risiko="R", deskripsi_peristiwa_risiko="D",
            )
            summary = KPMRSummary.objects.create(judul=f"K {key}", tahun=2026, unit_bisnis=unit, reassessment=ra)
            item = KPMRItem.objects.filter(summary=summary).first() or KPMRItem.objects.create(
                summary=summary, no_item=1, reassessment_item=ra_item
            )
            periode = KPMRPeriode.objects.create(tahun=2026, triwulan=1, unit_bisnis=unit)
            ind = KPMRIndikatorResmi.objects.create(periode=periode, kode="I1", nama="I", bobot=10)
            sub = KPMRSubIndikatorResmi.objects.create(indikator=ind, kode="IDENTIFIKASI", nama="S", bobot=10)
            self.rows[key] = {
                KPMRSummary: summary, KPMRItem: item, KPMRPeriode: periode,
                KPMRIndikatorResmi: ind, KPMRSubIndikatorResmi: sub,
                ReAssessmentSummary: ra,
            }
        self.user = User.objects.create_user("u.a", password="x", is_staff=True)
        self.user.groups.add(self.unit_a)
        self.su = User.objects.create_superuser("root", "r@example.com", "x")
        self.KPMRIndikatorResmi, self.KPMRSubIndikatorResmi = KPMRIndikatorResmi, KPMRSubIndikatorResmi

    def _req(self, user):
        request = RequestFactory().get("/admin/")
        request.user = user
        return request

    def _admin(self, model):
        return KPMRItemAdmin(KPMRItem, risk_admin_site) if model is KPMRItem else risk_admin_site._registry[model]

    def test_all_kpmr_admins_exact_id_sets(self):
        for model in (KPMRSummary, KPMRItem, KPMRPeriode, self.KPMRIndikatorResmi, self.KPMRSubIndikatorResmi):
            a, b = self.rows["a"][model], self.rows["b"][model]
            ma = self._admin(model)
            self.assertEqual(set(ma.get_queryset(self._req(self.user)).values_list("pk", flat=True)), {a.pk}, model)
            self.assertEqual(
                set(ma.get_queryset(self._req(self.su)).values_list("pk", flat=True)), {a.pk, b.pk}, model
            )
            self.assertTrue(ma.has_view_permission(self._req(self.su), b))

    def test_every_editable_fk_choice_excludes_other_unit(self):
        from django.db.models import ForeignKey

        for model in (KPMRSummary, KPMRItem, KPMRPeriode, self.KPMRIndikatorResmi, self.KPMRSubIndikatorResmi):
            ma = self._admin(model)
            req = self._req(self.user)
            editable = set(ma.get_fields(req)) - set(ma.get_readonly_fields(req))
            for field in model._meta.get_fields():
                if not isinstance(field, ForeignKey) or field.name not in editable:
                    continue
                ff = ma.formfield_for_foreignkey(field, req)
                target = field.related_model
                other = self.rows["b"].get(target) or (self.unit_b if target is Group else None)
                self.assertIsNotNone(other, f"{model.__name__}.{field.name}")
                self.assertNotIn(other.pk, set(ff.queryset.values_list("pk", flat=True)), f"{model.__name__}.{field.name}")
                self.assertIn(
                    ma.formfield_for_foreignkey(field, self._req(self.su)).queryset.filter(pk=other.pk).exists(),
                    (True,),
                )


class OfficialKPMRReadOnlyTests(TestCase):
    def test_official_kpmr_models_are_read_only_for_unit_roles(self):
        from risk.access_policy import permission_specs_for_level

        for level in ("READ", "EDIT", "ADMIN"):
            specs = permission_specs_for_level(level)
            for model in ("kpmrperiode", "kpmrindikatorresmi", "kpmrsubindikatorresmi"):
                self.assertIn(("risk", f"view_{model}"), specs)
                for action in ("add", "change", "delete"):
                    self.assertNotIn(("risk", f"{action}_{model}"), specs)


class KMPdfAuthorizationTests(TestCase):
    def setUp(self):
        self.unit_a = Group.objects.create(name="BID ALPHA")
        self.unit_b = Group.objects.create(name="BID BETA")
        self.corp = Group.objects.create(name="KORPORAT")
        self.km_a = KontrakManajemen.objects.create(judul="KM a", tahun=2026, unit_bisnis=self.unit_a)
        self.km_b = KontrakManajemen.objects.create(judul="KM b", tahun=2026, unit_bisnis=self.unit_b)
        self.km_c = KontrakManajemen.objects.create(judul="KM c", tahun=2026, unit_bisnis=self.corp)
        self.user = User.objects.create_user("u.a", password="x", is_staff=True)
        self.user.groups.add(self.unit_a)
        self.user.user_permissions.add(
            Permission.objects.get(codename="view_kontrakmanajemen", content_type__app_label="risk", content_type__model="kontrakmanajemen")
        )
        self.su = User.objects.create_superuser("root", "r@example.com", "x")

    def test_km_pdf_requires_object_view_permission(self):
        self.client.force_login(self.user)
        r = self.client.get(f"/admin/risk/kontrakmanajemen/{self.km_b.pk}/pdf/")
        self.assertEqual(r.status_code, 403)
        r = self.client.get(f"/admin/risk/kontrakmanajemen/{self.km_a.pk}/pdf/")
        self.assertEqual(r.status_code, 200)
        self.assertEqual(r["Content-Type"], "application/pdf")
        # Korporat route refuses non-corporate contracts
        self.client.force_login(self.su)
        r = self.client.get(f"/admin/risk/kontrakmanajemenkorporat/{self.km_a.pk}/pdf/")
        self.assertEqual(r.status_code, 403)
        r = self.client.get(f"/admin/risk/kontrakmanajemenkorporat/{self.km_c.pk}/pdf/")
        self.assertEqual(r.status_code, 200)
        for km in (self.km_a, self.km_b):
            r = self.client.get(f"/admin/risk/kontrakmanajemen/{km.pk}/pdf/")
            self.assertEqual(r.status_code, 200)


class CorporateProfilePdfTests(TestCase):
    def test_corporate_profile_pdf_requires_view_permission(self):
        from risk.models import ProfilRisikoKorporatSummary

        summary = ProfilRisikoKorporatSummary.objects.create(judul="Profil Korporat 2026", tahun=2026)
        url = f"/admin/risk/profilrisikokorporatsummary/{summary.pk}/pdf/"
        plain = User.objects.create_user("plain", password="x", is_staff=True)
        self.client.force_login(plain)
        self.assertEqual(self.client.get(url).status_code, 403)
        viewer = User.objects.create_user("viewer", password="x", is_staff=True)
        viewer.user_permissions.add(Permission.objects.get(codename="view_profilrisikokorporatsummary"))
        self.client.force_login(viewer)
        r = self.client.get(url)
        self.assertEqual(r.status_code, 200)
        self.assertEqual(r["Content-Type"], "application/pdf")


class FinalizeSignTests(TestCase):
    def setUp(self):
        from risk.models import RKMSummary

        self.unit_a = Group.objects.create(name="BID ALPHA")
        self.unit_b = Group.objects.create(name="BID BETA")
        self.rkm = {}
        for key, unit in (("a", self.unit_a), ("b", self.unit_b)):
            km = KontrakManajemen.objects.create(judul=f"KM {key}", tahun=2026, unit_bisnis=unit)
            self.rkm[key] = RKMSummary.objects.create(
                judul=f"RKM {key}", tahun=2026, bulan=1, unit_bisnis=unit, kontrak_manajemen=km
            )
        self.viewer = User.objects.create_user("viewer", password="x", is_staff=True)
        self.editor = User.objects.create_user("editor", password="x", is_staff=True)
        for u in (self.viewer, self.editor):
            u.groups.add(self.unit_a)
            u.user_permissions.add(Permission.objects.get(codename="view_rkmsummary"))
        self.editor.user_permissions.add(Permission.objects.get(codename="change_rkmsummary"))

    def _post(self, user, *keys):
        self.client.force_login(user)
        return self.client.post(
            "/admin/risk/rkmsummary/",
            {"action": "finalize_sign_selected", "_selected_action": [self.rkm[k].pk for k in keys]},
        )

    def test_finalize_sign_requires_change_permission(self):
        from risk.models import RKMSummary

        ma = risk_admin_site._registry[RKMSummary]
        req = RequestFactory().get("/admin/risk/rkmsummary/")
        req.user = self.viewer
        self.assertNotIn("finalize_sign_selected", ma.get_actions(req))
        req.user = self.editor
        self.assertIn("finalize_sign_selected", ma.get_actions(req))

        self._post(self.viewer, "a")
        self.rkm["a"].refresh_from_db()
        self.assertNotEqual(self.rkm["a"].status, "Final")

        self._post(self.editor, "a", "b")
        for k in ("a", "b"):
            self.rkm[k].refresh_from_db()
        self.assertEqual(self.rkm["a"].status, "Final")
        self.assertEqual(self.rkm["a"].status_pengajuan, "Disetujui")
        self.assertNotEqual(self.rkm["b"].status, "Final")


class ExecutiveDashboardPermissionTests(TestCase):
    URLS = ("/api/bod-phase2/", "/strategy-risk-map/", "/executive-risk-v2/")

    def test_executive_dashboards_require_corporate_view_permission(self):
        plain = User.objects.create_user("plain", password="x", is_staff=True)
        holder = User.objects.create_user("holder", password="x", is_staff=True)
        holder.user_permissions.add(Permission.objects.get(codename="view_profilrisikokorporatitem"))
        for url in self.URLS:
            self.client.force_login(plain)
            self.assertEqual(self.client.get(url).status_code, 403, url)
            self.client.force_login(holder)
            self.assertEqual(self.client.get(url).status_code, 200, url)


class GenerateItemsTests(TestCase):
    def setUp(self):
        from django.test import Client

        from risk.models import (
            BagianKontrakManajemen,
            ItemKontrakManajemen,
            MasterBagianKM,
            MasterTemplateKM,
            RKMSummary,
        )

        self.unit_a = Group.objects.create(name="BID ALPHA")
        self.unit_b = Group.objects.create(name="BID BETA")
        template = MasterTemplateKM.objects.create(tahun=2026, nama="T")
        master = MasterBagianKM.objects.create(template=template, kode_bagian="A", nama_bagian="K", urutan=1)
        self.rkm = {}
        for key, unit in (("a", self.unit_a), ("b", self.unit_b)):
            km = KontrakManajemen.objects.create(judul=f"KM {key}", tahun=2026, unit_bisnis=unit, template=template)
            bagian = BagianKontrakManajemen.objects.create(kontrak=km, kode_bagian="A", nama_bagian="K")
            ItemKontrakManajemen.objects.create(
                kontrak=km, bagian=bagian, master_bagian=master, no_urut=1,
                indikator_kinerja_kunci="KPI", satuan="%", bobot=10, target="100",
            )
            self.rkm[key] = RKMSummary.objects.create(
                judul=f"RKM {key}", tahun=2026, bulan=1, unit_bisnis=unit, kontrak_manajemen=km
            )
        self.viewer = User.objects.create_user("viewer", password="x", is_staff=True)
        self.editor = User.objects.create_user("editor", password="x", is_staff=True)
        for u in (self.viewer, self.editor):
            u.groups.add(self.unit_a)
            u.user_permissions.add(Permission.objects.get(codename="view_rkmsummary"))
        self.editor.user_permissions.add(Permission.objects.get(codename="change_rkmsummary"))
        self.Client = Client

    def _url(self, key):
        return f"/admin/risk/rkmsummary/{self.rkm[key].pk}/generate-items/"

    def test_generate_items_requires_post_and_change_permission(self):
        self.client.force_login(self.editor)
        r = self.client.get(self._url("a"))
        self.assertIn(r.status_code, (200, 405))
        self.assertEqual(self.rkm["a"].item.count(), 0)

        csrf_client = self.Client(enforce_csrf_checks=True)
        csrf_client.force_login(self.editor)
        self.assertEqual(csrf_client.post(self._url("a")).status_code, 403)
        self.assertEqual(self.rkm["a"].item.count(), 0)

        self.client.force_login(self.viewer)
        self.assertEqual(self.client.post(self._url("a")).status_code, 403)
        self.assertEqual(self.rkm["a"].item.count(), 0)

        self.client.force_login(self.editor)
        self.assertIn(self.client.post(self._url("b")).status_code, (403, 404))
        self.assertEqual(self.rkm["b"].item.count(), 0)

        self.client.post(self._url("a"))
        self.assertEqual(self.rkm["a"].item.count(), 1)

        final = self.rkm["a"].__class__.objects.get(pk=self.rkm["a"].pk)
        final.item.all().delete()
        final.__class__.objects.filter(pk=final.pk).update(status="Final", status_pengajuan="Disetujui")
        self.client.post(self._url("a"))
        self.assertEqual(final.item.count(), 0)


class ReAssessmentKMItemScopeTests(TestCase):
    def setUp(self):
        from risk.models import ItemKontrakManajemen, MasterBagianKM, MasterTemplateKM

        self.unit_a = Group.objects.create(name="BID ALPHA")
        self.unit_b = Group.objects.create(name="BID BETA")
        template = MasterTemplateKM.objects.create(tahun=2026, nama="T")
        master = MasterBagianKM.objects.create(template=template, kode_bagian="A", nama_bagian="K", urutan=1)
        self.items, self.profiles = {}, {}
        for key, unit in (("a", self.unit_a), ("b", self.unit_b)):
            km = KontrakManajemen.objects.create(judul=f"KM {key}", tahun=2026, unit_bisnis=unit)
            self.items[key] = ItemKontrakManajemen.objects.create(
                kontrak=km, master_bagian=master, no_urut=1, indikator_kinerja_kunci=f"KPI {key}"
            )
            self.profiles[key] = ReAssessmentSummary.objects.create(
                judul=f"RA {key}", tahun=2026, unit_bisnis=unit, kontrak_manajemen=km
            )
        self.user = User.objects.create_user("u.a", password="x", is_staff=True)
        self.user.groups.add(self.unit_a)
        self.su = User.objects.create_superuser("root", "r@example.com", "x")

    def _choices(self, admin_obj, user, **params):
        from types import SimpleNamespace

        from risk.models import ReAssessmentItem

        request = RequestFactory().get("/admin/risk/reassessmentsummary/add/", params)
        request.user = user
        request.resolver_match = SimpleNamespace(kwargs={})
        field = admin_obj.formfield_for_foreignkey(ReAssessmentItem._meta.get_field("km_item"), request)
        return set(field.queryset.values_list("pk", flat=True))

    def test_reassessment_km_item_choices_scoped(self):
        from risk.models import ReAssessmentItem

        a, b = self.items["a"].pk, self.items["b"].pk
        for admin_obj in (
            risk_admin_site._registry[ReAssessmentSummary].inlines[0](ReAssessmentSummary, risk_admin_site),
            risk_admin_site._registry[ReAssessmentItem],
        ):
            self.assertEqual(self._choices(admin_obj, self.user), {a})
            self.assertNotIn(b, self._choices(admin_obj, self.user, summary=self.profiles["b"].pk))
            self.assertLessEqual(self._choices(admin_obj, self.user, summary=self.profiles["a"].pk), {a})
            self.assertEqual(self._choices(admin_obj, self.su), {a, b})


class KMPdfButtonRouteTests(TestCase):
    def test_km_pdf_button_links_follow_contract_unit(self):
        from risk.models import RKMSummary

        corp = Group.objects.create(name="KORPORAT")
        unit = Group.objects.create(name="BID ALPHA")
        ma = risk_admin_site._registry[RKMSummary]
        for group, route in ((corp, "kontrakmanajemenkorporat"), (unit, "kontrakmanajemen")):
            km = KontrakManajemen.objects.create(judul=f"KM {group.name}", tahun=2026, unit_bisnis=group)
            rkm = RKMSummary.objects.create(
                judul="R", tahun=2026, bulan=1, unit_bisnis=group, kontrak_manajemen=km
            )
            html = str(ma.km_pdf_button(rkm))
            self.assertIn(f"/admin/risk/{route}/{km.pk}/pdf/", html)


class ReAssessmentKMItemRiskAdminTests(ReAssessmentKMItemScopeTests):
    def test_risk_admin_keeps_all_km_item_choices(self):
        from risk.models import ReAssessmentItem

        ra_admin = Group.objects.create(name="Risk Admin")
        user = User.objects.create_user("ra", password="x", is_staff=True)
        user.groups.add(ra_admin)
        both = {self.items["a"].pk, self.items["b"].pk}
        for admin_obj in (
            risk_admin_site._registry[ReAssessmentSummary].inlines[0](ReAssessmentSummary, risk_admin_site),
            risk_admin_site._registry[ReAssessmentItem],
        ):
            self.assertEqual(self._choices(admin_obj, user), both)

    def test_item_admin_object_id_branch_scoped(self):
        from types import SimpleNamespace

        from risk.models import ReAssessmentItem

        ra_item_b = ReAssessmentItem.objects.create(
            summary=self.profiles["b"], no_item=1, km_item=self.items["b"], no_risiko=1,
            peristiwa_risiko="R", deskripsi_peristiwa_risiko="D",
        )
        ra_item_a = ReAssessmentItem.objects.create(
            summary=self.profiles["a"], no_item=1, km_item=self.items["a"], no_risiko=1,
            peristiwa_risiko="R", deskripsi_peristiwa_risiko="D",
        )
        ma = risk_admin_site._registry[ReAssessmentItem]
        field = ReAssessmentItem._meta.get_field("km_item")
        for obj, expected in ((ra_item_a, {self.items["a"].pk}), (ra_item_b, set())):
            request = RequestFactory().get("/")
            request.user = self.user
            request.resolver_match = SimpleNamespace(kwargs={"object_id": str(obj.pk)})
            ff = ma.formfield_for_foreignkey(field, request)
            self.assertEqual(set(ff.queryset.values_list("pk", flat=True)), expected)
        request.user = self.su
        request.resolver_match = SimpleNamespace(kwargs={"object_id": str(ra_item_b.pk)})
        ff = ma.formfield_for_foreignkey(field, request)
        self.assertEqual(set(ff.queryset.values_list("pk", flat=True)), {self.items["b"].pk})


class OfficialKPMRReviewerTests(TestCase):
    GROUP = "Reviewer KPMR - Sub Bidang Manajemen Risiko"
    MODELS = ("kpmrperiode", "kpmrindikatorresmi", "kpmrsubindikatorresmi")

    def setUp(self):
        from decimal import Decimal

        from django.core.management import call_command

        from risk.models import KPMRIndikatorResmi

        self.unit = Group.objects.create(name="BID ALPHA")
        self.periode = KPMRPeriode.objects.create(
            tahun=2026, triwulan=1, unit_bisnis=self.unit, status="final",
            skor_total=Decimal("80.00"), rating="FAIR", catatan="Diimpor dari kertas kerja",
        )
        for kode in ("I1", "I2", "I3", "I4"):
            KPMRIndikatorResmi.objects.create(
                periode=self.periode, kode=kode, nama=kode, bobot=Decimal("25"),
                hasil=Decimal("80"), skor=Decimal("20"),
            )
        call_command("sync_simple_access_roles", apply=True, stdout=__import__("io").StringIO())
        self.editor = User.objects.create_user("editor", password="x", is_staff=True)
        self.editor.groups.add(self.unit, Group.objects.get(name="ROLE - ACCESS - EDIT"))
        self.reviewer = User.objects.create_user("reviewer", password="x", is_staff=True)
        self.reviewer.groups.add(Group.objects.get(name=self.GROUP))

    def _post_data(self, skor):
        return {
            "tahun": 2026, "triwulan": 1, "unit_bisnis": self.unit.pk, "status": "final",
            "skor_total": skor, "rating": "FAIR", "catatan": "Diimpor dari kertas kerja",
            "indikator_resmi-TOTAL_FORMS": 0, "indikator_resmi-INITIAL_FORMS": 0,
            "indikator_resmi-MIN_NUM_FORMS": 0, "indikator_resmi-MAX_NUM_FORMS": 1000,
        }

    def _calc(self):
        from risk.services.kpmr_automation import calculate_kpmr_for_unit

        c = calculate_kpmr_for_unit(2026, 1, self.unit)
        return c.final_score, c.final_rating

    def test_reviewer_group_exists_with_add_change_and_is_not_org_or_role(self):
        from risk.access_policy import is_organizational_group_name

        group = Group.objects.get(name=self.GROUP)
        self.assertFalse(is_organizational_group_name(group.name))
        self.assertFalse(group.name.startswith("ROLE - "))
        self.assertEqual(
            set(group.permissions.values_list("codename", flat=True)),
            {f"{a}_{m}" for a in ("add", "change") for m in self.MODELS},
        )

    def test_sync_simple_access_roles_leaves_reviewer_group_alone(self):
        from io import StringIO

        from django.core.management import call_command

        self.reviewer.groups.add(self.unit)
        before = set(Group.objects.get(name=self.GROUP).permissions.values_list("pk", flat=True))
        call_command("sync_simple_access_roles", apply=True, remove_legacy_role_groups=True, stdout=StringIO())
        group = Group.objects.get(name=self.GROUP)
        self.assertEqual(set(group.permissions.values_list("pk", flat=True)), before)
        self.assertTrue(self.reviewer.groups.filter(pk=group.pk).exists())

    def test_unit_edit_user_cannot_change_official_kpmr_but_reviewer_can(self):
        before = self._calc()
        self.assertIsNotNone(before[0])
        urls = [
            f"/admin/risk/kpmrperiode/{self.periode.pk}/change/",
            f"/admin/risk/kpmrindikatorresmi/{self.periode.indikator_resmi.first().pk}/change/",
        ]
        self.client.force_login(self.editor)
        for url in urls:
            self.assertEqual(self.client.post(url, self._post_data("10.00")).status_code, 403)
        self.periode.refresh_from_db()
        self.assertEqual(str(self.periode.skor_total), "80.00")
        self.assertEqual(self._calc(), before)

        self.client.force_login(self.reviewer)
        r = self.client.post(urls[0], self._post_data("50.00"))
        self.assertEqual(r.status_code, 302)
        self.periode.refresh_from_db()
        self.assertEqual(str(self.periode.skor_total), "50.00")


class CorporateQuerysetScopingTests(TestCase):
    def setUp(self):
        from corporate_risk.models import RiskMetric
        from risk.models import ProfilRisikoKorporatItem, ProfilRisikoKorporatSummary

        from masterdata.models import MasterBUMN

        summary = ProfilRisikoKorporatSummary.objects.create(judul="P", tahun=2026)
        bumn = MasterBUMN.objects.create(nama="B", kode="B")
        self.items = [
            ProfilRisikoKorporatItem.objects.create(
                summary=summary, no_item=n, peristiwa_risiko=f"R{n}", bumn=bumn
            )
            for n in (1, 2)
        ]
        for item in self.items:
            RiskMetric.objects.create(
                corporate_risk_item=item, name=f"M{item.no_item}", risk_appetite_threshold=5,
            )
        self.holder = User.objects.create_user("holder", password="x", is_staff=True)
        self.holder.user_permissions.add(Permission.objects.get(codename="view_profilrisikokorporatitem"))

    def _only_first(self, user):
        from risk.models import ProfilRisikoKorporatItem

        return ProfilRisikoKorporatItem.objects.filter(pk=self.items[0].pk)

    def test_bod_phase2_metrics_derive_from_accessible_corporate_items(self):
        from unittest.mock import patch

        self.client.force_login(self.holder)
        with patch("risk.bod_phase2.get_accessible_corporate_risk_items", self._only_first):
            data = self.client.get("/api/bod-phase2/").json()
        ids = {row["corporate_risk_item_id"] for row in data["risk_appetite"]["assessments"]}
        self.assertEqual(ids, {self.items[0].pk})
        data = self.client.get("/api/bod-phase2/").json()
        ids = {row["corporate_risk_item_id"] for row in data["risk_appetite"]["assessments"]}
        self.assertEqual(ids, {i.pk for i in self.items})

    def test_strategy_risk_map_items_derive_from_accessible_corporate_items(self):
        from unittest.mock import patch

        from risk.strategy_risk_map import _corporate_items

        with patch("risk.strategy_risk_map.get_accessible_corporate_risk_items", self._only_first):
            got = set(_corporate_items(2026, self.holder).values_list("pk", flat=True))
        self.assertEqual(got, {self.items[0].pk})
        plain = User.objects.create_user("plain", password="x", is_staff=True)
        self.assertEqual(_corporate_items(2026, plain).count(), 0)
        self.assertEqual(_corporate_items(2026, self.holder).count(), 2)

    def test_executive_v2_empty_state_has_no_workbook_data(self):
        from risk.models import ProfilRisikoKorporatItem

        ProfilRisikoKorporatItem.objects.all().delete()
        self.client.force_login(self.holder)
        r = self.client.get("/executive-risk-v2/")
        self.assertEqual(r.status_code, 200)
        self.assertNotContains(r, "Gangguan Padam")
        self.assertNotContains(r, "6726701018")
