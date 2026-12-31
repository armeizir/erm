from types import SimpleNamespace

from django.test import SimpleTestCase

from risk import mrk_wa_bpo as bpo


class WhatsAppBPOTests(SimpleTestCase):

    def entry(self, ids, ready):
        return {
            "ids": ids,
            "total": len(ids),
            "without_blocker": ready,
            "document_complete": ready,
            "ba_recorded": 0,
        }

    def snapshot(self, ids, ready):
        return {
            "version": 1,
            "groups": {
                "INFRA": self.entry(ids, ready)
            },
        }

    def test_baseline_first_report(self):
        self.assertIn(
            "baseline",
            bpo.compare_bpo(
                None,
                self.snapshot(["1", "2"], 1),
            ),
        )

    def test_positive_delta(self):
        previous = self.snapshot(["1", "2"], 1)
        current = self.snapshot(["1", "2"], 2)

        self.assertIn(
            "INFRA +50,00 pp",
            bpo.compare_bpo(previous, current),
        )

    def test_negative_delta(self):
        previous = self.snapshot(["1", "2"], 2)
        current = self.snapshot(["1", "2"], 1)

        self.assertIn(
            "INFRA -50,00 pp",
            bpo.compare_bpo(previous, current),
        )

    def test_changed_membership_no_delta(self):
        previous = self.snapshot(["1", "2"], 1)
        current = self.snapshot(["1", "3"], 2)

        result = bpo.compare_bpo(
            previous, current
        )

        self.assertIn("cakupan berubah", result)
        self.assertNotIn("+50,00 pp", result)

    def test_membership_order_irrelevant(self):
        previous = self.snapshot(["1", "2"], 1)
        current = self.snapshot(["2", "1"], 1)

        self.assertIn(
            "+0,00 pp",
            bpo.compare_bpo(previous, current),
        )

    def test_snapshot_exact_membership(self):
        rows = [
            SimpleNamespace(pk=1, proposer="INFRA"),
            SimpleNamespace(pk=2, proposer="INFRA"),
        ]

        report = {
            "items": [{
                "bpo": "INFRA",
                "total": 2,
                "without_blocker": 1,
                "document_complete": 2,
                "ba_recorded": 0,
            }]
        }

        result = bpo.readiness_snapshot(
            report, rows
        )

        self.assertEqual(
            result["groups"]["INFRA"]["ids"],
            ["1", "2"],
        )

    def test_dashboard_link(self):
        url = bpo.dashboard_link(
            "https://erm.plnbatam.com/admin/"
            "corporate_risk/corporatekridraft/",
            4,
        )

        self.assertEqual(
            url,
            "https://erm.plnbatam.com/admin/"
            "corporate_risk/corporatekridraft/"
            "quality/?profile=4&bpo_readiness=1",
        )

    def test_compact_preserves_essential_content(self):
        original = "\n".join([
            "*Ringkasan Kualitas KRI Aktif*",
            "Skor kualitas: 78,60%",
            "*Ranking Quality Readiness per BPO*",
            "INFRA 74,42%",
            "*Kualitas per Risiko*",
            "Rincian " * 200,
            "*Kelengkapan Pemeriksaan*",
            "Rincian tambahan " * 200,
            "*Prioritas Perbaikan*",
            "Metode pengukuran",
            "*Perkembangan Terakhir*",
            "INFRA +5,00 pp",
            "Akses PRISMA: https://erm.plnbatam.com",
            "Bidang MRK | PT PLN Batam",
        ])

        compact = bpo.compact_message(
            original,
            500,
        )

        self.assertLessEqual(len(compact), 500)
        self.assertIn("INFRA 74,42%", compact)
        self.assertIn("INFRA +5,00 pp", compact)
        self.assertIn("Skor kualitas: 78,60%", compact)
        self.assertIn("Metode pengukuran", compact)
        self.assertIn("Akses PRISMA:", compact)
        self.assertIn("Bidang MRK", compact)

    def test_short_message_unchanged(self):
        original = "Pesan pendek"

        self.assertEqual(
            bpo.compact_message(original, 3500),
            original,
        )


from copy import deepcopy
from unittest.mock import patch

from django.db import connection
from django.test import TransactionTestCase, override_settings

from corporate_risk.models import CorporateKRIDraft

from corporate_risk import (
    test_kri_target_apply as fixtures,
)

from risk import mrk_wa_center as center
from risk import mrk_wa_history as history

from risk.mrk_wa_models import (
    MRKWhatsAppAudit,
    MRKWhatsAppSchedule,
)

from risk.management.commands import (
    prisma_mrk_wa_digest_v2 as digest,
)


@override_settings(
    WHATSAPP_TARGET="",
    FONNTE_TOKEN="",
)
class WhatsAppBPOIntegrationTests(TransactionTestCase):

    def setUp(self):
        fixtures.TargetApplyIntegrationTests.setUpTestData.__func__(
            type(self)
        )

        draft = (
            CorporateKRIDraft.objects
            .select_related("risk__summary")
            .first()
        )

        self.assertIsNotNone(draft)

        self.profile = draft.risk.summary

        self.profile.judul = (
            "Profil Risiko Korporat 2027 - Draft R7"
        )

        self.profile.tahun = 2027

        self.profile.save(
            update_fields=["judul", "tahun"]
        )

        self.key = "a" * 64

    def source_snapshot(self):
        return list(
            CorporateKRIDraft.objects
            .filter(risk__summary=self.profile)
            .order_by("pk")
            .values()
        )

    def schedule_snapshot(self):
        return list(
            MRKWhatsAppSchedule.objects
            .order_by("pk")
            .values()
        )

    def create_history(self, snapshot, **overrides):
        fields = {
            "section": "kri",
            "mode": "official",
            "status": "ACCEPTED",
            "recipient_mask": "UAT",
            "profile_id_used": self.profile.pk,
            "actor": None,
            "progress_snapshot": snapshot,
            "progress_target_hash": self.key,
        }

        fields.update(overrides)

        return MRKWhatsAppAudit.objects.create(
            **fields
        )

    def preview(self, sections=None):
        sections = sections or ["kri"]

        with patch(
            "risk.mrk_wa_history.target_key",
            return_value=self.key,
        ), patch.object(
            digest,
            "dispatch",
            side_effect=AssertionError(
                "Pengiriman tidak diizinkan selama UAT"
            ),
        ) as dispatch:

            messages = center.build_messages(sections)

            dispatch.assert_not_called()

        return messages

    def assert_message(self, message):
        self.assertEqual(
            message["section"],
            "kri",
        )

        self.assertEqual(
            message["profile"],
            self.profile.pk,
        )

        text = message["body"]

        self.assertIn(
            "*Ranking Quality Readiness per BPO*",
            text,
        )

        self.assertIn(
            "Skor kualitas:",
            text,
        )

        self.assertIn(
            "KRI bebas temuan wajib:",
            text,
        )

        self.assertIn(
            "BA tercatat:",
            text,
        )

        self.assertIn(
            "bpo_readiness=1",
            text,
        )

        self.assertEqual(
            message["length"],
            len(text),
        )

        self.assertLessEqual(
            len(text),
            digest.MAX_MESSAGE,
        )

        snapshot = message["snapshot"]

        self.assertEqual(
            snapshot["version"],
            1,
        )

        self.assertEqual(
            snapshot["kind"],
            "kri",
        )

        self.assertIn(
            "bpo_readiness",
            snapshot,
        )

        groups = snapshot[
            "bpo_readiness"
        ]["groups"]

        all_ids = [
            pk
            for item in groups.values()
            for pk in item["ids"]
        ]

        self.assertEqual(
            set(all_ids),
            set(snapshot["records"]),
        )

        self.assertEqual(
            len(all_ids),
            len(set(all_ids)),
        )

        self.assertEqual(
            sum(
                item["total"]
                for item in groups.values()
            ),
            len(snapshot["records"]),
        )

    def test_actual_preview_and_history(self):
        before = self.source_snapshot()

        schedules = self.schedule_snapshot()

        audit_count = MRKWhatsAppAudit.objects.count()

        self.assertFalse(
            connection.in_atomic_block
        )

        with connection.cursor() as c:
            c.execute("PRAGMA query_only")
            original = c.fetchone()[0]

        messages = self.preview()

        self.assertEqual(len(messages), 1)

        current_message = messages[0]

        self.assert_message(
            current_message
        )

        self.assertIn(
            "baseline progres pertama",
            current_message["body"],
        )

        self.assertEqual(
            MRKWhatsAppAudit.objects.count(),
            audit_count,
        )

        current = current_message["snapshot"]

        legacy = {
            "version": current["version"],
            "kind": current["kind"],
            "records": deepcopy(
                current["records"]
            ),
        }

        self.assertEqual(
            history.score(legacy),
            history.score(current),
        )

        # Accepted historical snapshot from WA V4.5.
        self.create_history(legacy)

        legacy_preview = self.preview()[0]

        self.assert_message(legacy_preview)

        self.assertIn(
            "\nBPO Readiness: baseline progres pertama.",
            legacy_preview["body"],
        )

        # A real database audit fixture representing
        # an earlier accepted official BPO snapshot.
        previous = deepcopy(current)

        groups = previous[
            "bpo_readiness"
        ]["groups"]

        self.assertTrue(groups)

        first = next(iter(groups.values()))

        if first["without_blocker"] > 0:
            first["without_blocker"] -= 1
        else:
            first["without_blocker"] = 1

        self.create_history(previous)

        expected = bpo.compare_bpo(
            previous["bpo_readiness"],
            current["bpo_readiness"],
        )

        # A report for another recipient must not
        # become the baseline of this recipient.
        self.create_history(
            current,
            progress_target_hash="b" * 64,
        )

        # An unconfirmed report must not become
        # an official progress baseline.
        self.create_history(
            current,
            status="UNCONFIRMED",
        )

        audit_protected = (
            MRKWhatsAppAudit.objects.count()
        )

        next_message = self.preview()[0]

        self.assert_message(next_message)

        self.assertIn(
            expected,
            next_message["body"],
        )

        self.assertEqual(
            history.previous_snapshot(
                "kri",
                self.profile.pk,
                self.key,
            ),
            previous,
        )

        self.assertEqual(
            MRKWhatsAppAudit.objects.count(),
            audit_protected,
        )

        # Changed KRI membership remains incomparable.
        changed = deepcopy(current)

        changed_groups = changed[
            "bpo_readiness"
        ]["groups"]

        entry = next(iter(
            changed_groups.values()
        ))

        entry["ids"][0] = (
            "historical-kri-not-in-current-scope"
        )

        self.create_history(changed)

        changed_message = self.preview()[0]

        self.assertIn(
            "cakupan berubah",
            changed_message["body"],
        )

        self.assert_message(changed_message)

        # Existing profile and book progress are
        # unaffected by the KRI presentation change.
        multiple = self.preview(
            ["profile", "kri"]
        )

        self.assertEqual(
            len(multiple), 2
        )

        profile_message = next(
            m for m in multiple
            if m["section"] == "profile"
        )

        self.assertNotIn(
            "*Ranking Quality Readiness per BPO*",
            profile_message["body"],
        )

        self.assertIn(
            "book_progress",
            profile_message["snapshot"],
        )

        self.assertEqual(
            before,
            self.source_snapshot(),
        )

        self.assertEqual(
            schedules,
            self.schedule_snapshot(),
        )

        with connection.cursor() as c:
            c.execute("PRAGMA query_only")

            self.assertEqual(
                c.fetchone()[0],
                original,
            )
