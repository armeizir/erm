from django import forms
from django.forms import BaseInlineFormSet, inlineformset_factory

from .models import RiskAppetiteBinding, RiskAppetiteBoundary, RiskAppetiteMapping, RiskAppetiteStatement, RiskAppetiteVersion


class StatementForm(forms.ModelForm):
    class Meta:
        model = RiskAppetiteStatement
        fields = ["code", "owner"]


class VersionForm(forms.ModelForm):
    def clean(self):
        data = super().clean()
        if self.instance.pk and "year" in self.changed_data and RiskAppetiteBinding.objects.filter(boundary__version=self.instance).exists():
            self.add_error("year", "Lepaskan binding draf sebelum mengubah tahun.")
        document = data.get("document")
        if document and data.get("document_revision") != document.revisi:
            self.add_error("document_revision", "Masukkan revisi sesuai dokumen SMT yang dipilih.")
        return data

    class Meta:
        model = RiskAppetiteVersion
        fields = ["year", "start", "end", "objective", "category", "policy", "classification",
                  "rationale", "document", "document_revision"]
        widgets = {key: forms.DateInput(format="%Y-%m-%d", attrs={"type": "date"}) for key in ("start", "end")}


class BoundParentFormSet(BaseInlineFormSet):
    def clean(self):
        super().clean()
        for form in self.forms:
            if form.instance.pk and form.has_changed() and form.instance.bindings.exists():
                raise forms.ValidationError("Lepaskan binding draf terlebih dahulu sebelum mengubah/menghapus boundary atau mapping terkait.")


BoundaryForms = inlineformset_factory(RiskAppetiteVersion, RiskAppetiteBoundary, formset=BoundParentFormSet,
    fields=["kind", "measure", "value", "unit", "horizon", "direction", "operator", "source"], extra=1)
class MappingFormSet(BoundParentFormSet):
    def clean(self):
        super().clean()
        if any(self.errors):
            return
        seen = set()
        for form in self.forms:
            data = getattr(form, "cleaned_data", {})
            if not data or data.get("DELETE") or not data.get("risk"):
                continue
            risk, metric, source = data["risk"], data.get("metric"), data.get("kri")
            key = (risk.pk, metric.pk if metric else None, source.pk if source else None)
            if key in seen:
                raise forms.ValidationError("Mapping risiko, metrik dan sumber KRI yang sama tidak boleh ganda.")
            seen.add(key)
            if self.instance.year and risk.summary.tahun != self.instance.year:
                form.add_error("risk", "Tahun profil risiko harus sama dengan tahun RAS.")
            if source and self.instance.year and source.reassessment_item.summary.tahun != self.instance.year:
                form.add_error("kri", "Tahun sumber KRI harus sama dengan tahun RAS.")


MappingForms = inlineformset_factory(RiskAppetiteVersion, RiskAppetiteMapping, formset=MappingFormSet,
    fields=["risk", "metric", "kri"], extra=1)


class BoundaryChoice(forms.ModelChoiceField):
    def label_from_instance(self, obj):
        return f'#{obj.pk} {obj.kind} — {obj.measure}: {obj.operator} {obj.value} {obj.unit} / {obj.horizon} / {obj.direction}'


class MappingChoice(forms.ModelChoiceField):
    def label_from_instance(self, obj):
        return f'#{obj.pk} Risiko #{obj.risk_id}: {obj.risk} | metrik #{obj.metric_id or "—"} | KRI #{obj.kri_id or "—"}'


class BindingForm(forms.ModelForm):
    boundary = BoundaryChoice(queryset=RiskAppetiteBoundary.objects.none(), label='Boundary')
    mapping = MappingChoice(queryset=RiskAppetiteMapping.objects.none(), label='Mapping risiko')

    class Meta:
        model = RiskAppetiteBinding
        fields = ['boundary', 'mapping', 'source_kind', 'rationale']
        widgets = {'rationale': forms.Textarea(attrs={'rows': 3})}

    def __init__(self, *args, version, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields['boundary'].queryset = version.boundaries.order_by('pk')
        self.fields['mapping'].queryset = version.mappings.filter(
            risk__relasi_unit__unit_bisnis_id=version.statement.owner_id,
            risk__summary__tahun=version.year).distinct().select_related('risk').order_by('pk')
