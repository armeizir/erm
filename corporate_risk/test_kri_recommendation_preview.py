from types import SimpleNamespace
from django import forms
from django.test import SimpleTestCase
from .kri_recommendation_preview import recommendations, prefill


class PreviewForm(forms.Form):
    yellow = forms.CharField(required=False)
    unit = forms.CharField(required=False)


class RecommendationPreviewTests(SimpleTestCase):

    def row(self, notes=None):
        return SimpleNamespace(
            indicator="EAF MPP",
            green="≥ 85%",
            yellow="80–85%",
            red="< 80%",
            source_notes=notes or {},
        )

    def test_threshold_preview(self):
        form = PreviewForm()
        items = recommendations(self.row(), form, {"unit":"target_unit"})
        prefill(form, items)
        self.assertEqual(form.initial["yellow"], "≥ 80% dan < 85%")

    def test_unit_preview(self):
        form = PreviewForm()
        items = recommendations(self.row(), form, {"unit":"target_unit"})
        prefill(form, items)
        self.assertEqual(form.initial["unit"], "%")

    def test_preserve_existing_metadata(self):
        row = self.row({"target_unit":"persen"})
        items = recommendations(row, PreviewForm(), {"unit":"target_unit"})
        self.assertNotIn("unit", [i["field"] for i in items])

    def test_preserve_bound_form(self):
        form = PreviewForm({"yellow":"manual", "unit":"%"})
        self.assertEqual(
            recommendations(self.row(), form, {"unit":"target_unit"}), []
        )

    def test_source_unchanged(self):
        row = self.row()
        form = PreviewForm()
        items = recommendations(row, form, {"unit":"target_unit"})
        prefill(form, items)
        self.assertEqual(row.yellow, "80–85%")
        self.assertEqual(row.source_notes, {})
