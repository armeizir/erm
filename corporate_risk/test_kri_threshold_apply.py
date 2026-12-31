import re

from unittest.mock import patch

from django.core.exceptions import PermissionDenied, ValidationError
from django.test import Client, RequestFactory, TestCase

from riskproject.admin_site import risk_admin_site

from . import test_kri_target_apply as fixtures
from . import kri_threshold_apply as service
from . import kri_target_apply as target
from . import kri_kqr_views as kqr


class ThresholdApplyIntegrationTests(TestCase):

    @classmethod
    def setUpTestData(cls):

        fixtures.TargetApplyIntegrationTests \
            .setUpTestData.__func__(cls)

    def admin(self):
        return risk_admin_site._registry[self.KRI]

    def request(self, user=None):

        request = RequestFactory().post("/")

        request.user = user or self.mrk

        return request

    def rows(self):

        return self.KRI.objects.filter(
            risk__summary=self.profile
        ).order_by("pk")

    def snapshot(self):
        return list(self.rows().values())

    def items(self):

        return [
            {
                "pk": row.pk,
                "green": ">=95%",
                "yellow": "85-<95%",
                "red": "<85%",
                "low": "0",
                "high": "100",
                "mode": "continuous",
                "direction": "higher",
                "reference": "Kesepakatan UAT BPO dan MRK",
            }
            for row in self.rows()
        ]

    def token(self, items=None):

        rows = target.scope_rows(
            self.mrk, self.profile
        )

        plans = service.prepare(
            rows,
            self.items() if items is None else items
        )

        return service.issue_token(
            self.admin(),
            self.request(),
            self.profile,
            plans,
        )

    def commit(self, token, user=None, confirmed=True):

        return service.commit(
            self.admin(),
            self.request(user),
            self.profile,
            token,
            "Persetujuan threshold UAT",
            confirmed,
        )

    def test_actual_threshold_save_and_history(self):

        original = self.snapshot()

        token = self.token()

        self.assertEqual(
            self.snapshot(), original
        )

        result = self.commit(token)

        self.assertEqual(result["count"], 2)

        after = self.snapshot()

        for old, new in zip(original, after):

            self.assertEqual(new["green"], ">=95%")
            self.assertEqual(new["yellow"], "85-<95%")
            self.assertEqual(new["red"], "<85%")

            for field in old:

                if field not in (
                    "green", "yellow", "red", "source_notes"
                ):

                    self.assertEqual(
                        old[field], new[field]
                    )

            notes = new["source_notes"]

            for key, value in old["source_notes"].items():

                if key not in (
                    "draft_history", "draft_revision",
                    service.DOMAIN_KEY,
                ):

                    self.assertEqual(
                        notes.get(key), value
                    )

            config = notes[service.DOMAIN_KEY]

            self.assertEqual(
                config["rules"],
                [">=95%", "85-<95%", "<85%"],
            )

            self.assertEqual(config["low"], "0")
            self.assertEqual(config["high"], "100")
            self.assertEqual(config["unit"], "%")
            self.assertEqual(config["direction"], "higher")

            history = notes["draft_history"][-1]

            self.assertEqual(
                history["source"],
                "batch_threshold_apply",
            )

            self.assertEqual(
                history["actor_id"], self.mrk.pk
            )

            self.assertEqual(
                history["batch_id"], result["batch_id"]
            )

        with self.assertRaises(ValidationError):
            self.commit(token)

        self.assertEqual(self.snapshot(), after)

    def test_invalid_gap_overlap_direction_and_domain(self):

        before = self.snapshot()

        invalid_cases = [
            {"yellow": "85-<94%"},
            {"yellow": "85-95%"},
            {"direction": "lower"},
            {"low": "100", "high": "0"},
            {"high": "90"},
            {"reference": ""},
        ]

        for changes in invalid_cases:

            items = self.items()

            items[0].update(changes)

            with self.assertRaises(ValidationError):
                self.token(items)

            self.assertEqual(
                self.snapshot(), before
            )

    def test_integer_domain_lower_is_better(self):

        row = self.rows().first()

        item = self.items()[0]

        item.update({
            "green": "<=10%",
            "yellow": "11-20%",
            "red": ">20%",
            "direction": "lower",
            "mode": "integer",
        })

        token = self.token([item])

        result = self.commit(token)

        self.assertEqual(result["count"], 1)

        row.refresh_from_db()

        config = row.source_notes[service.DOMAIN_KEY]

        self.assertEqual(config["mode"], "integer")
        self.assertEqual(config["direction"], "lower")

    def test_internal_decimal_witness_precision(self):

        item = self.items()[0]

        item.update({
            "green": ">=1.2340%",
            "yellow": "0.5000-<1.2340%",
            "red": "<0.5000%",
            "low": "0",
            "high": "2",
        })

        token = self.token([item])

        result = self.commit(token)

        self.assertEqual(result["count"], 1)

    def test_existing_target_protection(self):

        row = self.rows().first()

        for value in ("90%", "105%"):

            notes = dict(row.source_notes)

            notes["target"] = value

            self.KRI.objects.filter(pk=row.pk).update(
                source_notes=notes
            )

            before = self.snapshot()

            with self.assertRaises(ValidationError):
                self.token()

            self.assertEqual(
                self.snapshot(), before
            )

    def test_target_apply_respects_saved_domain(self):

        self.commit(self.token())

        row = self.rows().first()

        for proposed_target in ("105%", "94%"):

            with self.assertRaises(ValidationError):

                target.issue_token(
                    self.admin(),
                    self.request(),
                    self.profile,
                    [{
                        "pk": row.pk,
                        "target": proposed_target,
                        "reference": "RKAP UAT",
                    }],
                )

        valid = target.issue_token(
            self.admin(),
            self.request(),
            self.profile,
            [{
                "pk": row.pk,
                "target": "98%",
                "reference": "RKAP UAT",
            }],
        )

        target.commit(
            self.admin(),
            self.request(),
            self.profile,
            valid,
            "Target sesuai domain UAT",
            True,
        )

        row.refresh_from_db()

        self.assertEqual(
            row.source_notes["target"], "98%"
        )

        self.assertEqual(
            row.source_notes[service.DOMAIN_KEY]["high"],
            "100",
        )

    def test_permission_confirmation_and_token_protection(self):

        before = self.snapshot()
        token = self.token()

        for user in (self.outsider, self.other):

            with self.assertRaises(PermissionDenied):
                self.commit(token, user=user)

        with self.assertRaises(ValidationError):
            self.commit(token, confirmed=False)

        with patch.object(service, "MAX_AGE", -1):

            with self.assertRaises(ValidationError):
                self.commit(token)

        with self.assertRaises(ValidationError):
            self.commit(token + "invalid")

        self.assertEqual(
            self.snapshot(), before
        )

    def test_stale_source_and_pending_takeout(self):

        token = self.token()

        row = self.rows().first()

        self.KRI.objects.filter(pk=row.pk).update(
            green=">=92%"
        )

        before = self.snapshot()

        with self.assertRaises(ValidationError):
            self.commit(token)

        self.assertEqual(
            self.snapshot(), before
        )

        notes = dict(row.source_notes)

        notes["proposed_takeout"] = True

        self.KRI.objects.filter(pk=row.pk).update(
            source_notes=notes
        )

        with self.assertRaises(ValidationError):
            self.token()

    def test_actual_atomic_rollback(self):

        before = self.snapshot()

        token = self.token()

        real_persist = service.persist
        calls = []

        def fail_second(plan, user, reason, batch_id):

            if calls:

                raise ValidationError(
                    "UAT kegagalan KRI kedua"
                )

            real_persist(
                plan, user, reason, batch_id
            )

            first = self.KRI.objects.get(
                pk=plan["row"].pk
            )

            self.assertEqual(first.green, ">=95%")

            calls.append(first.pk)

        with patch.object(
            service,
            "persist",
            side_effect=fail_second,
        ):

            with self.assertRaises(ValidationError):
                self.commit(token)

        self.assertEqual(len(calls), 1)

        self.assertEqual(
            self.snapshot(), before
        )

    def test_http_preview_csrf_and_approval(self):

        before = self.snapshot()

        url = (
            kqr.route(self.admin(), "kqr")
            + f"?profile={self.profile.pk}"
            + "&threshold_batch=1&threshold_apply=1"
        )

        client = Client(enforce_csrf_checks=True)

        client.force_login(self.outsider)

        self.assertEqual(
            client.get(url).status_code, 403
        )

        client.force_login(self.mrk)

        response = client.get(url)

        self.assertEqual(response.status_code, 200)

        self.assertContains(
            response, "Preview Threshold Terpilih"
        )

        csrf = re.search(
            r'name="csrfmiddlewaretoken" value="([^"]+)"',
            response.content.decode()
        )

        self.assertIsNotNone(csrf)

        items = self.items()

        payload = {
            "action": "simulate",
            "selected": [
                str(i["pk"]) for i in items
            ],
        }

        for item in items:

            for field, value in item.items():

                if field != "pk":

                    payload[
                        field + "_" + str(item["pk"])
                    ] = value

        self.assertEqual(
            client.post(url, payload).status_code,
            403,
        )

        payload["csrfmiddlewaretoken"] = csrf.group(1)

        response = client.post(url, payload)

        self.assertEqual(response.status_code, 200)

        token = response.context["approval_token"]

        self.assertTrue(token)

        self.assertEqual(
            self.snapshot(), before
        )

        approval = {
            "action": "approve",
            "approval_token": token,
            "reason": "Persetujuan HTTP threshold UAT",
            "confirm": "yes",
        }

        self.assertEqual(
            client.post(url, approval).status_code,
            403,
        )

        approval["csrfmiddlewaretoken"] = csrf.group(1)

        response = client.post(url, approval)

        self.assertEqual(
            response.status_code, 302
        )

        for row in self.rows():

            self.assertEqual(row.green, ">=95%")

            self.assertIn(
                service.DOMAIN_KEY,
                row.source_notes,
            )
