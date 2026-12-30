from io import BytesIO
from zipfile import ZipFile
from django.contrib.auth import get_user_model
from django.test import TestCase
from django.urls import reverse
from risk.models import ProfilRisikoKorporatSummary
from riskproject.admin_site import risk_admin_site
from .models import RiskProfileBook,BookBlock
from .book_preview import prepare_book
from .book_export import pdf_export,docx_export

class BookExportTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.user=get_user_model().objects.create_superuser(username='book-export-admin',password='test-only')
        cls.staff=get_user_model().objects.create_user(username='book-export-staff',password='test-only',is_staff=True)
        cls.profile=ProfilRisikoKorporatSummary.objects.create(judul='Sumber uji ekspor',tahun=2027,nama_perusahaan='Uji',kode_perusahaan='UJI',status='draft')
        cls.book=RiskProfileBook.objects.create(title='Buku uji',year=2027,edition='R0',profile=cls.profile,created_by=cls.user)
        cls.book.seed_structure()
        cls.section=cls.book.sections.get(code='2.4.4')
        cls.section.content='<p>Data <b>uji</b> &amp; aman.</p>'
        cls.section.save()
        cls.block=BookBlock.objects.create(section=cls.section,kind='table',caption='Matriks uji',
            rows=[['Kode']+[f'Kolom {n}' for n in range(9)],['KRI-UJI']+['nilai']*9],
            created_by=cls.user,updated_by=cls.user)
    def url(self,fmt):
        return reverse(risk_admin_site.name+':risk_book_export',args=[self.book.pk,fmt])
    def test_pdf_pagination(self):
        data=prepare_book(self.book,lambda s,b:'')
        body=self.book.sections.get(code='1');front=self.book.sections.get(code='F02')
        payload,pages=pdf_export(self.book,data)
        self.assertTrue(payload.startswith(b'%PDF-'))
        self.assertEqual(pages[f'section-{body.pk}'],'1')
        self.assertEqual(pages[f'section-{front.pk}'],'i')
        self.assertTrue(pages[f'block-{self.block.pk}'].isdigit())
    def test_word_fields_and_read_only(self):
        data=prepare_book(self.book,lambda s,b:'')
        payload=docx_export(self.book,data)
        with ZipFile(BytesIO(payload)) as z:
            xml=z.read('word/document.xml')
            self.assertIn(b'PAGEREF',xml)
            self.assertIn(b'KRI-UJI',xml)
            self.assertIn(b'lowerRoman',xml)
            self.assertIn(b'decimal',xml)
            self.assertIn(b'updateFields',z.read('word/settings.xml'))
        self.client.force_login(self.user)
        old=list(BookBlock.objects.values_list('pk','version','is_active'))
        r=self.client.get(self.url('docx'))
        self.assertEqual(r.status_code,200)
        self.assertIn('attachment',r['Content-Disposition'])
        self.assertIn('no-store',r['Cache-Control'])
        self.assertEqual(old,list(BookBlock.objects.values_list('pk','version','is_active')))
        self.assertEqual(self.client.post(self.url('docx')).status_code,405)
        self.client.force_login(self.staff)
        self.assertEqual(self.client.get(self.url('pdf')).status_code,403)
        self.client.logout()
        self.assertEqual(self.client.get(self.url('pdf')).status_code,302)
