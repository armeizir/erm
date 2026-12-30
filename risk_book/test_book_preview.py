from django.contrib.auth import get_user_model
from django.test import TestCase, SimpleTestCase
from django.urls import reverse
from risk.models import ProfilRisikoKorporatSummary
from riskproject.admin_site import risk_admin_site
from .models import RiskProfileBook,BookBlock
from .book_preview import safe_narrative,prepare_book

class SafeNarrativeTests(SimpleTestCase):
    def test_no_active_content(self):
        s=safe_narrative('<p style="text-align:center;background:url(x)" onclick="x()">Isi &amp; <b>tebal</b></p><script>alert(1)</script><img src=x onerror=x()>')
        self.assertIn('<p style="text-align:center">',s)
        self.assertIn('Isi &amp; <b>tebal</b>',s)
        for unwanted in ('onclick','background','alert','<script','<img'):
            self.assertNotIn(unwanted,s)
    def test_plain_text(self):
        self.assertIn('5 &lt; 9 &amp; 10',safe_narrative('5 < 9 & 10'))

class BookPreviewTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.user=get_user_model().objects.create_superuser(username='book-preview-admin',password='test-only')
        cls.staff=get_user_model().objects.create_user(username='book-preview-staff',password='test-only',is_staff=True)
        cls.profile=ProfilRisikoKorporatSummary.objects.create(judul='Uji Preview Sumber',tahun=2027,nama_perusahaan='Uji',kode_perusahaan='UJI',status='draft')
        cls.book=RiskProfileBook.objects.create(title='Buku Uji',year=2027,edition='R0',profile=cls.profile,created_by=cls.user)
        cls.book.seed_structure()
        cls.section=cls.book.sections.get(code='2.3.3')
        cls.section.content='<p>Narasi uji</p><script>unsafe()</script>'
        cls.section.save()
        def block(**kw):
            return BookBlock.objects.create(section=cls.section,created_by=cls.user,updated_by=cls.user,**kw)
        cls.t1=block(kind='table',caption='Tabel aktif',rows=[['A'],['B']],position=5)
        cls.t2=block(kind='table',caption='Peta uji',rows=[['A'],['R1']],source_meta={'key':'inherent_map'},position=10)
        block(kind='table',caption='Arsip uji',rows=[['A'],['C']],is_active=False,position=15)
        cls.t3=block(kind='image',caption='Gambar uji',position=20)
    def url(self):
        return reverse(risk_admin_site.name+':risk_book_preview',args=[self.book.pk])
    def test_numbering(self):
        data=prepare_book(self.book,lambda s,b:f'/image/{s}/{b}/')
        self.assertEqual([x['caption'] for x in data['tables']],['Tabel aktif'])
        self.assertEqual([x['caption'] for x in data['figures']],['Peta uji','Gambar uji'])
        self.assertEqual([x['number'] for x in data['figures']],[1,2])
    def test_preview_read_only_and_access(self):
        self.client.force_login(self.user)
        before=list(BookBlock.objects.values_list('pk','version','is_active'))
        response=self.client.get(self.url())
        self.assertEqual(response.status_code,200)
        self.assertContains(response,'Daftar Isi')
        self.assertContains(response,'Daftar Tabel')
        self.assertContains(response,'Daftar Gambar')
        self.assertContains(response,'Gambar 1 — Peta uji')
        self.assertContains(response,'Tabel 1 — Tabel aktif')
        self.assertContains(response,'Narasi uji')
        self.assertNotContains(response,'unsafe()')
        self.assertNotContains(response,'Arsip uji')
        self.assertIn('no-store',response['Cache-Control'])
        self.assertEqual(self.client.post(self.url()).status_code,405)
        self.assertEqual(before,list(BookBlock.objects.values_list('pk','version','is_active')))
        self.client.force_login(self.staff)
        self.assertEqual(self.client.get(self.url()).status_code,403)
        self.client.logout()
        self.assertEqual(self.client.get(self.url()).status_code,302)
