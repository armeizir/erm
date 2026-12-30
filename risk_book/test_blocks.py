from django.test import SimpleTestCase,TestCase
from django.contrib.auth import get_user_model
from django.urls import reverse
from django.core.files.uploadedfile import SimpleUploadedFile
from django.forms import ValidationError
from io import BytesIO
from PIL import Image
from risk.models import ProfilRisikoKorporatSummary
from riskproject.admin_site import risk_admin_site
from .models import RiskProfileBook,BookBlock
from .block_forms import parse_table,normalize_image

class ParsingTests(SimpleTestCase):
    def test_table(self):
        self.assertEqual(parse_table('A\tB\n1\t2'),[['A','B'],['1','2']])
        with self.assertRaises(ValidationError): parse_table('A\tB\n1')
    def test_image(self):
        buff=BytesIO()
        Image.new('RGB',(8,8),'red').save(buff,format='PNG')
        data,digest=normalize_image(SimpleUploadedFile('test.png',buff.getvalue()))
        self.assertTrue(data.startswith(b'\x89PNG'))
        self.assertEqual(len(digest),64)
        with self.assertRaises(ValidationError): normalize_image(SimpleUploadedFile('fake.png',b'<svg/>'))

class BlockAccessTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.admin=get_user_model().objects.create_superuser(username='block-admin',password='test-only')
        cls.staff=get_user_model().objects.create_user(username='block-staff',password='test-only',is_staff=True)
        profile=ProfilRisikoKorporatSummary.objects.create(judul='Uji',tahun=2027,nama_perusahaan='Uji',kode_perusahaan='UJI',status='draft')
        cls.book=RiskProfileBook.objects.create(title='Uji',year=2027,edition='R0',profile=profile,created_by=cls.admin)
        cls.book.seed_structure()
        cls.section=cls.book.sections.get(code='1.1')
    def url(self,name,*args):
        return reverse(risk_admin_site.name+':risk_book_block_'+name,args=[self.book.pk,self.section.pk,*args])
    def test_table_access_and_review_invalidation(self):
        self.client.force_login(self.staff)
        self.assertEqual(self.client.get(self.url('add','table')).status_code,403)
        self.client.force_login(self.admin)
        self.section.reviewed=True
        self.section.content='Reviewed'
        self.section.save()
        self.assertEqual(self.client.post(self.url('add','table'),dict(caption='Tabel Uji',position=10,expected_version=0,table_text='A\tB\n<script>\t2')).status_code,302)
        b=self.section.blocks.get()
        self.section.refresh_from_db()
        self.assertFalse(self.section.reviewed)
        self.assertEqual(self.section.version,1)
        builder=reverse(risk_admin_site.name+':risk_book_builder',args=[self.book.pk])
        self.assertContains(self.client.get(builder), '&lt;script&gt;')
        self.assertEqual(self.client.get(self.url('remove',b.pk)).status_code,405)
        self.assertEqual(self.client.post(self.url('remove',b.pk),dict(confirm='yes',expected_version=b.version)).status_code,302)
        b.refresh_from_db()
        self.assertFalse(b.is_active)
    def test_private_image(self):
        self.client.force_login(self.admin)
        image=BytesIO()
        Image.new('RGB',(8,8),'red').save(image,format='PNG')
        res=self.client.post(self.url('add','image'),dict(caption='Gambar Uji',position=10,expected_version=0,image=SimpleUploadedFile('u.png',image.getvalue(),content_type='image/png')))
        self.assertEqual(res.status_code,302)
        b=self.section.blocks.get()
        url=self.url('image',b.pk)
        self.assertEqual(self.client.get(url)['Content-Type'],'image/png')
        self.client.force_login(self.staff)
        self.assertEqual(self.client.get(url).status_code,403)
