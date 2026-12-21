from datetime import date
from django.apps import apps
from django.contrib.auth import get_user_model
from django.contrib.auth.models import Group,Permission
from django.core.exceptions import PermissionDenied,ValidationError
from django.db import transaction
from django.test import TestCase
from .models import PenugasanUnitBisnis,ProfilRisikoKorporatSummary,ProfilRisikoKorporatItem,ProfilRisikoKorporatPenyebab
from .pi_control_models import PIControlAssessment,PIControlReview
from . import pi_control_service as svc

class PIControlWorkflowTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.unit=Group.objects.create(name="PI Control Test Unit")
        other=Group.objects.create(name="PI Control Other Unit")
        U=get_user_model()
        cls.author=U.objects.create_user(username="pi_control_author",is_staff=True)
        cls.reviewer=U.objects.create_user(username="pi_control_reviewer",is_staff=True)
        cls.outsider=U.objects.create_user(username="pi_control_outside",is_staff=True)
        for user,unit,role in ((cls.author,cls.unit,"RISK_OFFICER"),(cls.reviewer,cls.unit,"PAIRING_OFFICER"),(cls.outsider,other,"RISK_OFFICER")):
            PenugasanUnitBisnis.objects.create(user=user,unit_bisnis=unit,peran=role)
            user.user_permissions.add(Permission.objects.get(content_type__app_label="risk",codename="view_picontrolassessment"))
        for user in (cls.author,cls.outsider):
            user.user_permissions.add(Permission.objects.get(content_type__app_label="risk",codename="add_picontrolassessment"))
        for user in (cls.author,cls.reviewer):
            user.user_permissions.add(Permission.objects.get(content_type__app_label="risk",codename="review_picontrolassessment"))
        cls.author.groups.add(Group.objects.get_or_create(name="BID MRK")[0])
        B=apps.get_model("masterdata","MasterBUMN")
        b=B.objects.first() or B.objects.create()
        s=ProfilRisikoKorporatSummary.objects.create(judul="PI Test",tahun=2027)
        r=ProfilRisikoKorporatItem.objects.create(summary=s,no_item=1,no_risiko=1,bumn=b,sasaran_korporat="Uji",peristiwa_risiko="Uji risiko")
        cls.cause=ProfilRisikoKorporatPenyebab.objects.create(risiko_korporat=r,pemilik_risiko=cls.unit,penyebab_risiko="Uji penyebab",existing_control="Existing control")
    def draft(self):
        return PIControlAssessment(corporate_cause=self.cause,period=date(2027,1,31),q1="yes",q2="partial",q3="partial",evidence="Dokumen Uji",note="Dasar uji")
    def submit(self):
        with transaction.atomic():
            a=self.draft();svc.fill(self.author,a);a.save()
        return a
    def test_permissions_and_separation(self):
        with self.assertRaises(PermissionDenied):svc.fill(self.outsider,self.draft())
        a=self.submit()
        self.assertFalse(svc.scope(self.outsider,PIControlAssessment.objects.all()).exists())
        with self.assertRaises(PermissionDenied):svc.review(self.author,a.pk,"verified","self")
        with self.assertRaises(PermissionDenied):svc.review(self.outsider,a.pk,"verified","outside")
        svc.review(self.reviewer,a.pk,"verified","Bukti diperiksa")
        self.cause.refresh_from_db()
        self.assertEqual(self.cause.existing_control,"Existing control")
        self.assertIsNone(self.cause.penilaian_efektivitas_kontrol_id)
        self.assertEqual(a.score,5)
        with self.assertRaises(ValidationError):svc.review(self.reviewer,a.pk,"returned","duplicate")
        self.assertEqual(PIControlReview.objects.count(),1)
    def test_stale_control(self):
        a=self.submit()
        ProfilRisikoKorporatPenyebab.objects.filter(pk=self.cause.pk).update(existing_control="changed")
        with self.assertRaises(ValidationError):svc.review(self.reviewer,a.pk,"verified","changed")
        self.assertEqual(PIControlReview.objects.count(),0)
        svc.review(self.reviewer,a.pk,"returned","Kirim penilaian baru")
