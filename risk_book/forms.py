from django import forms
from smt.forms import RichTextWidget
from smt.richtext import clean_value, editor_html, parse_html

from .models import BookSection

class SectionForm(forms.ModelForm):
    expected_version = forms.IntegerField(min_value=0, widget=forms.HiddenInput)
    class Meta:
        model = BookSection
        fields = ["content","source_note","reviewed"]
        widgets = {
            "content": RichTextWidget(attrs={"rows": 18})
        }
    def __init__(self,*args,**kwargs):
        super().__init__(*args,**kwargs)
        self.fields["expected_version"].initial = self.instance.version
        self.fields["reviewed"].help_text = "Bukan verifikasi atau pengesahan formal."
        self.fields["source_note"].help_text = "Tulis referensi internal. Jangan masukkan kata sandi."
    def clean_content(self):
        value = self.cleaned_data.get("content", "")

        if len(value) > 100000:
            raise forms.ValidationError(
                "Maksimal 100.000 karakter per bagian."
            )

        cleaned = clean_value(value)

        # Detect formatting-only paragraphs.
        root = parse_html(editor_html(cleaned))

        def visible(node):
            if isinstance(node, str):
                return node
            return " ".join(
                visible(child) for child in node.children
            )

        if not visible(root).replace("\u200b", "").strip():
            return ""

        return cleaned

    def clean(self):
        d = super().clean()
        if len(d.get("content","")) > 100000:
            self.add_error("content","Maksimal 100.000 karakter per bagian.")
        if d.get("reviewed") and not d.get("content","").strip():
            self.add_error("reviewed","Isi narasi sebelum menyatakan selesai.")
        if d.get("expected_version") != self.instance.version:
            raise forms.ValidationError("Data telah berubah. Muat ulang sebelum menyimpan.")
        return d
