from unittest.mock import patch,Mock
from django.contrib.auth import get_user_model
from django.contrib.auth.models import Permission
from django.core.exceptions import ValidationError
from django.test import TestCase,RequestFactory,SimpleTestCase
from django.urls import reverse
from django.db import IntegrityError,transaction
from smt.models import Document,ProsedurIntegrasi
from masterdata.models import OrganizationUnit
from riskproject.admin_site import risk_admin_site
from .models import ModuleDocumentLink
from .catalog import MODULES
from .views import authorized_documents,module_urls
from .integration import install

class InformationTests(TestCase):
    def setUp(self):
        User=get_user_model()
        self.admin=User.objects.create_superuser('info-admin','admin@example.invalid','pw')
        self.reader=User.objects.create_user('info-reader',password='pw',is_staff=True)
        self.unit=OrganizationUnit.objects.create(code='INFO',name='info-reader')
        self.other=OrganizationUnit.objects.create(code='OTHER',name='another-user')
        self.doc=Document.objects.create(jenis='PI',nomor='DRAFT-PI-INFO',judul='Pedoman <script>alert(1)</script>',revisi='00',status='draft',unit_pemilik=self.unit)
        self.link=ModuleDocumentLink.objects.create(module_key='ews',document=self.doc,note='<img src=x onerror=evil()>')
        self.url=reverse('risk_admin:prisma_information')
        self.factory=RequestFactory()
    def req(self,user):
        r=self.factory.get(self.url);r.user=user;return r
    def permit(self,user):
        user.user_permissions.add(Permission.objects.get(content_type__app_label='smt',codename='view_prosedurintegrasi'))
    def test_anonymous_redirected(self):self.assertEqual(self.client.get(self.url).status_code,302)
    def test_nonstaff_denied(self):
        u=get_user_model().objects.create_user('normal',password='pw');self.client.force_login(u)
        self.assertEqual(self.client.get(self.url).status_code,302)
    def test_staff_can_read_static_information(self):
        self.client.force_login(self.reader);r=self.client.get(self.url)
        self.assertEqual(r.status_code,200)
        for text in ['Tentang PRISMA','Rencana Kerja Manajemen','Profil Risiko Korporat','EWS dan KRI','SPIN termasuk ICOFR','SMT dengan PI dan IK']:
            self.assertContains(r,text)
        self.assertIn('private',r['Cache-Control']);self.assertIn('no-store',r['Cache-Control'])
    def test_no_document_permission_no_metadata(self):
        self.client.force_login(self.reader);r=self.client.get(self.url)
        self.assertNotContains(r,'DRAFT-PI-INFO')
        self.assertNotContains(r,'Atur tautan PI dan IK')
    def test_superuser_sees_settings_and_draft_label(self):
        self.client.force_login(self.admin);r=self.client.get(self.url)
        self.assertContains(r,'Atur tautan PI dan IK');self.assertContains(r,'DRAFT-PI-INFO');self.assertContains(r,'Draft')
    def test_content_and_note_escaped(self):
        self.client.force_login(self.admin);r=self.client.get(self.url)
        self.assertNotContains(r,'<script>alert(1)</script>');self.assertNotContains(r,'<img src=x')
        self.assertContains(r,'&lt;script&gt;')
    def test_inactive_mapping_hidden(self):
        self.link.active=False;self.link.save();self.client.force_login(self.admin)
        self.assertNotContains(self.client.get(self.url),'DRAFT-PI-INFO')
    def test_queryset_restriction_respected(self):
        self.permit(self.reader)
        foreign=Document.objects.create(jenis='PI',nomor='PRIVATE-PI',judul='Hidden guide',revisi='00',status='draft',unit_pemilik=self.other)
        ModuleDocumentLink.objects.create(module_key='ews',document=foreign)
        self.client.force_login(self.reader)
        handler=risk_admin_site._registry[ProsedurIntegrasi]
        with patch.object(handler,'get_queryset',return_value=ProsedurIntegrasi.objects.filter(pk=self.doc.pk)):
            r=self.client.get(self.url)
        self.assertContains(r,'DRAFT-PI-INFO');self.assertNotContains(r,'PRIVATE-PI')
    def test_per_object_permission_respected(self):
        handler=risk_admin_site._registry[ProsedurIntegrasi]
        with patch.object(handler,'has_view_or_change_permission',side_effect=lambda req,obj=None:obj is None):
            self.assertEqual(authorized_documents(self.req(self.admin),risk_admin_site),{})
    def test_post_does_not_write(self):
        self.client.force_login(self.admin);before=ModuleDocumentLink.objects.count()
        self.assertEqual(self.client.post(self.url).status_code,405)
        self.assertEqual(ModuleDocumentLink.objects.count(),before)
    def test_duplicate_pair_prevented(self):
        with self.assertRaises(IntegrityError),transaction.atomic():
            ModuleDocumentLink.objects.create(module_key='ews',document=self.doc)
    def test_unavailable_modules_do_not_break_page(self):
        self.assertEqual(module_urls(self.req(self.admin),risk_admin_site,{'models':[('missing_app','missing_model')]}),[])
    def test_settings_regular_staff_denied(self):
        self.client.force_login(self.reader)
        self.assertEqual(self.client.get(reverse('risk_admin:prisma_information_moduledocumentlink_changelist')).status_code,403)
    def test_install_is_idempotent(self):
        count=len(risk_admin_site.get_urls());install();install()
        self.assertEqual(count,len(risk_admin_site.get_urls()))
    def test_sidebar_additive(self):
        sections=risk_admin_site._sidebar_sections(self.req(self.reader))
        self.assertEqual(sections[0]['level'],'Informasi')
        again=risk_admin_site._sidebar_sections(self.req(self.reader))
        self.assertEqual(sections,again)
        count=sum(item.get('label')=='Tentang PRISMA' for section in sections for group in section.get('groups',[]) for item in group.get('items',[]))
        self.assertEqual(count,1)
    def test_print_no_external_resources_or_cdn(self):
        self.client.force_login(self.admin);r=self.client.get(self.url)
        self.assertContains(r,'info.css');self.assertContains(r,'info.js')
        self.assertNotContains(r,'cdn.jsdelivr');self.assertNotContains(r,'unpkg.com')
    def test_ik_link_and_status_visible(self):
        ik=Document.objects.create(jenis='IK',nomor='IK-INFO',judul='Instruksi',revisi='01',status='draft',unit_pemilik=self.unit,prosedur_induk=self.doc)
        ModuleDocumentLink.objects.create(module_key='ews',document=ik)
        self.client.force_login(self.admin);self.assertContains(self.client.get(self.url),'IK-INFO')
    def test_repeated_get_does_not_seed_or_change_data(self):
        self.client.force_login(self.admin)
        before=list(ModuleDocumentLink.objects.values())
        self.client.get(self.url);self.client.get(self.url)
        self.assertEqual(list(ModuleDocumentLink.objects.values()),before)

class CatalogTests(SimpleTestCase):
    def test_unique_keys_and_required_modules(self):
        keys=[m['key'] for m in MODULES]
        self.assertEqual(len(keys),len(set(keys)))
        self.assertTrue({'rkap','km','rkm','unit','corporate','kpmr','ews','smt','spin','analysis','dashboard','mrr'}.issubset(keys))
    def test_rkm_is_not_mitigation_plan(self):
        self.assertEqual(next(m for m in MODULES if m['key']=='rkm')['subtitle'],'Rencana Kerja Manajemen')
    def test_model_rejects_other_document_kind(self):
        obj=ModuleDocumentLink(document_id=1,module_key='ews')
        with patch.object(ModuleDocumentLink,'document',property(lambda self:Mock(jenis='XX'))):
            self.assertRaises(ValidationError,obj.clean)
