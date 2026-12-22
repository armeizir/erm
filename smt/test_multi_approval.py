from django.contrib.auth import get_user_model
from django.core.exceptions import ValidationError
from django.test import TestCase
from django.utils import timezone
from django.urls import reverse
from masterdata.models import OrganizationUnit
from risk.models import RiwayatJabatanUser
from .models import Document
from .multi_approval import (approval_rows, build_team, can_verify_actor,
                             current_records, build_unified_team)
from .revision import verify_revision, activate_revision, create_revision


class MultiApprovalTests(TestCase):
    def setUp(self):
        User = get_user_model()
        self.author = User.objects.create_superuser('smtmulti_author', 'author@example.com', 'test')
        self.extra = User.objects.create_user('smtmulti_extra')
        self.v1 = User.objects.create_user('smtmulti_v1')
        self.v2 = User.objects.create_user('smtmulti_v2')
        self.signer = User.objects.create_user('smtmulti_signer')
        self.unit = OrganizationUnit.objects.create(code='SMT-MULTI', name='SMT Multi')
        for user, position in [(self.author, 'AUTHOR X'), (self.extra, 'AUTHOR Y'),
                               (self.v1, 'VERIFY X'), (self.v2, 'VERIFY Y'),
                               (self.signer, 'SIGN X')]:
            RiwayatJabatanUser.objects.create(user=user, jabatan=position, tanggal_mulai=timezone.localdate())
        self.doc = Document(jenis='PI', nomor='PI-MULTI-X', judul='Multi', unit_pemilik=self.unit,
                            penyusun_user=self.author, verifikator_jabatan='VERIFY X',
                            pengesah_jabatan='SIGN X')
        self.doc.approval_team = build_team(self.doc, self.author, 'VERIFY X', [self.extra], ['VERIFY Y'])
        self.doc.save()

    def test_partial_then_complete_and_activate(self):
        self.assertTrue(can_verify_actor(self.doc, self.v1))
        target = verify_revision(self.doc.pk, self.v1)
        self.assertEqual(target.status, 'draft')
        self.assertIsNone(target.verifikator_tanggal)
        self.assertEqual(len(current_records(target)), 1)
        self.assertFalse(can_verify_actor(target, self.v1))
        with self.assertRaises(ValidationError):
            verify_revision(target.pk, self.v1)
        with self.assertRaises(ValidationError):
            activate_revision(target.pk, timezone.localdate(), self.signer)
        target = verify_revision(target.pk, self.v2)
        self.assertEqual(target.status, 'review')
        self.assertEqual(len(current_records(target)), 2)
        target, _ = activate_revision(target.pk, timezone.localdate(), self.signer)
        self.assertEqual(target.status, 'active')
        self.assertEqual(len(approval_rows(target, 'verifikator')), 2)
        self.assertEqual(len(approval_rows(target, 'penyusun')), 2)
        old = approval_rows(target, 'verifikator')
        self.v1.first_name = 'Changed'
        self.v1.save()
        self.assertEqual(approval_rows(target, 'verifikator'), old)
        next_revision, _ = create_revision(target.pk)
        self.assertEqual(next_revision.approval_team, {})
        self.assertEqual(next_revision.approval_progress, {})

    def test_document_change_resets_partial_and_complete(self):
        target = verify_revision(self.doc.pk, self.v1)
        target.judul = 'Changed title'
        target.save()
        self.assertEqual(current_records(target), [])
        self.assertTrue(can_verify_actor(target, self.v1))
        verify_revision(target.pk, self.v1)
        target = verify_revision(target.pk, self.v2)
        target.save()
        self.assertEqual(target.status, 'draft')
        self.assertFalse(current_records(target))

    def test_annex_timestamp_change_invalidates_partial(self):
        target = verify_revision(self.doc.pk, self.v1)
        Document.objects.filter(pk=target.pk).update(diperbarui_pada=timezone.now(), status='draft')
        target.refresh_from_db()
        self.assertEqual(current_records(target), [])

    def test_duplicate_selection_rejected(self):
        with self.assertRaises(ValidationError):
            build_team(self.doc, self.author, 'VERIFY X', [self.author], ['VERIFY Y'])
        with self.assertRaises(ValidationError):
            build_team(self.doc, self.author, 'VERIFY X', [self.extra], ['VERIFY X'])

    def test_same_person_cannot_verify_both(self):
        RiwayatJabatanUser.objects.create(user=self.v1, jabatan='VERIFY Y', tanggal_mulai=timezone.localdate())
        target = verify_revision(self.doc.pk, self.v1)
        self.assertFalse(can_verify_actor(target, self.v1))
        self.assertTrue(can_verify_actor(target, self.v2))
        self.assertEqual(verify_revision(target.pk, self.v2).status, 'review')

    def test_admin_fields_render(self):
        self.client.force_login(self.author)
        response = self.client.get(reverse('risk_admin:smt_prosedurintegrasi_change', args=[self.doc.pk]))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'name="extra_preparers"')
        self.assertContains(response, 'name="extra_verifier_positions"')
        self.assertContains(response, 'Daftar Penyusun')
        self.assertContains(response, 'VERIFY Y')

    def test_pdf_renders_all_roles(self):
        from .pdf import build_document_pdf
        target = verify_revision(self.doc.pk, self.v1)
        target = verify_revision(target.pk, self.v2)
        result = build_document_pdf(target)
        raw = result.getvalue() if hasattr(result, 'getvalue') else result
        self.assertTrue(raw.startswith(b'%PDF'))

    def test_unified_selection_preserves_existing_team(self):
        result = build_unified_team(self.doc, self.author, 'VERIFY X',
                                    [self.author, self.extra], ['VERIFY X', 'VERIFY Y'])
        self.assertEqual(result, self.doc.approval_team)

    def test_unified_primary_must_be_selected(self):
        with self.assertRaises(ValidationError):
            build_unified_team(self.doc, self.author, 'VERIFY X', [self.extra], ['VERIFY X'])
        with self.assertRaises(ValidationError):
            build_unified_team(self.doc, self.author, 'VERIFY X', [self.author], ['VERIFY Y'])

    def test_unified_empty_draft(self):
        self.assertEqual(build_unified_team(self.doc, None, '', [], []), {})
