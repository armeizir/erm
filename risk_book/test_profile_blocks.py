from unittest.mock import patch
from django.test import TestCase
from django.contrib.auth import get_user_model
from django.urls import reverse
from risk.models import ProfilRisikoKorporatSummary
from riskproject.admin_site import risk_admin_site
from .models import RiskProfileBook
from .profile_blocks import fingerprint,build_rows

class ProfileSnapshotTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.user=get_user_model().objects.create_superuser(username='book-source-admin',password='test-only')
        cls.staff=get_user_model().objects.create_user(username='book-source-staff',password='test-only',is_staff=True)
        cls.profile=ProfilRisikoKorporatSummary.objects.create(judul='Uji sumber',tahun=2027,nama_perusahaan='Uji',kode_perusahaan='UJI',status='draft')
        cls.book=RiskProfileBook.objects.create(title='Uji Buku',year=2027,edition='R0',profile=cls.profile,created_by=cls.user)
        cls.book.seed_structure()
        cls.section=cls.book.sections.get(code='2.4.1')
    def url(self,key='inherent'):
        return reverse(risk_admin_site.name+':risk_book_block_source',args=[self.book.pk,self.section.pk,key])
    def test_empty_source(self):
        with self.assertRaises(ValueError): build_rows(self.profile,'inherent')
    @patch('risk_book.profile_admin.build_rows',return_value=[['No.','Risiko'],['1','Uji']])
    def test_preview_confirm_duplicate_and_edit_protection(self,adapter):
        self.client.force_login(self.user)
        self.assertEqual(self.client.get(self.url()).status_code,200)
        self.assertFalse(self.section.blocks.exists())
        self.assertEqual(self.client.post(self.url(),{'confirm':'yes','fingerprint':'stale'}).status_code,409)
        digest=fingerprint(self.profile,'inherent',adapter.return_value)
        self.assertEqual(self.client.post(self.url(),{'confirm':'yes','fingerprint':digest}).status_code,302)
        b=self.section.blocks.get()
        self.assertEqual(b.source_meta['sha256'],digest)
        self.assertEqual(b.rows,adapter.return_value)
        self.assertEqual(self.client.post(self.url(),{'confirm':'yes','fingerprint':digest}).status_code,409)
        edit=reverse(risk_admin_site.name+':risk_book_block_edit',args=[self.book.pk,self.section.pk,b.pk])
        self.assertEqual(self.client.get(edit).status_code,403)
        self.assertEqual(self.client.get(self.url('residual')).status_code,404)
        self.client.force_login(self.staff)
        self.assertEqual(self.client.get(self.url()).status_code,403)
