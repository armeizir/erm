from decimal import Decimal
from unittest.mock import patch
from django.contrib.auth import get_user_model
from django.contrib.auth.models import Group, Permission
from django.core.exceptions import PermissionDenied, ValidationError
from django.test import TestCase
from django.apps import apps
from .models import CorporateKRIDraft
from . import kri_takeout as svc,kri_takeout_state as st,kri_workflow as wf,kri_monitoring as mon
from .kri_takeout_models import KRITakeOutEvent,KRIWeightApproval
from .kri_takeout_math import distribute

class TakeoutGovernanceTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        S=apps.get_model("risk","ProfilRisikoKorporatSummary")
        R=apps.get_model("risk","ProfilRisikoKorporatItem")
        B=apps.get_model("masterdata","MasterBUMN")
        b=B.objects.first() or B.objects.create()
        s=S.objects.create(judul="Uji take out",tahun=2027,kode_perusahaan="PLNBATAM")
        r=R.objects.create(summary=s,no_item=1,no_risiko=3,bumn=b,sasaran_korporat="Uji",peristiwa_risiko="Keandalan")
        U=get_user_model()
        cls.mrk=U.objects.create_user(username="test_mrk_takeout",is_staff=True)
        cls.bpo=U.objects.create_user(username="test_bpo_takeout",is_staff=True)
        cls.other=U.objects.create_user(username="test_other_takeout",is_staff=True,is_superuser=True)
        for u,name,perm in [(cls.mrk,"BID MRK","verify_kri_review"),(cls.bpo,"UB BES","submit_kri_review")]:
            g,_=Group.objects.get_or_create(name=name);u.groups.add(g)
            g.permissions.add(Permission.objects.get(content_type__app_label="corporate_risk",codename=perm))
        fields=dict(risk=r,domain="BU",proposer="UB BES",category="Pemeliharaan",frequency="Bulanan",
                    pic="Uji",source_file="test",source_sha256="a"*64,green=">=95%",yellow="85-<95%",red="<85%",evidence="")
        cls.target=CorporateKRIDraft.objects.create(**fields,code="T-1",indicator="Indikator usulan",source_notes={"proposed_takeout":True,"notes":"Terakomodir pada indikator no 7","weight_pct":"25"})
        cls.keep=CorporateKRIDraft.objects.create(**fields,code="T-7",indicator="Indikator pengganti",source_notes={"weight_pct":"50"})
        cls.keep2=CorporateKRIDraft.objects.create(**fields,code="T-8",indicator="Indikator lain",source_notes={"weight_pct":"25"})
    def setUp(self):
        # Explicit group resolver fixture; actual membership and Django permission still checked.
        self.resolve=patch("corporate_risk.kri_workflow.unit_groups",side_effect=lambda name:list(Group.objects.filter(name=name).values_list("pk",flat=True)))
        self.resolve.start();self.addCleanup(self.resolve.stop)
    def fresh(self):return CorporateKRIDraft.objects.get(pk=self.target.pk)
    def token(self):return svc.token(st.group_rows(self.fresh()))
    def decide(self,actor,action,replacement=None,token=None):
        return svc.decide(actor,self.target.pk,action,"Catatan uji",replacement,token or self.token())
    def test_approve_incomplete_preserves_source_and_gates(self):
        original=self.fresh().source_notes
        with self.assertRaises(ValidationError):self.decide(self.mrk,"approved")
        self.decide(self.mrk,"approved",self.keep.pk)
        row=self.fresh()
        self.assertTrue(st.excluded(row));self.assertEqual(row.source_notes,original)
        self.assertFalse(wf.can_edit(row));self.assertTrue(wf.ba_error(row));self.assertTrue(mon.gate(row)[2])
        with self.assertRaises(PermissionDenied):self.decide(self.mrk,"rejected")
        self.assertEqual(KRITakeOutEvent.objects.count(),1)
    def test_roles_and_clarification(self):
        with self.assertRaises(PermissionDenied):self.decide(self.other,"approved",self.keep.pk)
        with self.assertRaises(PermissionDenied):self.decide(self.bpo,"approved",self.keep.pk)
        self.decide(self.mrk,"clarification")
        self.assertEqual(st.state(self.fresh()),"clarification")
        self.decide(self.bpo,"resubmitted",self.keep.pk)
        self.decide(self.mrk,"rejected")
        self.assertEqual(st.state(self.fresh()),"rejected");self.assertFalse(st.blocked(self.fresh()))
        self.assertEqual(KRITakeOutEvent.objects.count(),3)
    def test_weights_exact_and_versioned(self):
        self.decide(self.mrk,"approved",self.keep.pk)
        rows=st.group_rows(self.fresh());retained=[r for r in rows if not st.excluded(r)]
        token=self.token();weights=distribute(retained,"proportional")
        preview=st.digest([token,"proportional",weights])
        with self.assertRaises(PermissionDenied):svc.approve_weights(self.bpo,self.target.pk,"proportional",None,"uji",token,True,preview)
        with self.assertRaises(ValidationError):svc.approve_weights(self.mrk,self.target.pk,"proportional",None,"uji",token,True,"wrong")
        svc.approve_weights(self.mrk,self.target.pk,"proportional",None,"uji",token,True,preview)
        self.assertEqual(sum(Decimal(x) for x in weights.values()),100)
        self.assertEqual(st.effective(CorporateKRIDraft.objects.get(pk=self.keep.pk)),"66.67")
        self.assertFalse(st.weight_error(CorporateKRIDraft.objects.get(pk=self.keep.pk)))
        with self.assertRaises(ValidationError):svc.approve_weights(self.mrk,self.target.pk,"proportional",None,"uji",token,True,preview)
        CorporateKRIDraft.objects.filter(pk=self.keep.pk).update(source_notes={"weight_pct":"49"})
        self.assertTrue(st.weight_error(CorporateKRIDraft.objects.get(pk=self.keep.pk)))
        self.assertEqual(KRIWeightApproval.objects.count(),1)
    def test_stale_and_pending(self):
        token=self.token()
        with self.assertRaises(ValidationError):self.decide(self.mrk,"rejected",token="stale")
        with self.assertRaises(ValidationError):svc.approve_weights(self.mrk,self.target.pk,"equal",None,"uji",token,True,"wrong")
        self.assertEqual(KRITakeOutEvent.objects.count(),0)
    def test_existing_ba_is_not_rewritten(self):
        from datetime import date
        from .kri_agreement_models import KRIAgreement, KRIAgreementItem
        a=KRIAgreement.objects.create(number="TEST-TAKEOUT",meeting_date=date(2026,12,21),risk=self.target.risk,
            proposer=self.target.proposer,snapshot={"rows":[]},snapshot_sha256="a"*64,document=b"old",document_sha256="b"*64,created_by="test")
        KRIAgreementItem.objects.create(agreement=a,kri=self.keep)
        with self.assertRaises(ValidationError):self.decide(self.mrk,"approved",self.keep.pk)
        self.assertEqual(bytes(KRIAgreement.objects.get(pk=a.pk).document),b"old")
        self.assertEqual(KRITakeOutEvent.objects.count(),0)
