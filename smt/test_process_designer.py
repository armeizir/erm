from django.test import TestCase, Client
from django.contrib.auth import get_user_model
from django.contrib.auth.models import Permission
from django.urls import reverse
from django.utils import timezone
from django.core.exceptions import ValidationError
from masterdata.models import OrganizationUnit
from .models import Document, ProcessDiagram
from .diagram_service import EMPTY_XML, validate_xml
from .revision import create_revision

class ProcessDesignerTests(TestCase):
    def setUp(self):
        self.unit = OrganizationUnit.objects.create(code='PD-TEST',name='Process Designer')
        self.user = get_user_model().objects.create_superuser('pd-admin','pd@example.test','test')
        self.client.force_login(self.user)
        self.doc = Document.objects.create(jenis='PI',nomor='PI-PD',judul='Test',unit_pemilik=self.unit)
    def url(self, kind='prosedurintegrasi', obj=None):
        return reverse('risk_admin:smt_'+kind+'_process_designer',args=[(obj or self.doc).pk])
    def save(self, version=0, xml=EMPTY_XML, **extra):
        self.doc.refresh_from_db()
        return self.client.post(self.url(), {'xml':xml,'version':version,'document_stamp':self.doc.diperbarui_pada.isoformat(),**extra})
    def test_save_history_download_and_review_reset(self):
        self.doc.status='review'; self.doc.verifikator_tanggal=timezone.localdate(); self.doc.save(update_fields=['status','verifikator_tanggal'])
        self.assertEqual(self.save().status_code,200)
        self.doc.refresh_from_db(); self.assertEqual(self.doc.status,'draft'); self.assertIsNone(self.doc.verifikator_tanggal)
        self.assertEqual(self.save(1,EMPTY_XML.replace('<root>','<root><mxCell id="x"/>')).status_code,200)
        self.assertEqual(self.doc.process_diagrams.count(),2)
        self.assertEqual(self.client.get(self.url()+'?download=1').content.decode(),EMPTY_XML)
    def test_stale_and_invalid(self):
        self.assertEqual(self.save(xml='<html/>').status_code,400)
        self.assertEqual(self.save().status_code,200)
        self.assertEqual(self.save().status_code,409)
        self.assertEqual(self.save(1,document_stamp='old').status_code,409)
        self.assertEqual(self.doc.process_diagrams.count(),1)
    def test_final_locked_and_revision_copies(self):
        self.save(); self.doc.status='active'; self.doc.tanggal_berlaku=timezone.localdate(); self.doc.save()
        self.assertEqual(self.save(1).status_code,403)
        self.assertEqual(self.client.get(self.url()).status_code,200)
        new, created = create_revision(self.doc.pk)
        self.assertTrue(created); self.assertEqual(new.process_diagrams.get().xml,EMPTY_XML)
    def test_permissions_and_ik(self):
        ik=Document.objects.create(jenis='IK',nomor='IK-PD',judul='Test IK',unit_pemilik=self.unit)
        self.assertEqual(self.client.get(self.url('instruksikerja',ik)).status_code,200)
        self.assertEqual(self.client.get(self.url('instruksikerja')).status_code,404)
        viewer=get_user_model().objects.create_user('pd-viewer',is_staff=True)
        self.client.force_login(viewer)
        self.assertEqual(self.client.get(self.url()).status_code,403)
        viewer.user_permissions.add(Permission.objects.get(content_type__app_label='smt',codename='view_prosedurintegrasi'))
        self.assertEqual(self.client.get(self.url()).status_code,200)
        self.assertEqual(self.save().status_code,403)
    def test_csrf_and_dtd(self):
        client=Client(enforce_csrf_checks=True); client.force_login(self.user)
        self.assertEqual(client.post(self.url(),{'xml':EMPTY_XML}).status_code,403)
        with self.assertRaises(ValidationError): validate_xml('<!DOCTYPE x><mxGraphModel><root/></mxGraphModel>')
