from unittest.mock import Mock, patch
from django.contrib.auth import get_user_model
from django.contrib.auth.models import Permission
from django.core.exceptions import ValidationError
from django.test import SimpleTestCase, TestCase, RequestFactory
from django.template.loader import render_to_string
from icofr.models import SPINRiskLink, CSAAssessment, ICoFRWorkItem, ICoFRStage
from icofr.risk_link_admin import visible_assessments, result_text, SPINRiskLinkAdmin, install_sidebar
from riskproject.admin_site import risk_admin_site
from icofr.tests import test_phase2


class LinkValidationTests(SimpleTestCase):
    def test_exactly_one_risk_required(self):
        for unit, corporate in [(None,None),(1,2)]:
            link=SPINRiskLink(risk_item_id=unit,corporate_risk_id=corporate,rationale='Alasan')
            with self.assertRaises(ValidationError): link.clean()

    def test_rationale_required(self):
        with self.assertRaises(ValidationError):
            SPINRiskLink(risk_item_id=1,rationale='  ').clean()

    def test_active_link_requires_final_rcm(self):
        link=SPINRiskLink(risk_item_id=1,entry_id=1,rationale='Dasar')
        with patch.object(SPINRiskLink,'entry',new_callable=lambda: property(lambda self: Mock(rcm_set=Mock(status='DRAFT'),rcm_set_id=1,risk=Mock(rcm_set_id=1),control=Mock(rcm_set_id=1)))):
            with self.assertRaises(ValidationError): link.clean()
            link.active=False
            link.clean()

    def test_final_accepts_each_risk_type(self):
        for kwargs in ({'risk_item_id':1},{'corporate_risk_id':2}):
            link=SPINRiskLink(**kwargs,entry_id=1,rationale='Dasar')
            with patch.object(SPINRiskLink,'entry',new_callable=lambda: property(lambda self: Mock(rcm_set=Mock(status='FINAL'),rcm_set_id=1,risk=Mock(rcm_set_id=1),control=Mock(rcm_set_id=1)))):
                link.clean()

    def test_cross_rcm_control_rejected(self):
        link=SPINRiskLink(risk_item_id=1,entry_id=1,rationale='Dasar')
        entry=Mock(rcm_set=Mock(status='FINAL'),rcm_set_id=1,risk=Mock(rcm_set_id=1),control=Mock(rcm_set_id=2))
        with patch.object(SPINRiskLink,'entry',new_callable=lambda: property(lambda self: entry)):
            with self.assertRaises(ValidationError): link.clean()

    def test_sidebar_preserves_existing_menu_and_is_idempotent(self):
        from types import SimpleNamespace
        original=[{'level':'Existing','groups':[]}]
        site=SimpleNamespace(name='risk_admin',_sidebar_sections=lambda req: original)
        install_sidebar(site);install_sidebar(site)
        req=Mock(user=Mock(is_active=True,is_superuser=True))
        self.assertEqual(len(site._sidebar_sections(req)),2)
        self.assertEqual(len(original),1)
        req.user.is_superuser=False
        self.assertEqual(site._sidebar_sections(req),original)

    def test_nonapproved_effective_not_final(self):
        item=CSAAssessment(status='DRAFT',result='EFFECTIVE')
        self.assertIn('Belum final',result_text(item))

    def test_tat_or_empty_not_effective(self):
        for value in ('TAT',''):
            self.assertIn('Belum dapat disimpulkan',result_text(CSAAssessment(status='APPROVED',result=value)))

    def test_approved_ineffective_displayed(self):
        item=CSAAssessment(status='APPROVED',result='INEFFECTIVE')
        self.assertEqual(result_text(item),item.get_result_display())

    def test_mapping_only_superuser_no_delete(self):
        admin=SPINRiskLinkAdmin(SPINRiskLink,risk_admin_site)
        req=Mock(user=Mock(is_superuser=False,is_active=True))
        self.assertFalse(admin.has_add_permission(req));self.assertFalse(admin.has_change_permission(req))
        self.assertFalse(admin.has_delete_permission(req))
        req.user.is_superuser=True
        self.assertTrue(admin.has_add_permission(req))
        self.assertFalse(admin.has_delete_permission(req))

    def test_template_escapes_mapping_text(self):
        row=Mock();row.rationale='<script>alert(1)</script>'
        # Isolate the real detail template from the request-specific admin shell.
        templates = [{
            'BACKEND': 'django.template.backends.django.DjangoTemplates',
            'OPTIONS': {'loaders': [
                ('django.template.loaders.locmem.Loader', {
                    'admin/base_site.html': '{% block content %}{% endblock %}',
                }),
                'django.template.loaders.app_directories.Loader',
            ]},
        }]
        with self.settings(TEMPLATES=templates):
            html = render_to_string('admin/icofr/risk_links/detail.html', {
                'rows': [{'link': row, 'assessments': []}],
                'risk': '<img src=x onerror=alert(1)>',
                'back_url': '/admin/',
            })
        self.assertNotIn('<script>alert(1)</script>',html)
        self.assertNotIn('<img src=x',html)
        self.assertIn('&lt;script&gt;',html)


class CSAAccessTests(TestCase):
    def setUp(self):
        # Reuse the established SPIN fixture; no ERM data or email is changed.
        test_phase2.Phase2WorkflowTests.setUp(self)
        self.preparer.user_permissions.add(Permission.objects.get(codename='view_csaassessment',content_type__app_label='icofr'))
        self.outsider=get_user_model().objects.create_user('spin-outsider',is_staff=True)
        self.outsider.user_permissions.add(Permission.objects.get(codename='view_csaassessment',content_type__app_label='icofr'))
        work=ICoFRWorkItem.objects.create(schedule=self.schedule,entry=self.entry,stage=ICoFRStage.LINE1,
            organization_unit=self.org,preparer_user=self.preparer,reviewer_user=self.reviewer)
        self.assessment=CSAAssessment.objects.create(work_item=work)
        self.factory=RequestFactory()

    def request_for(self,user):
        req=self.factory.get('/');req.user=user;return req

    def test_assigned_preparer_sees_csa(self):
        self.assertEqual([x.pk for x in visible_assessments(self.request_for(self.preparer),risk_admin_site,self.entry.pk)],[self.assessment.pk])

    def test_other_unit_actor_cannot_see_shared_entry_results(self):
        self.assertEqual(visible_assessments(self.request_for(self.outsider),risk_admin_site,self.entry.pk),[])

    def test_without_csa_permission_no_results(self):
        user=get_user_model().objects.create_user('spin-no-perm',is_staff=True)
        self.assertEqual(visible_assessments(self.request_for(user),risk_admin_site,self.entry.pk),[])

    def test_object_permission_still_required(self):
        handler=risk_admin_site._registry[CSAAssessment]
        with patch.object(handler,'has_view_or_change_permission',side_effect=lambda req,obj=None: obj is None):
            self.assertEqual(visible_assessments(self.request_for(self.preparer),risk_admin_site,self.entry.pk),[])

    def test_no_risk_updates_or_automatic_decision(self):
        before=(self.assessment.status,self.assessment.result)
        visible_assessments(self.request_for(self.preparer),risk_admin_site,self.entry.pk)
        self.assessment.refresh_from_db()
        self.assertEqual((self.assessment.status,self.assessment.result),before)
