"""Explicit revision rows; legacy notes are preserved, never guessed or parsed."""
from django.core.exceptions import ValidationError
from django.db import transaction
from django.forms.models import BaseInlineFormSet
from django.utils import timezone
from .models import Document, DocumentRevisionEntry


class RevisionEntryFormSet(BaseInlineFormSet):
    def clean(self):
        super().clean()
        if any(self.errors):
            return
        rows = [f.cleaned_data for f in self.forms if f.cleaned_data and not f.cleaned_data.get("DELETE")]
        if rows and not any(row.get("revisi", "").strip() == self.instance.revisi for row in rows):
            raise ValidationError("Tambahkan satu baris uraian untuk revisi dokumen berjalan: " + self.instance.revisi)


def revision_rows(document):
    rows = list(document.daftar_perubahan.all())
    if not rows:
        return [(document.revisi, document.tanggal_berlaku, document.catatan_revisi or "Belum ada catatan revisi.")]
    return [(row.revisi, document.tanggal_berlaku if row.revisi == document.revisi else row.tanggal_berlaku,
             row.uraian) for row in rows]


@transaction.atomic
def save_revision_formset(formset):
    document = Document.objects.select_for_update().get(pk=formset.instance.pk)
    if document.status not in {"draft", "review"}:
        raise ValidationError("Dokumen sudah disahkan/diarsipkan. Muat ulang halaman.")
    changed = any(form.has_changed() for form in formset.forms)
    if not changed:
        return formset.save()
    result = formset.save()
    # Also clear old approvals on Draft; no approval survives a history edit.
    Document.objects.filter(pk=document.pk).update(status="draft", verifikator_tanggal=None,
        pengesah_tanggal=None, diperbarui_pada=timezone.now())
    formset.instance.status = "draft"
    formset.instance.verifikator_tanggal = formset.instance.pengesah_tanggal = None
    return result


def copy_revision_history(source, target):
    rows = revision_rows(source)
    DocumentRevisionEntry.objects.bulk_create([
        DocumentRevisionEntry(document=target, revisi=rev, tanggal_berlaku=day,
                              uraian=note, urutan=index)
        for index, (rev, day, note) in enumerate(rows, 1)
    ])


def revision_note_flowables(value, base_style):
    """Daftar bernomor dengan inden menggantung seperti Word."""
    import re
    from html import escape
    from .richtext import RICH_PATTERN, pdf_flowables

    text = str(value or '')
    if RICH_PATTERN.search(text):
        return pdf_flowables(text, base_style)

    markers = list(re.finditer(r'(?m)^[ \t]*(\d+)\.[ \t]+', text))
    if not markers or text[:markers[0].start()].strip():
        return pdf_flowables(text, base_style)

    numbers = [int(match.group(1)) for match in markers]
    if numbers != list(range(numbers[0], numbers[0] + len(numbers))):
        return pdf_flowables(text, base_style)

    items = []
    for index, match in enumerate(markers):
        end = markers[index + 1].start() if index + 1 < len(markers) else len(text)
        content = text[match.end():end].strip()
        if not content:
            return pdf_flowables(text, base_style)

        # Baris lanjutan mengikuti pembungkusan paragraf, bukan spasi manual.
        content = re.sub(r'\s+', ' ', content)
        items.append('<li>' + escape(content) + '</li>')

    html = '<ol start="' + str(numbers[0]) + '">' + ''.join(items) + '</ol>'
    return pdf_flowables(html, base_style)
