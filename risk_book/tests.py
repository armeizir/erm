from django.test import TestCase, RequestFactory
from django.contrib.auth import get_user_model
from django.urls import reverse
from risk.models import ProfilRisikoKorporatSummary
from riskproject.admin_site import risk_admin_site
from .models import RiskProfileBook
from .forms import SectionForm
from .structure import TEMPLATE

class RiskBookTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.user = get_user_model().objects.create_superuser(username="book-admin",password="test-only")
        cls.normal = get_user_model().objects.create_user(username="book-staff",password="test-only",is_staff=True)
        cls.profile = ProfilRisikoKorporatSummary.objects.create(judul="Profil Uji 2027",tahun=2027,nama_perusahaan="Uji",kode_perusahaan="UJI",status="draft")
        cls.book = RiskProfileBook.objects.create(title="Buku Uji",year=2027,edition="R0",profile=cls.profile,created_by=cls.user)
        cls.book.seed_structure()

    def test_template_and_idempotence(self):
        self.assertEqual(self.book.sections.count(),len(TEMPLATE))
        self.assertEqual(self.book.progress(),(0,26,0.0))
        row=self.book.sections.get(code="1.1")
        row.content="Narasi asli"
        row.reviewed=True
        row.save()
        self.book.seed_structure()
        self.assertEqual(self.book.sections.get(code="1.1").content,"Narasi asli")
        self.assertEqual(self.book.progress()[:2],(1,26))
    def test_year_guard(self):
        from django.core.exceptions import ValidationError
        self.book.year=2028
        with self.assertRaises(ValidationError): self.book.full_clean()
    def test_empty_and_stale(self):
        row=self.book.sections.get(code="1.1")
        self.assertFalse(SectionForm({"content":"","reviewed":True,"expected_version":0},instance=row).is_valid())
        self.assertFalse(SectionForm({"content":"Uji","expected_version":999},instance=row).is_valid())
    def test_access_and_save(self):
        u=reverse(risk_admin_site.name+":risk_book_builder",args=[self.book.pk])
        self.client.force_login(self.normal)
        self.assertEqual(self.client.get(u).status_code,403)
        self.client.force_login(self.user)
        res=self.client.get(u)
        self.assertEqual(res.status_code,200)
        self.assertContains(res,"Latar Belakang")
        row=self.book.sections.get(code="1.1")
        res=self.client.post(u,{"section":row.pk,"content":"Uji narasi","source_note":"Internal","reviewed":True,"expected_version":0})
        self.assertEqual(res.status_code,302)
        row.refresh_from_db()
        self.assertEqual(row.version,1)
        self.assertEqual(row.content,"Uji narasi")
    def test_other_book_section_blocked(self):
        other=RiskProfileBook.objects.create(title="Buku lain",year=2027,edition="R1",profile=self.profile,created_by=self.user)
        other.seed_structure()
        self.client.force_login(self.user)
        u=reverse(risk_admin_site.name+":risk_book_builder",args=[self.book.pk])
        self.assertEqual(self.client.post(u,{"section":other.sections.get(code="1.1").pk,"content":"No","expected_version":0}).status_code,404)


    def test_richtext_sanitization(self):
        row = self.book.sections.get(code="1.1")
        form = SectionForm({
            "content": (
                '<p onclick="alert(1)">Narasi '
                '<strong>Risiko</strong></p>'
                '<script>alert(2)</script>'
            ),
            "expected_version": 0,
        }, instance=row)

        self.assertTrue(form.is_valid(), form.errors)

        content = form.cleaned_data["content"]

        self.assertIn("<strong>Risiko</strong>", content)
        self.assertNotIn("onclick", content)
        self.assertNotIn("<script", content)
        self.assertNotIn("alert(2)", content)

    def test_richtext_empty_not_complete(self):
        row = self.book.sections.get(code="1.1")

        form = SectionForm({
            "content": "<p><br></p>",
            "reviewed": True,
            "expected_version": 0,
        }, instance=row)

        self.assertFalse(form.is_valid())

    def test_legacy_plain_text_preserved(self):
        row = self.book.sections.get(code="1.1")

        value = "Narasi risiko lama\nParagraf kedua"

        form = SectionForm({
            "content": value,
            "expected_version": 0,
        }, instance=row)

        self.assertTrue(form.is_valid(), form.errors)
        self.assertEqual(
            form.cleaned_data["content"], value
        )
