from django.apps import apps
from django.test import TestCase
from django.urls import reverse

from . import test_profile_blocks as fixtures
from .models import InherentRiskJustification
from .inherent_assessment import edit_token


class InherentEditorTests(TestCase):

    @classmethod
    def setUpTestData(cls):
        fixtures.ProfileSnapshotTests.setUpTestData.__func__(cls)

        cls.section=cls.book.sections.get(code="2.2.2")

        Risk=apps.get_model(
            "risk","ProfilRisikoKorporatItem"
        )

        BUMN=apps.get_model("masterdata","MasterBUMN")

        bumn=BUMN.objects.create(
            nama="PT Uji Risk Book",
            kode="RBUJI",
        )

        cls.risk=Risk.objects.create(
            bumn=bumn,
            summary=cls.profile,
            no_item=1,
            no_risiko=1,
            peristiwa_risiko="Risiko pengujian editor",
        )

    def url(self):
        return reverse(
            fixtures.risk_admin_site.name+":risk_book_block_justification",
            args=[self.book.pk,self.section.pk],
        )

    def test_editor_save_and_stale_protection(self):
        self.client.force_login(self.user)

        self.risk.refresh_from_db()

        token=edit_token(self.risk,None)

        self.assertEqual(
            self.client.get(self.url()).status_code,200
        )

        data={
            "risk_id":self.risk.pk,
            "revision":token,
            "likelihood":"Justifikasi kemungkinan uji",
            "impact":"Justifikasi dampak uji",
            "reference":"Referensi uji",
            "confirm":"on",
        }

        response=self.client.post(self.url(),data)

        self.assertEqual(response.status_code,302)

        note=InherentRiskJustification.objects.get(
            risk=self.risk
        )

        self.assertEqual(
            note.likelihood,
            "Justifikasi kemungkinan uji"
        )

        self.assertEqual(note.updated_by,self.user)

        data["likelihood"]="Perubahan dengan token kedaluwarsa"

        self.client.post(self.url(),data)

        note.refresh_from_db()

        self.assertEqual(
            note.likelihood,
            "Justifikasi kemungkinan uji"
        )

    def test_staff_access_denied(self):
        self.client.force_login(self.staff)

        self.assertEqual(
            self.client.get(self.url()).status_code,403
        )
